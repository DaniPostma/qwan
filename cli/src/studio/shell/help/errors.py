"""Error-code help mappings required by VB-071 and §8.4/§8.5.

Every user-facing error code has a help topic with plain-language cause,
safe fixes, local docs links, and a real CLI equivalent.
"""

from __future__ import annotations

from typing import Optional

from .glyphs import wrap
from .models import DocsLink, ErrorHelp, TopicSection
from .topics import find_topic


def _error(
    code: str,
    title: str,
    summary: str,
    causes: tuple[str, ...],
    fixes: tuple[str, ...],
    *,
    topics: tuple[str, ...] = (),
    cli_hint: str = "",
    docs: tuple[DocsLink, ...] = (),
) -> ErrorHelp:
    return ErrorHelp(
        code=code,
        title=title,
        summary=summary,
        causes=causes,
        fixes=fixes,
        docs=docs
        or (DocsLink("Troubleshooting", "docs/guides/troubleshooting.md", commands=("qwan doctor",)),),
        topics=topics or ("errors", "troubleshooting"),
        cli_hint=cli_hint,
    )


ERROR_HELP: tuple[ErrorHelp, ...] = (
    _error(
        "E_INDEX_LOCKED",
        "Retrieval index is locked",
        "Another local process is building or writing the index.",
        (
            "An ingest or rebuild is still running in this or another terminal.",
            "A stale lock file was left by an interrupted process.",
        ),
        (
            "Wait for the running build to finish, then retry the query or rebuild.",
            "Inspect the lock owner shown in the panel; only remove a stale lock when no build is running.",
            "Use 'qwan doctor' to check index lock state and ownership.",
        ),
        topics=("station_index", "rebuild", "stale_index"),
        cli_hint="qwan doctor",
    ),
    _error(
        "E_BACKEND_INDEX",
        "Index could not be read",
        "The local retrieval index is unreadable or its checksum does not match.",
        (
            "The index file was truncated by an interrupted write.",
            "A source or embedding model changed and the index is stale or corrupt.",
            "Storage is not readable by the current user.",
        ),
        (
            "Rebuild the index from local sources with 'Retrieval: Rebuild index'.",
            "Verify the artifact and check disk space; previous index writes are atomic.",
            "Run 'qwan doctor' to inspect index paths and permissions.",
        ),
        topics=("station_index", "stale_index", "rebuild"),
        cli_hint="qwan doctor",
    ),
    _error(
        "E_BACKEND_MODEL",
        "Local model unavailable",
        "The requested local model could not be loaded for inference or embedding.",
        (
            "The model artifact path does not exist or is not a qbin file.",
            "The artifact format version is incompatible with this runtime.",
            "The local embedding model required by the index has changed.",
        ),
        (
            "Check the model path with 'qwan inspect <path>'.",
            "Compile the model spec with 'qwan compile' if the artifact is missing.",
            "Rebuild the index after changing the local embedding model.",
        ),
        topics=("qbin", "adapter", "embedding"),
        cli_hint="qwan compile model.qms -o out/model.qbin",
    ),
    _error(
        "E_BACKEND_RUNTIME",
        "Local runtime failed",
        "The native runtime reported an execution failure for this operation.",
        (
            "A required local runtime executable is missing or incompatible.",
            "A job was cancelled or a resource limit was reached.",
            "An unsupported model or quantization combination was requested.",
        ),
        (
            "Run 'qwan doctor' to verify local runtime availability.",
            "Retry with a fresh run; cancelled jobs are a state, not data loss.",
            "See the troubleshooting guide for runtime diagnostics.",
        ),
        topics=("local_privacy", "adapter"),
        cli_hint="qwan doctor",
    ),
    _error(
        "E_BACKEND_COMPILER",
        "Local compiler failed",
        "The compiler backend could not produce the requested qbin artifact.",
        (
            "The model spec has validation diagnostics.",
            "The existing output is an incompatible qbin version and --force was not used.",
            "The compiler executable is not available on PATH.",
        ),
        (
            "Fix the diagnostics reported with file:line:column, then recompile.",
            "Use 'qwan compile --check model.qms' to validate without writing.",
            "Set QWAN_COMPILER or run 'qwan doctor' to check tool availability.",
        ),
        topics=("qbin", "getting_started"),
        cli_hint="qwan compile --check model.qms",
    ),
    _error(
        "E_INTEGRITY",
        "Artifact integrity check failed",
        "A qbin artifact or index failed checksum or schema validation.",
        (
            "The artifact was modified, truncated, or copied incompletely.",
            "The index references chunks that no longer match stored metadata.",
            "A legacy or incompatible format was opened.",
        ),
        (
            "Verify the artifact and recompile from the local model spec.",
            "Never continue past an integrity error; no silent ignore is offered.",
            "Compare the expected and actual short hashes shown in the panel.",
        ),
        topics=("qbin", "station_index", "rebuild"),
        cli_hint="qwan inspect out/model.qbin",
        docs=(
            DocsLink("Troubleshooting", "docs/guides/troubleshooting.md", commands=("qwan inspect",)),
            DocsLink("Qbin v2 overview", "docs/qbin-v2-overview.md"),
        ),
    ),
    _error(
        "E_THEME_INVALID",
        "Theme file is invalid",
        "A custom theme file failed schema validation; the active theme was not changed.",
        (
            "A required theme field is missing or a non-canonical token name was used.",
            "A colour value is not valid hex, x256, or ansi16.",
            "A base theme reference is unknown or cyclic, or the file exceeds 64 KiB.",
        ),
        (
            "Fix the field named in the error (file, key, expected vs actual).",
            "Choose a built-in theme with F2 or --theme until the file is valid.",
            "Keep custom themes under the user or project theme directory.",
        ),
        topics=("config", "accessibility"),
        cli_hint="qwan config set ui.theme qwan-dark",
        docs=(
            DocsLink("Theme spec", "docs/spec/cli-theme.md"),
            DocsLink("Configuration guide", "docs/guides/config.md"),
        ),
    ),
    _error(
        "E_THEME_CONTRAST",
        "Theme contrast is below the required threshold",
        "A custom theme token pair failed contrast validation; the theme was rejected.",
        (
            "A text or surface token pair does not meet the minimum contrast ratio.",
            "A custom theme overrode a semantic token with an unsuitable value.",
        ),
        (
            "Adjust the named token pair using the reported ratios and threshold.",
            "Use a built-in theme (qwan-dark, qwan-light, qwan-high-contrast) as a starting point.",
            "Re-validate the theme file before selecting it.",
        ),
        topics=("accessibility", "config"),
        cli_hint="qwan config set ui.theme qwan-high-contrast",
        docs=(DocsLink("Theme spec", "docs/spec/cli-theme.md"),),
    ),
    _error(
        "E_CONFIG_INVALID",
        "Configuration is invalid",
        "A config value, key, or theme name is unknown or has the wrong type.",
        (
            "An unknown key or theme name was supplied.",
            "A value has the wrong type or is outside the allowed range.",
            "The config file could not be parsed.",
        ),
        (
            "List valid keys and values with 'qwan config list'.",
            "Restore the default for the named key, then retry.",
            "For unknown themes, choose one of the listed built-in themes.",
        ),
        topics=("config", "errors"),
        cli_hint="qwan config list",
        docs=(
            DocsLink("Configuration guide", "docs/guides/config.md", commands=("qwan config",)),
            DocsLink("Settings spec", "docs/spec/settings.md"),
        ),
    ),
    _error(
        "E_PERMISSION",
        "Permission denied",
        "Studio could not read or write a required local path; partial writes were prevented.",
        (
            "The project, config, state, or index path is not writable by this user.",
            "A parent directory is missing or has restrictive permissions.",
        ),
        (
            "Check the path and ownership shown in the panel; atomic writes prevented partial files.",
            "Choose another project or state location with write permission.",
            "Run 'qwan doctor' to verify local path permissions.",
        ),
        topics=("local_privacy", "config"),
        cli_hint="qwan doctor",
    ),
    _error(
        "E_OFFLINE",
        "Operation requires a local dependency that is not running",
        "Studio stays offline and never falls back to a hosted service.",
        (
            "An optional local service or tool is not running or not installed.",
            "A command requested a capability marked offline-unavailable.",
        ),
        (
            "Start the local dependency or install the required local tool, then retry.",
            "Run 'qwan doctor' to see which local capabilities are available.",
            "No network fallback is attempted automatically.",
        ),
        topics=("local_privacy", "station_index", "adapter"),
        cli_hint="qwan doctor",
    ),
    _error(
        "E_CANCELLED",
        "Operation cancelled",
        "The operation was cancelled by the user or a signal; this is a state, not a failure.",
        (
            "The user pressed Ctrl-C or chose Cancel.",
            "A running job was interrupted.",
        ),
        (
            "Partial results are clearly labelled; retry when ready.",
            "No error panel is shown for cancellation; the pane returns to its prior content.",
        ),
        topics=("errors", "rebuild"),
        cli_hint="qwan studio",
    ),
    _error(
        "E_IO",
        "Local input/output failed",
        "A local read or write failed while accessing project files or caches.",
        (
            "The disk is full or the filesystem returned an I/O error.",
            "A file was removed or changed while being read.",
            "A path is on a disconnected local mount.",
        ),
        (
            "Check free space and path accessibility, then retry.",
            "Partial writes are prevented by atomic replace; no half-written state is kept.",
            "Copy details (redacted) for diagnostics if the failure repeats.",
        ),
        topics=("errors", "local_privacy"),
        cli_hint="qwan doctor",
    ),
)

