"""Argument prompts, validation, coercion, and route prefill for palette commands."""

from __future__ import annotations

import shlex
from typing import Any, Mapping, Optional, Sequence

from .models import (
    ARGUMENT_ERROR,
    ArgumentPrompt,
    ArgumentSpec,
    ConfirmationRequest,
    ExecutionResult,
    PaletteCommand,
)


def coerce_value(spec: ArgumentSpec, raw: Any) -> Any:
    """Coerce a raw input value according to an argument spec."""

    if raw is None:
        return spec.default
    if spec.kind == "bool":
        if isinstance(raw, bool):
            return raw
        text = str(raw).strip().lower()
        if text in {"1", "true", "yes", "on", "y"}:
            return True
        if text in {"0", "false", "no", "off", "n", ""}:
            return False
        raise ValueError(f"{spec.name} expects true or false (got {raw!r})")
    text = str(raw).strip()
    if text == "":
        return spec.default
    if spec.kind == "int":
        try:
            return int(text)
        except ValueError as exc:
            raise ValueError(f"{spec.name} expects an integer (got {text!r})") from exc
    if spec.kind == "choice":
        if text not in spec.choices:
            choices = ", ".join(spec.choices)
            raise ValueError(
                f"{spec.name} expects one of: {choices} (got {text!r})"
            )
        return text
    if spec.kind == "path":
        return text
    return text


def validate_arguments(
    command: PaletteCommand,
    values: Mapping[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    """Validate and coerce arguments; return ``(clean_values, errors)``."""

    clean: dict[str, Any] = {}
    errors: list[str] = []
    for spec in command.arguments:
        raw = values.get(spec.name)
        if raw is None or (isinstance(raw, str) and raw.strip() == ""):
            if spec.default is not None:
                clean[spec.name] = spec.default
                continue
            if spec.required:
                errors.append(f"{spec.name} is required")
            continue
        try:
            clean[spec.name] = coerce_value(spec, raw)
        except ValueError as exc:
            errors.append(str(exc))
    return clean, errors


def parse_inline_arguments(
    command: PaletteCommand,
    tail: str,
) -> dict[str, Any]:
    """Parse trailing command text into argument values.

    Supports ``name=value`` pairs and positional values in declaration order.
    Values with spaces may be quoted using shell-like quoting.
    """

    text = str(tail or "").strip()
    if not text:
        return {}
    try:
        tokens = shlex.split(text)
    except ValueError:
        tokens = text.split()
    by_name = {spec.name: spec for spec in command.arguments}
    positional = [spec for spec in command.arguments if spec.kind != "bool"]
    values: dict[str, Any] = {}
    pos_index = 0
    for token in tokens:
        if "=" in token and not token.startswith("="):
            key, raw = token.split("=", 1)
            if key in by_name:
                spec = by_name[key]
                if spec.kind == "bool":
                    values[key] = raw.lower() in {"1", "true", "yes", "on"}
                else:
                    values[key] = raw
                continue
        while pos_index < len(positional) and positional[pos_index].name in values:
            pos_index += 1
        if pos_index >= len(positional):
            break
        spec = positional[pos_index]
        if spec.kind == "bool":
            values[spec.name] = token.lower() in {"1", "true", "yes", "on"}
        else:
            values[spec.name] = token
        pos_index += 1
    return values


def build_argument_prompt(
    command: PaletteCommand,
    *,
    prefill: Optional[Mapping[str, Any]] = None,
    history: Any = None,
    previous: Optional[Mapping[str, Any]] = None,
) -> ArgumentPrompt:
    """Build the inline prompt model with prefilled values and history."""

    values: dict[str, Any] = {}
    for spec in command.arguments:
        if spec.default is not None:
            values[spec.name] = spec.default
    if previous:
        for key, value in previous.items():
            if value is not None:
                values[str(key)] = value
    if prefill:
        for key, value in prefill.items():
            if value is not None:
                values[str(key)] = value
    focus = ""
    for spec in command.arguments:
        if command.arguments and spec.name not in values:
            focus = focus or spec.name
        suggestions: list[str] = []
        if history is not None:
            try:
                suggestions = history.argument_suggestions(command.id, spec.name)
            except Exception:
                suggestions = []
        if suggestions and spec.name not in values:
            values[spec.name] = suggestions[0]
    if not focus:
        for spec in command.arguments:
            current = values.get(spec.name)
            if spec.required and (current is None or str(current).strip() == ""):
                focus = spec.name
                break
    if not focus and command.arguments:
        focus = command.arguments[0].name
    return ArgumentPrompt(
        command_id=command.id,
        title=command.title,
        fields=list(command.arguments),
        values=values,
        focus_field=focus,
    )


def resolve_route_template(route: str, values: Mapping[str, Any]) -> str:
    """Fill ``{name}`` placeholders in a route template."""

    if not route:
        return ""
    text = str(route)
    for key, value in values.items():
        if value is None:
            continue
        text = text.replace("{" + str(key) + "}", str(value))
    return text


def prompt_error(prompt: ArgumentPrompt, message: str) -> ExecutionResult:
    prompt.error = message
    return ExecutionResult(
        ok=False,
        command_id=prompt.command_id,
        status="Argument required",
        error=message,
        error_code=ARGUMENT_ERROR,
    )


def build_confirmation(
    command: PaletteCommand,
    values: Mapping[str, Any],
) -> ConfirmationRequest:
    template = command.confirm or f"Run {command.title}? This changes local project state."
    return ConfirmationRequest(
        command_id=command.id,
        title=command.title,
        template=template,
        arguments=dict(values),
        default_focus="cancel",
        confirm_label=command.title,
        cancel_label="Cancel",
    )


def submit_prompt(
    command: PaletteCommand,
    prompt: ArgumentPrompt,
    values: Optional[Mapping[str, Any]] = None,
) -> tuple[dict[str, Any], list[str]]:
    """Apply submitted values to a prompt and validate them."""

    if values:
        prompt.values.update({str(k): v for k, v in values.items()})
    clean, errors = validate_arguments(command, prompt.values)
    if errors:
        prompt.error = errors[0]
    else:
        prompt.error = ""
        # Persist resolved values for next prompt prefill.
        for key, value in clean.items():
            if value is not None:
                prompt.values[key] = value
    return clean, errors


__all__ = [
    "build_argument_prompt",
    "build_confirmation",
    "coerce_value",
    "parse_inline_arguments",
    "prompt_error",
    "resolve_route_template",
    "submit_prompt",
    "validate_arguments",
]
