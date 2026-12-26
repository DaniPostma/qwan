"""Argument parsing, execution hooks and async command dispatch."""

from __future__ import annotations

import asyncio
import difflib
import inspect
import shlex
import threading
import time
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Awaitable, Callable, Iterable, Mapping, Sequence

from .models import (
    COMMAND_CONTEXT_NAMES,
    ArgumentError,
    ArgumentParseResult,
    Command,
    CommandContext,
    CommandResult,
    ExecutionVeto,
    ParamSpec,
)
from .registry import CommandRegistry

__all__ = [
    "HookType",
    "ExecutionEvent",
    "HookRegistry",
    "parse_arguments",
    "CommandDispatcher",
    "ConfirmCallback",
]

ConfirmCallback = Callable[[Command, CommandContext], bool | Awaitable[bool]]
HookCallback = Callable[["ExecutionEvent"], Any]


class HookType(str, Enum):
    BEFORE_EXECUTE = "before_execute"
    AFTER_EXECUTE = "after_execute"
    ON_ERROR = "on_error"
    ON_CANCEL = "on_cancel"


@dataclass(frozen=True)
class ExecutionEvent:
    hook: HookType
    command: Command
    arguments: tuple[Any, ...] = ()
    raw_arguments: str = ""
    context: CommandContext = field(default_factory=CommandContext)
    timestamp: float = 0.0
    result: CommandResult | None = None
    error: BaseException | None = None
    phase: str = ""


@dataclass
class _HookEntry:
    order: int
    hook_type: HookType
    callback: HookCallback
    priority: int
    once: bool
    lock: threading.Lock = field(default_factory=threading.Lock)