_BY_CODE = {item.code: item for item in ERROR_HELP}
_CODE_ALIASES = {
    "E_USAGE": "E_CONFIG_INVALID",
    "E_NOT_FOUND": "E_IO",
    "E_DISK": "E_IO",
    "E_BACKEND": "E_BACKEND_RUNTIME",
}


def error_codes() -> tuple[str, ...]:
    return tuple(item.code for item in ERROR_HELP)


def error_help(code: str) -> Optional[ErrorHelp]:
    key = str(code or "").strip().upper()
    if not key:
        return None
    if key in _BY_CODE:
        return _BY_CODE[key]
    if key in _CODE_ALIASES:
        return _BY_CODE.get(_CODE_ALIASES[key])
    if key.startswith("E_BACKEND_"):
        # Unknown backend subtype still maps to a stable help entry.
        base = _BY_CODE.get("E_BACKEND_RUNTIME")
        if base is None:
            return None
        return ErrorHelp(
            code=key,
            title=f"Backend error ({key})",
            summary="A local backend reported a failure with a stable code.",
            causes=base.causes,
            fixes=base.fixes,
            docs=base.docs,
            topics=base.topics,
            cli_hint=base.cli_hint,
        )
    return None


def error_topic(code: str) -> Optional[str]:
    """Return the primary help topic id for an error code."""

    item = error_help(code)
    if item is None:
        return None
    if item.topics:
        return item.topics[0]
    return "errors"


