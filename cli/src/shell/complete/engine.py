"""Completion engine: parses partial QWAN command lines and resolves candidates."""

from __future__ import annotations

import inspect
import os
import shlex
from dataclasses import replace
from typing import Any, Callable, Iterable, Sequence

from .cache import DEFAULT_CACHE, CompletionCache, digest_spec
from .model import (
    ArgumentSpec,
    CommandSpec,
    CompletionCandidate,
    CompletionContext,
    CompletionRequest,
    CompletionResult,
    CompletionSpec,
    OptionSpec,
    coerce_candidates,
)
from .providers import DEFAULT_PROVIDERS, ProviderRegistry
from .registry import CommandRegistry, spec_from_registry


class CompletionEngine:
    """Evaluate completions against a :class:`CompletionSpec`."""

    def __init__(
        self,
        spec: CompletionSpec,
        *,
        providers: ProviderRegistry | None = None,
        cache: CompletionCache | None = None,
        shell: str = "",
        max_candidates: int = 256,
        use_cache: bool = True,
    ) -> None:
        self.spec = spec
        self.providers = providers if providers is not None else DEFAULT_PROVIDERS
        self.cache = cache if cache is not None else DEFAULT_CACHE
        self.shell = shell
        self.max_candidates = max(1, int(max_candidates))
        self.use_cache = bool(use_cache)
        self._digest = digest_spec(spec)

    @classmethod
    def from_registry(
        cls,
        registry: Any,
        *,
        providers: ProviderRegistry | None = None,
        cache: CompletionCache | None = None,
        prog: str = "qwan",
        description: str = "",
        version: str = "",
        **kwargs: Any,
    ) -> "CompletionEngine":
        spec = spec_from_registry(
            registry,
            prog=prog,
            description=description,
            version=version,
            cache=cache,
        )
        return cls(spec, providers=providers, cache=cache, **kwargs)

    def refresh(self, spec: CompletionSpec | None = None) -> None:
        if spec is not None:
            self.spec = spec
        self._digest = digest_spec(self.spec)
        self.cache.responses.clear()

    def clear_cache(self) -> None:
        self.cache.clear()

    def complete(
        self,
        words: Sequence[str] | str,
        *,
        cursor: int | None = None,
        cwd: str | None = None,
        shell: str | None = None,
    ) -> CompletionResult:
        if isinstance(words, str):
            words = [words]
        raw_words = [str(word) for word in words]
        if not raw_words:
            raw_words = [""]
        if cursor is None:
            cursor = len(raw_words) - 1
        cursor = max(0, min(int(cursor), len(raw_words)))
        if cursor >= len(raw_words):
            effective = raw_words + [""]
            cursor = len(effective) - 1
        else:
            effective = raw_words[: cursor + 1]
        current = effective[cursor] if cursor < len(effective) else ""
        before = tuple(effective[:-1]) if cursor == len(effective) - 1 else tuple(effective[:cursor])

        working_dir = cwd if cwd is not None else os.getcwd()
        command_path, command, positional_index, pending_option, end_of_options, failed = self._parse_before(before)
        context = CompletionContext(
            words=tuple(effective),
            current=current,
            cwd=working_dir,
            command_path=command_path,
            positional_index=positional_index,
            pending_option=pending_option,
            expecting_value=pending_option is not None,
            end_of_options=end_of_options,
        )

        if failed:
            return CompletionResult([], context, replace_from=0)

        selected_shell = shell if shell is not None else self.shell
        candidates: list[CompletionCandidate] = []

        equals_option: OptionSpec | None = None
        equals_prefix = ""
        equals_value_prefix = ""
        if not end_of_options and current.startswith("-") and "=" in current and not current.startswith("--="):
            opt_part, _, value_part = current.partition("=")
            candidate_option = self._find_option(opt_part, command)
            if candidate_option is not None and candidate_option.takes_value:
                equals_option = candidate_option
                equals_prefix = opt_part + "="
                equals_value_prefix = value_part

        if pending_option is not None:
            candidates = self._complete_value(
                pending_option,
                prefix=current,
                context=context,
                command_path=command_path,
                command=command,
                shell=selected_shell,
                argument=None,
            )
        elif equals_option is not None:
            value_candidates = self._complete_value(
                equals_option,
                prefix=equals_value_prefix,
                context=context,
                command_path=command_path,
                command=command,
                shell=selected_shell,
                argument=None,
            )
            candidates = [
                replace(
                    candidate,
                    value=equals_prefix + candidate.value,
                    display=equals_prefix + (candidate.display or candidate.value),
                )
                for candidate in value_candidates
            ]
        elif not end_of_options and current.startswith("-"):
            candidates = self._complete_options(current, command)
        else:
            if command is None:
                if not failed:
                    candidates = self._complete_commands(current)
            else:
                candidates = self._complete_command_positional(
                    command,
                    command_path=command_path,
                    positional_index=positional_index,
                    current=current,
                    context=context,
                    shell=selected_shell,
                )

        filtered: list[CompletionCandidate] = []
        seen: set[str] = set()
        for candidate in sorted(candidates, key=lambda item: item.sort_key):
            if candidate.value == "" and current != "":
                continue
            if not self._prefix_matches(candidate.value, current):
                continue
            if candidate.value in seen:
                continue
            seen.add(candidate.value)
            filtered.append(candidate)
            if len(filtered) >= self.max_candidates:
                break
        return CompletionResult(filtered, context, replace_from=0)

    complete_line = complete
    complete_words = complete

    def complete_argv(
        self,
        argv: Sequence[str] | str,
        *,
        cwd: str | None = None,
        shell: str | None = None,
    ) -> CompletionResult:
        """Complete argv possibly including the program name at index 0."""
        if isinstance(argv, str):
            words = self._split_line(argv)
        else:
            words = [str(word) for word in argv]
        if words:
            first = os.path.basename(words[0])
            if words[0] == self.spec.prog or first == os.path.basename(self.spec.prog):
                words = words[1:]
        return self.complete(words, cwd=cwd, shell=shell)

    @staticmethod
    def _split_line(line: str) -> list[str]:
        trailing_space = line.endswith((" ", "\t"))
        try:
            lexer = shlex.shlex(line, posix=True)
            lexer.whitespace_split = True
            lexer.commenters = ""
            tokens = list(lexer)
        except ValueError:
            tokens = line.split()
        if not tokens:
            return [""]
        if trailing_space:
            tokens.append("")
        return tokens

    def _prefix_matches(self, value: str, prefix: str) -> bool:
        if prefix == "":
            return True
        if value.startswith(prefix):
            return True
        if os.name == "nt":
            return value.casefold().startswith(prefix.casefold())
        return False

    def _parse_before(
        self, before: Sequence[str]
    ) -> tuple[tuple[str, ...], CommandSpec | None, int, OptionSpec | None, bool, bool]:
        command_path: list[str] = []
        command: CommandSpec | None = None
        positional_index = 0
        pending: OptionSpec | None = None
        end_of_options = False
        failed = False

        for token in before:
            if pending is not None:
                pending = None
                continue
            if not end_of_options and token == "--":
                end_of_options = True
                continue
            if not end_of_options and token.startswith("-") and token != "-":
                option, consumed_value = self._parse_option_token(token, command)
                if option is not None and option.takes_value and not consumed_value:
                    pending = option
                continue
            if command is None:
                if positional_index == 0:
                    child = self.spec.find_command(token)
                    if child is not None:
                        command = child
                        command_path = [child.name]
                        positional_index = 0
                    else:
                        failed = True
                    continue
                positional_index += 1
                continue
            if command.has_subcommands and positional_index == 0:
                child = command.find_subcommand(token)
                if child is not None:
                    command = child
                    command_path.append(child.name)
                    positional_index = 0
                    continue
                if command.arguments:
                    positional_index += 1
                    continue
                # Unknown subcommand: mark failure so completion stops.
                failed = True
                continue
            positional_index += 1

        return tuple(command_path), command, positional_index, pending, end_of_options, failed

    def _parse_option_token(self, token: str, command: CommandSpec | None) -> tuple[OptionSpec | None, bool]:
        name = token
        consumed_value = False
        if token.startswith("--") and "=" in token:
            name, _, _ = token.partition("=")
            consumed_value = True
            option = self._find_option(name, command)
            if option is not None and not option.takes_value:
                return option, False
            return option, bool(option is not None and option.takes_value)
        option = self._find_option(name, command)
        if option is not None:
            return option, False
        if token.startswith("-") and not token.startswith("--") and len(token) > 2:
            short = token[:2]
            option = self._find_option(short, command)
            if option is not None and option.takes_value:
                return option, True
        return None, False

    def _find_option(self, token: str, command: CommandSpec | None) -> OptionSpec | None:
        if command is not None:
            option = command.get_option(token)
            if option is not None:
                return option
        return self.spec.get_global_option(token)

    def _complete_commands(self, prefix: str) -> list[CompletionCandidate]:
        result: list[CompletionCandidate] = []
        for command in self.spec.iter_commands():
            result.append(
                CompletionCandidate(
                    value=command.name,
                    description=command.description,
                    kind="command",
                )
            )
            for alias in command.aliases:
                if alias != command.name:
                    result.append(
                        CompletionCandidate(
                            value=alias,
                            description=f"alias for {command.name}: {command.description}".strip(": "),
                            kind="command",
                        )
                    )
        return result

    def _complete_options(self, prefix: str, command: CommandSpec | None) -> list[CompletionCandidate]:
        result: list[CompletionCandidate] = []
        seen: set[str] = set()
        options: list[OptionSpec] = []
        if command is not None:
            options.extend(command.options)
        options.extend(self.spec.global_options)
        for option in options:
            if option.hidden:
                continue
            names = option.names
            for name in names:
                if name in seen:
                    continue
                seen.add(name)
                description = option.description
                if option.takes_value and option.value_name:
                    description = f"{description} <{option.value_name}>".strip()
                result.append(
                    CompletionCandidate(
                        value=name,
                        description=description,
                        kind="flag" if not option.takes_value else "option",
                    )
                )
        return result

    def _complete_command_positional(
        self,
        command: CommandSpec,
        *,
        command_path: tuple[str, ...],
        positional_index: int,
        current: str,
        context: CompletionContext,
        shell: str,
    ) -> list[CompletionCandidate]:
        candidates: list[CompletionCandidate] = []
        subcommand_candidates: list[CompletionCandidate] = []
        if command.has_subcommands and positional_index == 0:
            for child in command.subcommands.values():
                if child.hidden:
                    continue
                subcommand_candidates.append(
                    CompletionCandidate(
                        value=child.name,
                        description=child.description,
                        kind="command",
                    )
                )
                for alias in child.aliases:
                    if alias != child.name:
                        subcommand_candidates.append(
                            CompletionCandidate(
                                value=alias,
                                description=f"alias for {child.name}: {child.description}".strip(": "),
                                kind="command",
                            )
                        )
            candidates.extend(subcommand_candidates)

        argument = self._argument_at(command, positional_index)
        include_argument = argument is not None
        if command.has_subcommands and positional_index == 0 and subcommand_candidates:
            matching_subcommands = [
                candidate
                for candidate in subcommand_candidates
                if self._prefix_matches(candidate.value, current)
            ]
            if matching_subcommands and not command.arguments:
                include_argument = False
            elif matching_subcommands and current:
                include_argument = False
        if include_argument and argument is not None:
            candidates.extend(
                self._complete_argument(
                    argument,
                    prefix=current,
                    context=context,
                    command_path=command_path,
                    command=command,
                    shell=shell,
                )
            )
        return candidates

    @staticmethod
    def _argument_at(command: CommandSpec, index: int) -> ArgumentSpec | None:
        if index < len(command.arguments):
            return command.arguments[index]
        if command.arguments:
            last = command.arguments[-1]
            if last.repeatable:
                return last
        return None

    def _complete_argument(
        self,
        argument: ArgumentSpec,
        *,
        prefix: str,
        context: CompletionContext,
        command_path: tuple[str, ...],
        command: CommandSpec,
        shell: str,
    ) -> list[CompletionCandidate]:
        if argument.hidden:
            return []
        request = CompletionRequest(
            context=context,
            kind=argument.kind,
            prefix=prefix,
            command_path=command_path,
            command=command,
            argument=argument,
            spec=self.spec,
            shell=shell,
        )
        if argument.provider is not None:
            return self._invoke_provider(argument.provider, request)
        if argument.choices:
            return [
                CompletionCandidate(value=choice, description=argument.description, kind="choice")
                for choice in argument.choices
            ]
        if argument.kind and argument.kind not in ("value", "string", "text"):
            return self._complete_dynamic(argument.kind, request)
        return []

    def _complete_value(
        self,
        option: OptionSpec,
        *,
        prefix: str,
        context: CompletionContext,
        command_path: tuple[str, ...],
        command: CommandSpec | None,
        shell: str,
        argument: ArgumentSpec | None,
    ) -> list[CompletionCandidate]:
        request = CompletionRequest(
            context=context,
            kind=option.value_kind or "value",
            prefix=prefix,
            command_path=command_path,
            command=command,
            option=option,
            argument=argument,
            spec=self.spec,
            shell=shell,
        )
        if option.provider is not None:
            return self._invoke_provider(option.provider, request)
        if option.choices:
            return [
                CompletionCandidate(value=choice, description=option.description, kind="choice")
                for choice in option.choices
            ]
        if option.value_kind:
            return self._complete_dynamic(option.value_kind, request)
        return []

    def _invoke_provider(self, provider: Any, request: CompletionRequest) -> list[CompletionCandidate]:
        callable_provider = provider
        if not callable(callable_provider) and hasattr(callable_provider, "complete"):
            callable_provider = callable_provider.complete
        if not callable(callable_provider):
            return []
        try:
            signature = inspect.signature(callable_provider)
            parameters = [
                parameter
                for parameter in signature.parameters.values()
                if parameter.kind
                in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
                and parameter.default is inspect.Parameter.empty
            ]
        except (TypeError, ValueError):
            parameters = []
        try:
            if len(parameters) >= 2:
                result = callable_provider(request.prefix, request)
            else:
                result = callable_provider(request)
        except Exception:
            return []
        if result is None:
            return []
        return coerce_candidates(result, kind=request.kind or "value")

    def _complete_dynamic(self, kind: str, request: CompletionRequest) -> list[CompletionCandidate]:
        canonical = self.providers.canonical_kind(kind)
        if canonical in ("choice",):
            return self.providers.complete(kind, request)
        provider = self.providers.provider_for(kind)
        if provider is None:
            return []
        if not self.use_cache:
            return self.providers.complete(kind, request)
        key = self.cache.provider_key(
            canonical,
            request.prefix,
            request.cwd,
            version=self._digest,
            extra=(id(self.providers),),
        )
        cached = self.cache.providers.get(key)
        if cached is not None:
            return list(cached)
        results = self.providers.complete(kind, request)
        self.cache.providers.set(key, list(results))
        return results


def complete(
    words: Sequence[str] | str,
    spec: CompletionSpec | None = None,
    *,
    registry: Any = None,
    providers: ProviderRegistry | None = None,
    cache: CompletionCache | None = None,
    cwd: str | None = None,
    shell: str = "",
) -> list[CompletionCandidate]:
    """Convenience function returning candidates for a command line."""
    if spec is None:
        if registry is not None:
            spec = spec_from_registry(registry, cache=cache)
        else:
            from .builtins import build_default_spec

            spec = build_default_spec()
    engine = CompletionEngine(spec, providers=providers, cache=cache, shell=shell)
    return engine.complete(words, cwd=cwd).candidates
