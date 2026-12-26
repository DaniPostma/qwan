"""Plain, JSON, and Rich output rendering for ``qwan config``.

The renderer accepts the dictionaries returned by :mod:`.operations` and
never depends on Rich being installed: if Rich is missing or output is
redirected, it degrades to deterministic plain text.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from typing import Any, Optional, TextIO

try:  # optional rich dependency
    from rich.console import Console as _RichConsole
    from rich.panel import Panel as _RichPanel
    from rich.table import Table as _RichTable
    from rich.text import Text as _RichText
except Exception:  # pragma: no cover - Rich is optional
    _RichConsole = None  # type: ignore[assignment]
    _RichPanel = None  # type: ignore[assignment]
    _RichTable = None  # type: ignore[assignment]
    _RichText = None  # type: ignore[assignment]


FORMATS = ("auto", "rich", "plain", "json")
COLOR_MODES = ("auto", "always", "never")


@dataclass
class OutputView:
    """Rendering options for one CLI invocation."""

    format: str = "auto"
    color: str = "auto"
    width: Optional[int] = None
    show_header: bool = True

    def resolved_format(self, stream: Optional[TextIO] = None) -> str:
        if self.format in ("json", "plain", "rich"):
            if self.format == "rich" and _RichConsole is None:
                return "plain"
            return self.format
        if self.format != "auto":
            return "plain"
        target = stream if stream is not None else sys.stdout
        try:
            interactive = bool(target.isatty())
        except Exception:
            interactive = False
        if not interactive:
            return "plain"
        return "rich" if _RichConsole is not None else "plain"

    @property
    def rich_color_enabled(self) -> bool:
        if self.color == "never":
            return False
        if self.color == "always":
            return True
        if os.environ.get("NO_COLOR") is not None:
            return False
        return True

    def make_console(self, stream: Optional[TextIO] = None):
        if _RichConsole is None:
            return None
        target = stream if stream is not None else sys.stdout
        kwargs: dict[str, Any] = {
            "file": target,
            "no_color": not self.rich_color_enabled,
            "highlight": False,
            "soft_wrap": False,
            "markup": False,
        }
        if self.width is not None:
            kwargs["width"] = self.width
        if self.color == "always":
            kwargs["force_terminal"] = True
            kwargs["color_system"] = "standard"
        return _RichConsole(**kwargs)


def compact_value(value: Any) -> str:
    """Format a config value deterministically for plain/table output."""

    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        text = repr(value)
        if "." not in text and "e" not in text and "E" not in text:
            text += ".0"
        return text
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        return str(value)


def value_with_presence(value: Any, present: bool) -> str:
    if not present:
        return "(unset)"
    if value is None:
        return "(unset)"
    if isinstance(value, str) and value == "":
        return '""'
    return compact_value(value)


def _table(rows: list[list[str]], headers: list[str], widths: Optional[list[int]] = None, show_header: bool = True) -> str:
    cols = len(headers)
    widths = list(widths) if widths else [0] * cols
    if not widths or len(widths) != cols:
        widths = [0] * cols
    for header, width in zip(headers, widths):
        widths[headers.index(header)] = max(width, len(header) if show_header else 0)
    for row in rows:
        for idx in range(cols):
            cell = row[idx] if idx < len(row) else ""
            widths[idx] = max(widths[idx], len(cell))
    lines: list[str] = []
    if show_header:
        lines.append("  ".join(headers[idx].ljust(widths[idx]) for idx in range(cols)).rstrip())
        lines.append("  ".join("-" * widths[idx] for idx in range(cols)))
    for row in rows:
        cells = [(row[idx] if idx < len(row) else "") for idx in range(cols)]
        lines.append("  ".join(cells[idx].ljust(widths[idx]) for idx in range(cols)).rstrip())
    return "\n".join(lines)


def _write_json(payload: dict[str, Any], stream: TextIO, *, success: bool = True, color: str = "auto") -> None:
    data = dict(payload)
    if success:
        data = {"ok": True, **data}
        if "ok" in payload:
            data["ok"] = bool(payload["ok"])
    # JSON output is never colorized and is newline terminated.
    stream.write(json.dumps(data, indent=2, ensure_ascii=False, sort_keys=False) + "\n")
    try:
        stream.flush()
    except Exception:
        pass


def _rich_table(
    console: Any,
    headers: list[str],
    rows: list[list[Any]],
    *,
    title: Optional[str] = None,
    styles: Optional[list[str]] = None,
) -> None:
    table = _RichTable(title=title, show_header=True, header_style="bold", expand=False)
    for idx, header in enumerate(headers):
        justify = "right" if idx == 2 and header.lower() in ("default value",) else "left"
        table.add_column(header, justify=justify, overflow="fold")
    for row in rows:
        table.add_row(*[_as_rich_cell(cell) for cell in row])
    console.print(table)


def _as_rich_cell(value: Any) -> Any:
    if isinstance(value, str):
        return value
    return compact_value(value)


def _emit_lines(lines: list[str], stream: TextIO) -> None:
    if lines:
        stream.write("\n".join(lines) + "\n")
    try:
        stream.flush()
    except Exception:
        pass


def _render_get(payload: dict[str, Any], view: OutputView, stream: TextIO, fmt: str) -> None:
    key = payload.get("key", "")
    value = payload.get("value")
    source = payload.get("source", "")
    origin = payload.get("origin", "")
    trace = payload.get("trace")
    description = payload.get("description", "")
    default = payload.get("default")
    env = payload.get("env", [])
    if fmt == "json":
        _write_json(_public_payload(payload), stream)
        return
    if fmt == "rich":
        console = view.make_console(stream)
        if console is None:
            fmt = "plain"
        else:
            table = _RichTable(show_header=False, box=None)
            table.add_column("field", style="bold")
            table.add_column("value")
            table.add_row("key", key)
            table.add_row("value", compact_value(value) if value is not None else "(unset)")
            table.add_row("source", str(source))
            table.add_row("origin", str(origin))
            if payload.get("profile_override"):
                table.add_row("profile override", str(payload.get("active_profile") or ""))
            table.add_row("default", compact_value(default) if default is not None else "(none)")
            if env:
                table.add_row("env", ", ".join(env))
            if description:
                table.add_row("description", str(description))
            console.print(table)
            if trace:
                trace_rows = [
                    [
                        str(c.get("layer", "")),
                        str(c.get("origin", "")),
                        "yes" if c.get("valid", True) else "invalid",
                        "profile" if c.get("profile_override") else "",
                        compact_value(c.get("value")) if c.get("valid", True) else str(c.get("error", "")),
                    ]
                    for c in trace
                ]
                _rich_table(
                    console,
                    ["layer", "origin", "valid", "kind", "value"],
                    trace_rows,
                    title=f"Precedence trace for {key}",
                )
            return
    # plain
    lines: list[str] = []
    lines.append(compact_value(value) if value is not None else "")
    if trace is not None:
        lines.append(f"# source: {source} ({origin})")
        for item in trace:
            if not item.get("valid", True):
                lines.append(f"# {item.get('layer')}: invalid ({item.get('origin')})")
            else:
                kind = "profile" if item.get("profile_override") else "base"
                shown = compact_value(item.get("value"))
                if item.get("layer") == "default":
                    shown += " (default)"
                lines.append(f"# {item.get('layer')} [{kind}] {shown} ({item.get('origin')})")
    _emit_lines(lines, stream)


def _public_payload(payload: dict[str, Any]) -> dict[str, Any]:
    out = dict(payload)
    out.pop("show_header", None)
    return out


def _render_list(payload: dict[str, Any], view: OutputView, stream: TextIO, fmt: str) -> None:
    keys = payload.get("keys", [])
    if fmt == "json":
        _write_json(_public_payload(payload), stream)
        return
    if fmt == "rich":
        console = view.make_console(stream)
        if console is None:
            fmt = "plain"
        else:
            rows = [
                [
                    item.get("key", ""),
                    value_with_presence(item.get("value"), True),
                    item.get("source", ""),
                    "yes" if item.get("profile_override") else "",
                    item.get("type", ""),
                ]
                for item in keys
            ]
            _rich_table(
                console,
                ["key", "value", "source", "profile", "type"],
                rows,
                title=f"QWAN config ({len(keys)} keys, profile={payload.get('active_profile') or 'none'})",
            )
            return
    if not view.show_header:
        for item in keys:
            _emit_lines([f"{item.get('key')} = {value_with_presence(item.get('value'), True)}"], stream)
        return
    rows = [
        [
            str(item.get("key", "")),
            value_with_presence(item.get("value"), True),
            str(item.get("source", "")),
        ]
        for item in keys
    ]
    _emit_lines(
        _table(rows, ["KEY", "VALUE", "SOURCE"], show_header=True).splitlines(),
        stream,
    )


def _render_profiles(payload: dict[str, Any], view: OutputView, stream: TextIO, fmt: str) -> None:
    profiles = payload.get("profiles", [])
    if fmt == "json":
        _write_json(_public_payload(payload), stream)
        return
    if fmt == "rich":
        console = view.make_console(stream)
        if console is None:
            fmt = "plain"
        else:
            rows = [
                [
                    ("* " if item.get("active") else "  ") + str(item.get("name", "")),
                    str(item.get("key_count", 0)),
                    ", ".join(item.get("layers", [])),
                    ", ".join(item.get("keys", [])),
                ]
                for item in profiles
            ]
            _rich_table(
                console,
                ["profile", "keys", "layers", "overrides"],
                rows,
                title=f"Profiles (active: {payload.get('active_profile') or 'none'})",
            )
            return
    rows = [
        [
            str(item.get("name", "")),
            "yes" if item.get("active") else "no",
            str(item.get("key_count", 0)),
            ",".join(item.get("layers", [])),
            ",".join(item.get("keys", [])),
        ]
        for item in profiles
    ]
    lines = _table(rows, ["PROFILE", "ACTIVE", "KEYS", "LAYERS", "OVERRIDES"], show_header=view.show_header).splitlines()
    if not profiles:
        lines = ["No profiles defined."]
    _emit_lines(lines, stream)


def _diagnostic_rows(diagnostics: list[dict[str, Any]]) -> list[list[str]]:
    rows: list[list[str]] = []
    for item in diagnostics:
        location = item.get("origin") or item.get("layer") or ""
        if item.get("line") is not None:
            col = item.get("column")
            location += f":{item.get('line')}" + (f":{col}" if col is not None else "")
        message = str(item.get("message", ""))
        if item.get("hint"):
            message += f" ({item.get('hint')})"
        rows.append(
            [
                str(item.get("severity", "error")),
                str(item.get("code", "")),
                str(item.get("key", "") or ""),
                str(item.get("layer", "") or ""),
                location,
                message,
            ]
        )
    return rows


def _render_validate(payload: dict[str, Any], view: OutputView, stream: TextIO, fmt: str) -> None:
    diagnostics = payload.get("diagnostics", [])
    if fmt == "json":
        _write_json(_public_payload(payload), stream)
        return
    ok = bool(payload.get("ok"))
    summary = (
        f"Config valid: {payload.get('keys_checked', 0)} keys, "
        f"{payload.get('errors', 0)} error(s), {payload.get('warnings', 0)} warning(s)"
        if ok
        else f"Config invalid: {payload.get('errors', 0)} error(s), {payload.get('warnings', 0)} warning(s)"
    )
    all_rows = _diagnostic_rows(diagnostics)
    if fmt == "rich":
        console = view.make_console(stream)
        if console is None:
            fmt = "plain"
        else:
            style = "green" if ok else "red"
            console.print(summary, style=style)
            if payload.get("active_profile"):
                console.print(f"active profile: {payload.get('active_profile')}")
            if all_rows:
                _rich_table(
                    console,
                    ["severity", "code", "key", "layer", "location", "message"],
                    all_rows,
                    title="Diagnostics",
                )
            return
    lines = [summary]
    if payload.get("active_profile"):
        lines.append(f"active profile: {payload.get('active_profile')}")
    if all_rows:
        lines.extend(_table(all_rows, ["SEVERITY", "CODE", "KEY", "LAYER", "LOCATION", "MESSAGE"]).splitlines())
    _emit_lines(lines, stream)


def _render_diff(payload: dict[str, Any], view: OutputView, stream: TextIO, fmt: str) -> None:
    changed = payload.get("changed", [])
    if fmt == "json":
        _write_json(_public_payload(payload), stream)
        return
    summary = (
        f"Config diff: {payload.get('from_label', payload.get('from'))} -> "
        f"{payload.get('to_label', payload.get('to'))} ({payload.get('count', len(changed))} change(s))"
    )
    if fmt == "rich":
        console = view.make_console(stream)
        if console is None:
            fmt = "plain"
        else:
            console.print(summary)
            if changed:
                rows = [
                    [
                        str(item.get("key", "")),
                        value_with_presence(item.get("before"), item.get("present_before", True)),
                        value_with_presence(item.get("after"), item.get("present_after", True)),
                        str(item.get("source_before", "")),
                        str(item.get("source_after", "")),
                    ]
                    for item in changed
                ]
                _rich_table(console, ["key", "before", "after", "from source", "to source"], rows)
            return
    lines = [summary]
    if changed:
        rows = [
            [
                str(item.get("key", "")),
                value_with_presence(item.get("before"), item.get("present_before", True)),
                value_with_presence(item.get("after"), item.get("present_after", True)),
            ]
            for item in changed
        ]
        lines.extend(_table(rows, ["KEY", "BEFORE", "AFTER"]).splitlines())
    else:
        lines.append("No differences.")
    _emit_lines(lines, stream)


def _render_set_unset(payload: dict[str, Any], view: OutputView, stream: TextIO, fmt: str) -> None:
    if fmt == "json":
        _write_json(_public_payload(payload), stream)
        return
    action = payload.get("action")
    key = payload.get("key", "")
    path = payload.get("path", "")
    profile = payload.get("profile")
    profile_text = f" [profile {profile}]" if profile else ""
    if action == "unset":
        removed = payload.get("removed", False)
        if fmt == "rich":
            console = view.make_console(stream)
            if console is not None:
                style = "green" if removed else "yellow"
                msg = f"unset {key}{profile_text} from {path}" if removed else f"{key}{profile_text} was not set in {path}"
                console.print(msg, style=style)
                return
        if removed:
            _emit_lines([f"unset {key}{profile_text} from {path}"], stream)
        else:
            _emit_lines([f"{key}{profile_text} was not set in {path}"], stream)
        return
    value = payload.get("value")
    if fmt == "rich":
        console = view.make_console(stream)
        if console is not None:
            console.print(f"set {key}{profile_text} = {compact_value(value)} in {path}", style="green")
            return
    _emit_lines([f"set {key}{profile_text} = {compact_value(value)} in {path}"], stream)


def _render_sources(payload: dict[str, Any], view: OutputView, stream: TextIO, fmt: str) -> None:
    if fmt == "json":
        _write_json(_public_payload(payload), stream)
        return
    lines: list[str] = []
    if fmt == "rich":
        console = view.make_console(stream)
        if console is None:
            fmt = "plain"
        else:
            console.print(
                f"cwd: {payload.get('cwd')}  project root: {payload.get('project_root')}  "
                f"active profile: {payload.get('active_profile') or 'none'} ({payload.get('profile_origin')})"
            )
            layer_rows = [
                [
                    f"{layer.get('rank')}. {layer.get('layer')}",
                    str(layer.get("origin", "")),
                    "yes" if layer.get("exists") else "no",
                    str(layer.get("count", len(layer.get("keys", {})))),
                ]
                for layer in payload.get("layers", [])
            ]
            _rich_table(console, ["precedence", "origin/path", "exists", "keys"], layer_rows, title="Config layers (highest → lowest)")
            key_rows = []
            for key, info in payload.get("keys", {}).items():
                key_rows.append(
                    [
                        key,
                        value_with_presence(info.get("value"), True),
                        str(info.get("source", "")),
                        str(info.get("origin", "")),
                    ]
                )
            if key_rows:
                _rich_table(console, ["key", "value", "source", "origin"], key_rows, title="Effective values")
            diags = payload.get("diagnostics", [])
            if diags:
                _rich_table(
                    console,
                    ["severity", "code", "key", "layer", "location", "message"],
                    _diagnostic_rows(diags),
                    title="Diagnostics",
                )
            return
    lines.append(
        f"cwd: {payload.get('cwd')}  project root: {payload.get('project_root')}  "
        f"active profile: {payload.get('active_profile') or 'none'} ({payload.get('profile_origin')})"
    )
    lines.append("")
    lines.append("Config layers (highest precedence first):")
    for layer in payload.get("layers", []):
        exists = "present" if layer.get("exists") else "absent"
        lines.append(
            f"  {layer.get('rank')}. {layer.get('layer', ''):<8} {exists:<8} {layer.get('origin', '')}"
        )
        layer_keys = layer.get("keys", {})
        if layer_keys:
            shown_keys = ", ".join(sorted(layer_keys)[:6])
            more = "" if len(layer_keys) <= 6 else f" (+{len(layer_keys) - 6} more)"
            lines.append(f"       keys: {shown_keys}{more}")
        for diag_item in layer.get("diagnostics", []):
            lines.append(f"       ! {diag_item.get('code')}: {diag_item.get('message')}")
    key_entries = payload.get("keys", {})
    if key_entries:
        lines.append("")
        lines.append("Effective values:")
        rows = [
            [
                key,
                value_with_presence(info.get("value"), True),
                str(info.get("source", "")),
                str(info.get("origin", "")),
            ]
            for key, info in key_entries.items()
        ]
        lines.extend(_table(rows, ["KEY", "VALUE", "SOURCE", "ORIGIN"]).splitlines())
    if payload.get("diagnostics"):
        lines.append("")
        lines.append("Diagnostics:")
        lines.extend(
            _table(
                _diagnostic_rows(payload["diagnostics"]),
                ["SEVERITY", "CODE", "KEY", "LAYER", "LOCATION", "MESSAGE"],
            ).splitlines()
        )
    _emit_lines(lines, stream)


def _render_schema(payload: dict[str, Any], view: OutputView, stream: TextIO, fmt: str) -> None:
    if fmt == "json":
        _write_json(_public_payload(payload), stream)
        return
    if "key" in payload and isinstance(payload["key"], dict):
        spec = payload["key"]
        lines = [
            f"key:         {spec.get('key')}",
            f"type:        {spec.get('type_label')}",
            f"default:     {compact_value(spec.get('default')) if spec.get('default') is not None else '(none)'}",
            f"env:         {', '.join(spec.get('env', []))}",
            f"description: {spec.get('description', '')}",
        ]
        for attr in ("choices", "min", "max", "min_length", "max_length", "pattern"):
            if attr in spec:
                lines.append(f"{attr + ':':<12} {spec[attr]}")
        _emit_lines(lines, stream)
        return
    keys = payload.get("keys", [])
    rows = [
        [
            str(item.get("key", "")),
            str(item.get("type_label", "")),
            compact_value(item.get("default")) if item.get("default") is not None else "(none)",
            ",".join(item.get("env", [])),
            str(item.get("description", "")),
        ]
        for item in keys
    ]
    _emit_lines(
        _table(rows, ["KEY", "TYPE", "DEFAULT", "ENV", "DESCRIPTION"], show_header=view.show_header).splitlines(),
        stream,
    )


def _render_message(payload: dict[str, Any], view: OutputView, stream: TextIO, fmt: str) -> None:
    if fmt == "json":
        _write_json(_public_payload(payload), stream)
        return
    lines = [str(payload.get("message", ""))]
    _emit_lines(lines, stream)


def emit(
    command: str,
    payload: dict[str, Any],
    view: OutputView,
    stream: Optional[TextIO] = None,
) -> int:
    """Render a successful command payload; returns 0."""

    target = stream if stream is not None else sys.stdout
    fmt = view.resolved_format(target)
    if command == "get":
        _render_get(payload, view, target, fmt)
    elif command in ("list", "ls"):
        _render_list(payload, view, target, fmt)
    elif command == "profiles":
        _render_profiles(payload, view, target, fmt)
    elif command == "validate":
        _render_validate(payload, view, target, fmt)
    elif command == "diff":
        _render_diff(payload, view, target, fmt)
    elif command in ("set", "unset"):
        _render_set_unset(payload, view, target, fmt)
    elif command in ("sources", "source", "show"):
        _render_sources(payload, view, target, fmt)
    elif command == "schema":
        _render_schema(payload, view, target, fmt)
    else:
        _render_message(payload, view, target, fmt)
    return 0


def emit_error(
    error_payload: dict[str, Any],
    view: OutputView,
    stream: Optional[TextIO] = None,
) -> int:
    """Render a structured error; returns an appropriate non-zero exit code."""

    target = stream if stream is not None else sys.stderr
    fmt = view.resolved_format(target)
    if fmt == "json":
        payload = {"ok": False}
        payload.update(error_payload)
        payload["ok"] = False
        target.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
        try:
            target.flush()
        except Exception:
            pass
        return 1
    diagnostics = error_payload.get("diagnostics", [])
    message = error_payload.get("error") or "config command failed"
    if fmt == "rich" and view.make_console(target) is not None:
        console = view.make_console(target)
        console.print(f"error: {message}", style="bold red")
        rows = _diagnostic_rows(diagnostics)
        if rows:
            _rich_table(console, ["severity", "code", "key", "layer", "location", "message"], rows)
        return 1
    lines = [f"error: {message}"]
    rows = _diagnostic_rows(diagnostics)
    if rows:
        lines.extend(_table(rows, ["SEVERITY", "CODE", "KEY", "LAYER", "LOCATION", "MESSAGE"]).splitlines())
    for line in lines:
        target.write(line + "\n")
    try:
        target.flush()
    except Exception:
        pass
    return 1


__all__ = [
    "COLOR_MODES",
    "FORMATS",
    "OutputView",
    "compact_value",
    "emit",
    "emit_error",
    "value_with_presence",
]