class HookRegistry:
    """Ordered sync/async execution hooks with veto and once support."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._entries: list[_HookEntry] = []
        self._counter = 0

    def add(
        self,
        hook_type: HookType | str,
        callback: HookCallback,
        *,
        priority: int = 0,
        once: bool = False,
    ) -> Callable[[], None]:
        if not callable(callback):
            raise TypeError("hook callback must be callable")
        kind = HookType(hook_type)
        with self._lock:
            self._counter += 1
            entry = _HookEntry(
                order=self._counter,
                hook_type=kind,
                callback=callback,
                priority=int(priority),
                once=bool(once),
            )
            self._entries.append(entry)

        def unsubscribe() -> None:
            with self._lock:
                try:
                    self._entries.remove(entry)
                except ValueError:
                    pass

        return unsubscribe

    def on_before(self, callback: HookCallback, **kwargs: Any) -> Callable[[], None]:
        return self.add(HookType.BEFORE_EXECUTE, callback, **kwargs)

    def on_after(self, callback: HookCallback, **kwargs: Any) -> Callable[[], None]:
        return self.add(HookType.AFTER_EXECUTE, callback, **kwargs)

    def on_error(self, callback: HookCallback, **kwargs: Any) -> Callable[[], None]:
        return self.add(HookType.ON_ERROR, callback, **kwargs)

    def on_cancel(self, callback: HookCallback, **kwargs: Any) -> Callable[[], None]:
        return self.add(HookType.ON_CANCEL, callback, **kwargs)

    def remove(self, callback: HookCallback, hook_type: HookType | str | None = None) -> int:
        kind = HookType(hook_type) if hook_type is not None else None
        with self._lock:
            before = len(self._entries)
            self._entries = [
                e
                for e in self._entries
                if not (e.callback == callback and (kind is None or e.hook_type == kind))
            ]
            return before - len(self._entries)

    def clear(self, hook_type: HookType | str | None = None) -> None:
        if hook_type is None:
            with self._lock:
                self._entries.clear()
            return
        kind = HookType(hook_type)
        with self._lock:
            self._entries = [e for e in self._entries if e.hook_type != kind]

    def count(self, hook_type: HookType | str | None = None) -> int:
        with self._lock:
            if hook_type is None:
                return len(self._entries)
            kind = HookType(hook_type)
            return sum(1 for e in self._entries if e.hook_type == kind)

    def _snapshot(self, hook_type: HookType) -> list[_HookEntry]:
        with self._lock:
            entries = [e for e in self._entries if e.hook_type == hook_type]
            entries.sort(key=lambda e: (-e.priority, e.order))
            return entries

    async def emit(self, event: ExecutionEvent) -> tuple[BaseException, ...]:
        """Run hooks for ``event.hook``.

        ``ExecutionVeto`` raised by a before-execute hook propagates to the
        dispatcher; all other hook exceptions are collected and returned so a
        broken observer cannot prevent command execution.
        """
        errors: list[BaseException] = []
        for entry in self._snapshot(event.hook):
            if entry.once:
                with entry.lock:
                    with self._lock:
                        if entry in self._entries:
                            self._entries.remove(entry)
                        else:
                            continue
            try:
                result = entry.callback(event)
                if inspect.isawaitable(result):
                    await result
            except ExecutionVeto:
                raise
            except Exception as exc:  # noqa: BLE001 - hooks must not crash dispatch
                errors.append(exc)
        return tuple(errors)


def _coerce_value(value: Any, spec: ParamSpec, *, command_name: str) -> Any:
    if isinstance(value, str) and spec.choices and value not in spec.choices:
        matches = difflib.get_close_matches(value, list(spec.choices), n=3, cutoff=0.5)
        hint = f" (did you mean: {', '.join(matches)}?)" if matches else ""
        raise ArgumentError(
            f"invalid value for {spec.name!r}: {value!r}; expected one of "
            f"{', '.join(spec.choices)}{hint}",
            command=command_name,
        )
    if spec.value_type == "str":
        return value
    if isinstance(value, bool) and spec.value_type == "bool":
        return value
    if spec.value_type == "int":
        try:
            return int(value)
        except (TypeError, ValueError):
            raise ArgumentError(
                f"argument {spec.name!r} expects an integer, got {value!r}",
                command=command_name,
            ) from None
    if spec.value_type == "float":
        try:
            return float(value)
        except (TypeError, ValueError):
            raise ArgumentError(
                f"argument {spec.name!r} expects a number, got {value!r}",
                command=command_name,
            ) from None
    if spec.value_type == "bool":
        if isinstance(value, bool):
            return value
        lowered = str(value).strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
        raise ArgumentError(
            f"argument {spec.name!r} expects true/false, got {value!r}",
            command=command_name,
        )
    return value


def _tokenize_raw(raw: str | Sequence[Any] | None) -> tuple[list[str], str]:
    if raw is None:
        return [], ""
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return [], ""
        try:
            tokens = shlex.split(stripped)
        except ValueError as exc:
            raise ArgumentError(f"could not parse arguments: {exc}") from None
        return tokens, stripped
    tokens = [str(item) for item in raw]
    return tokens, " ".join(tokens)


def parse_arguments(
    command: Command,
    raw: str | Sequence[Any] | None = "",
) -> ArgumentParseResult:
    """Parse a raw argument string/sequence against ``command.params``."""
    tokens, raw_text = _tokenize_raw(raw)
    specs = {p.name: p for p in command.params}
    positionals = [p for p in command.params if p.kind == "positional"]
    option_specs = {
        p.name: p for p in command.params if p.kind in {"option", "flag"}
    }
    positional_values: list[Any] = []
    option_values: dict[str, Any] = {}
    supplied_flags: set[str] = set()
    after_double_dash = False
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if not after_double_dash and token == "--":
            after_double_dash = True
            index += 1
            continue
        if not after_double_dash and token.startswith("--") and len(token) > 2:
            body = token[2:]
            if "=" in body:
                name, inline_value = body.split("=", 1)
            else:
                name, inline_value = body, None
            spec = option_specs.get(name)
            if spec is None:
                choices = sorted(option_specs) or sorted(specs)
                matches = difflib.get_close_matches(name, choices, n=2, cutoff=0.55)
                hint = f"; did you mean --{matches[0]}?" if matches else ""
                raise ArgumentError(
                    f"unknown option --{name}{hint}",
                    command=command.name,
                )
            if spec.kind == "flag":
                if inline_value is None:
                    option_values[spec.name] = True
                else:
                    option_values[spec.name] = _coerce_value(
                        inline_value, spec, command_name=command.name
                    )
                supplied_flags.add(spec.name)
                index += 1
                continue
            if inline_value is None:
                if index + 1 >= len(tokens):
                    raise ArgumentError(
                        f"option --{spec.name} requires a value",
                        command=command.name,
                    )
                inline_value = tokens[index + 1]
                index += 2
            else:
                index += 1
            option_values[spec.name] = _coerce_value(
                inline_value, spec, command_name=command.name
            )
            continue
        if not after_double_dash and token.startswith("-") and len(token) > 1:
            raise ArgumentError(
                f"unknown option {token!r}; options use --long form",
                command=command.name,
            )
        positional_values.append(token)
        index += 1

    # Coerce supplied positional values.
    coerced_positionals: list[Any] = []
    for pos_index, value in enumerate(positional_values):
        if pos_index < len(positionals):
            spec = positionals[pos_index]
            coerced_positionals.append(
                _coerce_value(value, spec, command_name=command.name)
            )
        else:
            coerced_positionals.append(value)

    # Validate required positional parameters.
    for pos_index, spec in enumerate(positionals):
        if spec.required and pos_index >= len(coerced_positionals):
            raise ArgumentError(
                f"missing required argument <{spec.value_name or spec.name}> for "
                f"{command.name}; usage: {command.display_usage()}",
                command=command.name,
            )
    # Validate required options.
    for spec in option_specs.values():
        if spec.kind == "option" and spec.required and spec.name not in option_values:
            raise ArgumentError(
                f"missing required option --{spec.name} for {command.name}; "
                f"usage: {command.display_usage()}",
                command=command.name,
            )
    return ArgumentParseResult(
        positional=tuple(coerced_positionals),
        options=option_values,
        raw=raw_text,
        tokens=tuple(tokens),
    )


def _is_context_parameter(param: inspect.Parameter) -> bool:
    if param.name in COMMAND_CONTEXT_NAMES:
        return True
    annotation = param.annotation
    if annotation is CommandContext:
        return True
    if isinstance(annotation, str) and "CommandContext" in annotation:
        return True
    try:
        if annotation is not inspect.Parameter.empty and getattr(annotation, "__name__", "") == "CommandContext":
            return True
    except Exception:
        pass
    return False


async def _invoke_handler(
    handler: Callable[..., Any],
    command: Command,
    parsed: ArgumentParseResult,
    context: CommandContext,
    *,
    sync_in_thread: bool,
) -> Any:
    if handler is None:
        return None
    if not callable(handler):
        raise TypeError(f"handler for {command.name!r} is not callable")
    values = parsed.values_for(command)
    spec_names = {p.name for p in command.params}
    positional_specs = [p for p in command.params if p.kind == "positional"]
    extra_positionals = list(parsed.positional[len(positional_specs) :])
    try:
        signature = inspect.signature(handler)
    except (TypeError, ValueError):
        signature = None

    def _run_sync_call() -> Any:
        if signature is None:
            if parsed.positional or values:
                supplied = [values[p.name] for p in command.params] if command.params else list(parsed.positional)
                return handler(*supplied)
            return handler()
        args: list[Any] = []
        kwargs: dict[str, Any] = {}
        bound_spec_names: set[str] = set()
        signature_params = list(signature.parameters.values())
        has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in signature_params)
        has_var_pos = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in signature_params)
        for param in signature_params:
            if param.kind == inspect.Parameter.VAR_POSITIONAL:
                continue
            if param.kind == inspect.Parameter.VAR_KEYWORD:
                continue
            if _is_context_parameter(param):
                ctx_value = context.with_arguments(parsed.tokens)
                if param.kind == inspect.Parameter.POSITIONAL_ONLY:
                    args.append(ctx_value)
                else:
                    kwargs[param.name] = ctx_value
                continue
            if param.name in spec_names:
                value = values.get(param.name, param.default)
                if param.kind == inspect.Parameter.POSITIONAL_ONLY:
                    args.append(value)
                else:
                    kwargs[param.name] = value
                bound_spec_names.add(param.name)
                continue
            if param.kind in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            ):
                if extra_positionals:
                    value = extra_positionals.pop(0)
                    if param.kind == inspect.Parameter.POSITIONAL_ONLY:
                        args.append(value)
                    else:
                        kwargs[param.name] = value
                    continue
                if param.default is not inspect.Parameter.empty:
                    continue
                raise ArgumentError(
                    f"missing required argument {param.name!r} for command {command.name}; "
                    f"usage: {command.display_usage()}",
                    command=command.name,
                )
            if param.default is not inspect.Parameter.empty:
                continue
        if extra_positionals and not has_var_pos:
            raise ArgumentError(
                f"unexpected argument {extra_positionals[0]!r} for command "
                f"{command.name}; usage: {command.display_usage()}",
                command=command.name,
            )
        if has_var_pos:
            args.extend(extra_positionals)
        if has_var_kw:
            for name in spec_names - bound_spec_names:
                kwargs[name] = values.get(name)
            for key, value in parsed.options.items():
                if key not in kwargs:
                    kwargs[key] = value
        return handler(*args, **kwargs)

    if inspect.iscoroutinefunction(handler):
        result = _run_sync_call()
        if inspect.isawaitable(result):
            return await result
        return result
    if sync_in_thread:
        result = await asyncio.to_thread(_run_sync_call)
    else:
        result = _run_sync_call()
    if inspect.isawaitable(result):
        return await result
    return result


class CommandDispatcher:
    """Executes palette commands with hooks, confirmation and async support."""

    def __init__(
        self,
        registry: CommandRegistry,
        *,
        hooks: HookRegistry | None = None,
        confirm: ConfirmCallback | None = None,
        sync_in_thread: bool = False,
        clock: Callable[[], float] | None = None,
        event_clock: Callable[[], float] | None = None,
    ) -> None:
        self.registry = registry
        self.hooks = hooks if hooks is not None else HookRegistry()
        self.confirm = confirm
        self.sync_in_thread = bool(sync_in_thread)
        self._clock = clock or time.perf_counter
        self._event_clock = event_clock or time.time

    def _elapsed_ms(self, started: float) -> float:
        try:
            return max(0.0, (float(self._clock()) - started) * 1000.0)
        except Exception:
            return 0.0

    async def _emit(
        self,
        hook: HookType,
        command: Command,
        parsed: ArgumentParseResult | None,
        context: CommandContext,
        *,
        result: CommandResult | None = None,
        error: BaseException | None = None,
        phase: str = "",
    ) -> tuple[BaseException, ...]:
        event = ExecutionEvent(
            hook=hook,
            command=command,
            arguments=tuple(parsed.tokens) if parsed is not None else (),
            raw_arguments=parsed.raw if parsed is not None else "",
            context=context,
            timestamp=float(self._event_clock()),
            result=result,
            error=error,
            phase=phase,
        )
        return await self.hooks.emit(event)

    async def execute(
        self,
        command_or_name: Command | str,
        raw_args: str | Sequence[Any] | None = "",
        *,
        context: CommandContext | None = None,
        confirm: ConfirmCallback | None = None,
        assume_confirmed: bool = False,
        timeout: float | None = None,
        record_history: bool = True,
        source: str = "palette",
    ) -> CommandResult:
        ctx = context if context is not None else CommandContext()
        if isinstance(command_or_name, Command):
            command: Command | None = command_or_name
        else:
            command = self.registry.get(str(command_or_name))
        if command is None:
            name = command_or_name.name if isinstance(command_or_name, Command) else str(command_or_name)
            result = CommandResult(
                command_name=name,
                ok=False,
                error=f"unknown command: {name}",
                error_type="unknown-command",
                phase="resolve",
            )
            await self._emit(
                HookType.ON_ERROR, command_or_name if isinstance(command_or_name, Command) else _placeholder(name),
                None, ctx, result=result, error=ArgumentError(result.error or ""), phase="resolve",
            )
            return result
        if not command.enabled:
            result = CommandResult(
                command_name=command.name,
                ok=False,
                error=f"command is disabled: {command.name}",
                error_type="disabled",
                phase="resolve",
            )
            await self._emit(HookType.ON_ERROR, command, None, ctx, result=result, phase="resolve")
            return result

        # Confirmation gate.
        if command.confirmation_required and not assume_confirmed:
            confirmer = confirm if confirm is not None else self.confirm
            approved = False
            if confirmer is not None:
                try:
                    answer = confirmer(command, ctx)
                    if inspect.isawaitable(answer):
                        answer = await answer
                    approved = bool(answer)
                except Exception as exc:  # noqa: BLE001
                    result = CommandResult(
                        command_name=command.name,
                        ok=False,
                        error=f"confirmation failed: {exc}",
                        error_type=type(exc).__name__,
                        phase="confirm",
                    )
                    await self._emit(HookType.ON_ERROR, command, None, ctx, result=result, error=exc, phase="confirm")
                    return result
            if not approved:
                result = CommandResult(
                    command_name=command.name,
                    ok=False,
                    cancelled=True,
                    error="confirmation required",
                    error_type="ConfirmationRequired",
                    phase="confirm",
                )
                await self._emit(HookType.ON_CANCEL, command, None, ctx, result=result, phase="confirm")
                return result

        # Argument parsing.
        try:
            parsed = parse_arguments(command, raw_args)
        except ArgumentError as exc:
            result = CommandResult(
                command_name=command.name,
                ok=False,
                error=str(exc),
                error_type="ArgumentError",
                phase="arguments",
            )
            await self._emit(HookType.ON_ERROR, command, None, ctx, result=result, error=exc, phase="arguments")
            return result

        # Before-execute hooks (may veto).
        try:
            await self._emit(HookType.BEFORE_EXECUTE, command, parsed, ctx, phase="before")
        except ExecutionVeto as exc:
            result = CommandResult(
                command_name=command.name,
                ok=False,
                error=str(exc) or "execution vetoed",
                error_type="ExecutionVeto",
                phase="hooks",
            )
            await self._emit(HookType.ON_ERROR, command, parsed, ctx, result=result, error=exc, phase="hooks")
            return result

        started = float(self._clock())
        try:
            invocation = _invoke_handler(
                command.handler,
                command,
                parsed,
                ctx,
                sync_in_thread=self.sync_in_thread,
            )
            if timeout is not None and timeout > 0:
                value = await asyncio.wait_for(invocation, timeout=float(timeout))
            else:
                value = await invocation
        except asyncio.CancelledError:
            duration = self._elapsed_ms(started)
            result = CommandResult(
                command_name=command.name,
                ok=False,
                cancelled=True,
                error="cancelled",
                error_type="CancelledError",
                duration_ms=duration,
                phase="execute",
                arguments=parsed.tokens,
            )
            if record_history and self.registry.history is not None:
                self.registry.history.record_result(command.name, success=False)
            await self._emit(HookType.ON_CANCEL, command, parsed, ctx, result=result, phase="execute")
            raise
        except asyncio.TimeoutError:
            duration = self._elapsed_ms(started)
            result = CommandResult(
                command_name=command.name,
                ok=False,
                error=f"command timed out after {timeout}s",
                error_type="TimeoutError",
                duration_ms=duration,
                phase="execute",
                arguments=parsed.tokens,
            )
            if record_history and self.registry.history is not None:
                self.registry.history.record_result(command.name, success=False)
            await self._emit(HookType.ON_ERROR, command, parsed, ctx, result=result, phase="execute")
            await self._emit(HookType.AFTER_EXECUTE, command, parsed, ctx, result=result, phase="execute")
            return result
        except Exception as exc:  # noqa: BLE001 - captured as structured result
            duration = self._elapsed_ms(started)
            is_arg_error = isinstance(exc, ArgumentError)
            phase = "arguments" if is_arg_error else "execute"
            result = CommandResult(
                command_name=command.name,
                ok=False,
                error=str(exc) or type(exc).__name__,
                error_type=type(exc).__name__,
                duration_ms=duration,
                phase=phase,
                arguments=parsed.tokens,
                metadata={"source": source},
            )
            if record_history and self.registry.history is not None:
                self.registry.history.record_result(command.name, success=False)
            await self._emit(HookType.ON_ERROR, command, parsed, ctx, result=result, error=exc, phase=phase)
            if not is_arg_error:
                await self._emit(HookType.AFTER_EXECUTE, command, parsed, ctx, result=result, phase=phase)
            return result

        duration = self._elapsed_ms(started)
        result = CommandResult(
            command_name=command.name,
            ok=True,
            value=value,
            duration_ms=duration,
            phase="execute",
            arguments=parsed.tokens,
            metadata={"source": source},
        )
        if record_history and self.registry.history is not None:
            self.registry.history.record_result(command.name, success=True)
        await self._emit(HookType.AFTER_EXECUTE, command, parsed, ctx, result=result, phase="execute")
        return result

    async def execute_command(
        self,
        command_or_name: Command | str,
        raw_args: str | Sequence[Any] | None = "",
        **kwargs: Any,
    ) -> CommandResult:
        return await self.execute(command_or_name, raw_args, **kwargs)

    def execute_sync(
        self,
        command_or_name: Command | str,
        raw_args: str | Sequence[Any] | None = "",
        **kwargs: Any,
    ) -> CommandResult:
        """Execute from synchronous code (not from inside a running loop)."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.execute(command_or_name, raw_args, **kwargs))
        raise RuntimeError(
            "execute_sync() cannot run inside an active event loop; "
            "await dispatcher.execute(...) instead"
        )


def _placeholder(name: str) -> Command:
    return Command(name=name or "unknown", title=name or "Unknown")


# Re-export convenience alias used by widget/launcher.
PaletteDispatcher = CommandDispatcher