def render_error_help(error: ErrorHelp, *, width: int = 72) -> list[str]:
    w = max(24, int(width))
    lines = [f"{error.code}: {error.title}", ""]
    lines.extend(wrap(error.summary, w))
    if error.causes:
        lines.append("")
        lines.append("Causes")
        for cause in error.causes:
            wrapped = wrap(cause, max(10, w - 2))
            if wrapped:
                lines.append(f"- {wrapped[0]}")
                for extra in wrapped[1:]:
                    lines.append(f"  {extra}")
    if error.fixes:
        lines.append("")
        lines.append("Safe fixes")
        for fix in error.fixes:
            wrapped = wrap(fix, max(10, w - 2))
            if wrapped:
                lines.append(f"- {wrapped[0]}")
                for extra in wrapped[1:]:
                    lines.append(f"  {extra}")
    if error.cli_hint:
        lines.append("")
        lines.append(f"CLI: {error.cli_hint}")
    if error.topics:
        lines.append("Topics: " + ", ".join(error.topics))
    if error.docs:
        lines.append("Local docs:")
        for link in error.docs:
            lines.append(f"  - {link.label}: {link.target}")
    return lines


def error_as_sections(code: str) -> tuple[ErrorHelp, tuple[TopicSection, ...]] | None:
    """Adapt an error help entry into topic sections for detail views."""

    item = error_help(code)
    if item is None:
        return None
    sections: list[TopicSection] = [TopicSection(heading="Cause", paragraphs=(item.summary,))]
    if item.causes:
        sections.append(TopicSection(heading="What happened", bullets=item.causes))
    if item.fixes:
        sections.append(TopicSection(heading="Safe fixes", bullets=item.fixes))
    if item.cli_hint:
        sections.append(TopicSection(heading="CLI equivalent", code=(item.cli_hint,)))
    return item, tuple(sections)


def topic_for_error(code: str) -> Optional[str]:
    return error_topic(code)


def validate_error_links() -> list[str]:
    """Return topic ids referenced by errors that are missing from topics."""

    missing: list[str] = []
    for item in ERROR_HELP:
        for topic_id in item.topics:
            if find_topic(topic_id) is None and topic_id not in missing:
                missing.append(topic_id)
    return missing


__all__ = [
    "ERROR_HELP",
    "error_as_sections",
    "error_codes",
    "error_help",
    "error_topic",
    "render_error_help",
    "topic_for_error",
    "validate_error_links",
]
