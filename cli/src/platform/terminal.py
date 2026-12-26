"""Terminal capability detection for the QWAN CLI.

The detector is deliberately free of third-party dependencies and of the
standard library ``platform`` module (which this package shadows when
``cli/src`` precedes the stdlib on ``sys.path``).  Every input can be injected
so capability decisions are deterministic and testable:

* TTY status is queried from the supplied streams (defaulting to ``sys.*``).
* ``TERM``, ``COLORTERM``, ``NO_COLOR``, ``FORCE_COLOR``, CI and multiplexer
  variables are read from the supplied environment mapping.
* Dimensions come from ``COLUMNS``/``LINES``, then ``os.get_terminal_size``,
  then the fallback.

Colour policy (documented in ``color_depth``):

1. ``FORCE_COLOR`` with a truthy value forces colour on, overriding
   ``NO_COLOR``, CI, non-TTY streams and ``TERM=dumb``.  ``2`` forces at least
   256 colours and ``3`` forces truecolor.
2. ``FORCE_COLOR=0/false/no/off``, non-empty ``NO_COLOR`` and ``CLICOLOR=0``
   disable colour.
3. Otherwise colour is enabled only for a TTY stdout that is not ``dumb`` and
   not a CI environment.
4. Depth starts from ``COLORTERM``/``TERM``/``TERM_PROGRAM`` heuristics and
   falls back to 16-colour ANSI on an otherwise unknown capable terminal.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from enum import IntEnum
from typing import Any, Mapping, Optional, TextIO, Tuple


class ColorDepth(IntEnum):
    """Effective colour capability of the terminal."""

    NONE = 0
    ANSI16 = 1
    ANSI256 = 2
    TRUECOLOR = 3

    @property
    def color_count(self) -> int:
        """Approximate number of representable colours."""

        return {
            ColorDepth.NONE: 0,
            ColorDepth.ANSI16: 16,
            ColorDepth.ANSI256: 256,
            ColorDepth.TRUECOLOR: 16_777_216,
        }[self]

    @property
    def label(self) -> str:
        return {
            ColorDepth.NONE: "none",
            ColorDepth.ANSI16: "ansi16",
            ColorDepth.ANSI256: "ansi256",
            ColorDepth.TRUECOLOR: "truecolor",
        }[self]


_CI_PROVIDERS: tuple[tuple[str, str], ...] = (
    ("GITHUB_ACTIONS", "GitHub Actions"),
    ("GITLAB_CI", "GitLab CI"),
    ("CIRCLECI", "CircleCI"),
    ("TRAVIS", "Travis CI"),
    ("BUILDKITE", "Buildkite"),
    ("TF_BUILD", "Azure Pipelines"),
    ("AZURE_PIPELINES", "Azure Pipelines"),
    ("APPVEYOR", "AppVeyor"),
    ("TEAMCITY_VERSION", "TeamCity"),
    ("BITBUCKET_BUILD_NUMBER", "Bitbucket Pipelines"),
    ("DRONE", "Drone"),
    ("CODEBUILD_BUILD_ID", "AWS CodeBuild"),
    ("WOODPECKER", "Woodpecker"),
    ("JENKINS_URL", "Jenkins"),
    ("JENKINS_HOME", "Jenkins"),
    ("BUILD_NUMBER", "CI"),
    ("CI", "CI"),
)

_FALSE_VALUES = frozenset({"", "0", "false", "no", "off"})

_ANSI_RE = re.compile(
    r"""
    \x1b
    (?:
        \[ [0-?]* [ -/]* [@-~]      # CSI sequences
      | \] [^\x07\x1b]* (?:\x07|\x1b\\)  # OSC sequences (titles, hyperlinks)
      | [PX^_] [^\x1b]* \x1b\\      # DCS/SOS/PM/APC strings
      | [@-Z\\-_]                    # two-character escapes
    )
    """,
    re.VERBOSE,
)


def _truthy(value: Optional[str]) -> bool:
    return value is not None and value.strip().lower() not in _FALSE_VALUES


def _isatty(stream: Optional[TextIO]) -> bool:
    if stream is None:
        return False
    try:
        return bool(stream.isatty())
    except (AttributeError, OSError, ValueError):
        return False


def _stream_encoding(stream: Optional[TextIO]) -> str:
    encoding = getattr(stream, "encoding", None)
    if isinstance(encoding, str) and encoding:
        return encoding
    return ""


def detect_ci(env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """Return the CI provider name when ``env`` looks like a CI runner.

    Known providers are checked before the generic ``CI`` variable.  A
    variable explicitly set to ``0``/``false``/``no``/``off`` is ignored.
    """

    if env is None:
        env = os.environ
    for variable, provider in _CI_PROVIDERS:
        if variable in env and _truthy(env.get(variable)):
            return provider
    return None


def is_ssh_session(env: Optional[Mapping[str, str]] = None) -> bool:
    """True when the process appears to run over an SSH session."""

    if env is None:
        env = os.environ
    return any(env.get(name) for name in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"))


def detect_multiplexer(
    env: Optional[Mapping[str, str]] = None,
    term: Optional[str] = None,
) -> Tuple[bool, bool]:
    """Return ``(is_tmux, is_screen)`` for the current terminal."""

    if env is None:
        env = os.environ
    if term is None:
        term = env.get("TERM", "")
    lowered = term.lower()
    if env.get("TMUX") or env.get("TMUX_PANE") or lowered.startswith("tmux"):
        return True, False
    if env.get("STY") or lowered.startswith("screen"):
        return False, True
    return False, False


def _parse_force_color(
    env: Mapping[str, str],
) -> Tuple[Optional[bool], Optional[ColorDepth]]:
    """Parse ``FORCE_COLOR``/``CLICOLOR_FORCE``.

    Returns ``(state, minimum_depth)`` where ``state`` is ``True`` (force on),
    ``False`` (force off) or ``None`` (no explicit force).
    """

    if "FORCE_COLOR" in env:
        raw = (env.get("FORCE_COLOR") or "").strip().lower()
        if raw in ("0", "false", "no", "off"):
            return False, None
        if raw == "2":
            return True, ColorDepth.ANSI256
        if raw == "3":
            return True, ColorDepth.TRUECOLOR
        return True, None

    if "CLICOLOR_FORCE" in env:
        raw = (env.get("CLICOLOR_FORCE") or "").strip().lower()
        if raw not in _FALSE_VALUES:
            return True, None

    return None, None


def _base_color_depth(
    env: Mapping[str, str],
    term: str,
    is_windows: bool,
) -> ColorDepth:
    """Infer the terminal's colour depth ignoring disable/force overrides."""

    term_lower = term.strip().lower()
    term_program = env.get("TERM_PROGRAM", "").strip().lower()
    colorterm = env.get("COLORTERM", "").strip().lower()

    if colorterm:
        if "truecolor" in colorterm or "24bit" in colorterm or "24-bit" in colorterm:
            return ColorDepth.TRUECOLOR
        if "256" in colorterm:
            return ColorDepth.ANSI256
        if colorterm in ("yes", "on", "1", "true"):
            return ColorDepth.ANSI256
        if colorterm in ("0", "no", "off", "false"):
            # Explicitly monochrome COLORTERM; fall through to TERM.
            pass

    if env.get("WT_SESSION") or env.get("WT_PROFILE_ID"):
        return ColorDepth.TRUECOLOR
    if env.get("ConEmuANSI", "").strip().upper() == "ON":
        return ColorDepth.TRUECOLOR
    if env.get("ANSICON"):
        return ColorDepth.ANSI16

    if term_program in {
        "iterm.app",
        "vscode",
        "wezterm",
        "ghostty",
        "hyper",
        "kitty",
        "rio",
        "tabby",
        "warpterminal",
    }:
        return ColorDepth.TRUECOLOR
    if term_program == "apple_terminal":
        return ColorDepth.ANSI256

    if term_lower:
        if any(token in term_lower for token in ("truecolor", "24bit", "24-bit", "direct")):
            return ColorDepth.TRUECOLOR
        if "256color" in term_lower or "256-colour" in term_lower or "256-color" in term_lower:
            return ColorDepth.ANSI256
        if term_lower in ("dumb", "unknown", "cons25", "emacs"):
            return ColorDepth.NONE
        if term_lower.startswith(("xterm-kitty", "wezterm", "alacritty", "foot", "ghostty")):
            return ColorDepth.TRUECOLOR
        if term_lower.startswith(("xterm", "screen", "tmux", "rxvt", "vt", "ansi", "linux", "cygwin", "st", "putty", "konsole", "gnome", "eterm")):
            return ColorDepth.ANSI16
        if "color" in term_lower or "colour" in term_lower:
            return ColorDepth.ANSI256
        return ColorDepth.ANSI16

    if env.get("VTE_VERSION"):
        try:
            if int(env.get("VTE_VERSION", "0")) >= 3600:
                return ColorDepth.ANSI256
        except ValueError:
            pass
        return ColorDepth.ANSI16

    if is_windows:
        # Modern Windows consoles (Windows 10+) enable VT sequences by default.
        return ColorDepth.ANSI16

    return ColorDepth.ANSI16


def _detect_unicode(encoding: str, env: Mapping[str, str], is_windows: bool) -> bool:
    normalized = encoding.strip().lower().replace("-", "").replace("_", "")
    if normalized.startswith(("utf8", "utf16", "utf32", "utf7")):
        return True
    if normalized in ("cp65001",):
        return True
    if normalized in ("ascii", "usascii", "ansix341968", "latin1", "iso88591", "cp1252", "cp437", "cp850"):
        # A legacy codepage can only render Unicode if the locale was upgraded
        # or Python was put into UTF-8 mode; check those hints below.
        pass

    for name in ("LC_ALL", "LC_CTYPE", "LANG"):
        locale_value = env.get(name, "")
        if locale_value:
            lowered = locale_value.strip().lower()
            if "utf-8" in lowered or "utf8" in lowered:
                return True
            if lowered not in ("c", "posix"):
                # The first non-empty locale setting wins.
                break

    if env.get("PYTHONUTF8") in ("1", "true", "yes", "on"):
        return True
    python_io = env.get("PYTHONIOENCODING", "").strip().lower().replace("-", "").replace("_", "")
    if python_io.startswith("utf8"):
        return True

    if is_windows and (env.get("WT_SESSION") or env.get("WT_PROFILE_ID") or env.get("TERM_PROGRAM") == "vscode"):
        return True

    return False


def terminal_size(
    stdout: Optional[TextIO] = None,
    env: Optional[Mapping[str, str]] = None,
    fallback: Tuple[int, int] = (80, 24),
) -> Tuple[int, int]:
    """Return ``(columns, rows)`` for the terminal.

    ``COLUMNS``/``LINES`` from ``env`` (default ``os.environ``) take priority
    when they are positive integers; otherwise ``os.get_terminal_size`` is
    consulted on ``stdout`` (default ``sys.stdout``), then ``fallback``.
    """

    if env is None:
        env = os.environ
    if stdout is None:
        stdout = sys.stdout

    columns = 0
    lines = 0

    raw_columns = env.get("COLUMNS")
    if raw_columns:
        try:
            parsed = int(raw_columns)
            if parsed > 0:
                columns = parsed
        except (TypeError, ValueError):
            pass
    raw_lines = env.get("LINES")
    if raw_lines:
        try:
            parsed = int(raw_lines)
            if parsed > 0:
                lines = parsed
        except (TypeError, ValueError):
            pass

    if columns <= 0 or lines <= 0:
        try:
            fileno = stdout.fileno() if stdout is not None else None
        except (AttributeError, OSError, ValueError):
            fileno = None
        if fileno is not None:
            try:
                size = os.get_terminal_size(fileno)
            except (OSError, ValueError):
                size = None
            if size is not None:
                if columns <= 0 and size.columns > 0:
                    columns = size.columns
                if lines <= 0 and size.lines > 0:
                    lines = size.lines

    fallback_columns = max(1, int(fallback[0]))
    fallback_lines = max(1, int(fallback[1]))
    return (columns if columns > 0 else fallback_columns, lines if lines > 0 else fallback_lines)


def _supports_hyperlinks(
    env: Mapping[str, str],
    term: str,
    color_depth: ColorDepth,
) -> bool:
    if color_depth < ColorDepth.ANSI256:
        return False
    term_lower = term.strip().lower()
    program = env.get("TERM_PROGRAM", "").strip().lower()
    if program in {
        "iterm.app",
        "wezterm",
        "vscode",
        "ghostty",
        "hyper",
        "kitty",
        "rio",
        "tabby",
        "warpterminal",
        "apple_terminal",
    }:
        return True
    if any(token in term_lower for token in ("kitty", "wezterm", "alacritty", "foot", "ghostty", "contour")):
        return True
    if env.get("WT_SESSION") or env.get("WT_PROFILE_ID"):
        return True
    vte = env.get("VTE_VERSION")
    if vte:
        try:
            if int(vte) >= 5000:
                return True
        except ValueError:
            pass
    return False


@dataclass(frozen=True)
class TerminalCapabilities:
    """Snapshot of terminal capabilities for the current process."""

    stdin_is_tty: bool
    stdout_is_tty: bool
    stderr_is_tty: bool
    is_tty: bool
    is_interactive: bool
    is_dumb: bool
    term: str
    colorterm: str
    term_program: str
    encoding: str
    color_depth: ColorDepth
    supports_color: bool
    supports_ansi: bool
    supports_256_colors: bool
    supports_truecolor: bool
    supports_unicode: bool
    supports_emoji: bool
    supports_hyperlinks: bool
    width: int
    height: int
    is_ci: bool
    ci_name: Optional[str]
    is_ssh: bool
    is_tmux: bool
    is_screen: bool
    is_multiplexer: bool
    is_windows_terminal: bool
    is_vscode: bool
    no_color: bool
    force_color: Optional[bool]

    @property
    def has_color(self) -> bool:
        """Alias for :attr:`supports_color`."""

        return self.supports_color

    @property
    def has_256_colors(self) -> bool:
        """Alias for :attr:`supports_256_colors`."""

        return self.supports_256_colors

    @property
    def has_truecolor(self) -> bool:
        """Alias for :attr:`supports_truecolor`."""

        return self.supports_truecolor

    @property
    def colors(self) -> int:
        """Number of colours implied by :attr:`color_depth`."""

        return self.color_depth.color_count

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation."""

        return {
            "stdin_is_tty": self.stdin_is_tty,
            "stdout_is_tty": self.stdout_is_tty,
            "stderr_is_tty": self.stderr_is_tty,
            "is_tty": self.is_tty,
            "is_interactive": self.is_interactive,
            "is_dumb": self.is_dumb,
            "term": self.term,
            "colorterm": self.colorterm,
            "term_program": self.term_program,
            "encoding": self.encoding,
            "color_depth": self.color_depth.label,
            "colors": self.colors,
            "supports_color": self.supports_color,
            "supports_ansi": self.supports_ansi,
            "supports_256_colors": self.supports_256_colors,
            "supports_truecolor": self.supports_truecolor,
            "supports_unicode": self.supports_unicode,
            "supports_emoji": self.supports_emoji,
            "supports_hyperlinks": self.supports_hyperlinks,
            "width": self.width,
            "height": self.height,
            "is_ci": self.is_ci,
            "ci_name": self.ci_name,
            "is_ssh": self.is_ssh,
            "is_tmux": self.is_tmux,
            "is_screen": self.is_screen,
            "is_multiplexer": self.is_multiplexer,
            "is_windows_terminal": self.is_windows_terminal,
            "is_vscode": self.is_vscode,
            "no_color": self.no_color,
            "force_color": self.force_color,
        }


def detect_terminal(
    env: Optional[Mapping[str, str]] = None,
    stdin: Optional[TextIO] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    size: Optional[Tuple[int, int]] = None,
    encoding: Optional[str] = None,
    is_ci: Optional[bool] = None,
    is_windows: Optional[bool] = None,
    fallback_size: Tuple[int, int] = (80, 24),
) -> TerminalCapabilities:
    """Detect terminal capabilities from streams and environment.

    ``stdin``/``stdout``/``stderr`` default to ``sys.*``.  ``size`` overrides
    terminal dimensions (useful for deterministic tests/rendering), and
    ``is_ci`` overrides CI detection when provided.
    """

    if env is None:
        env = os.environ
    if stdin is None:
        stdin = sys.stdin
    if stdout is None:
        stdout = sys.stdout
    if stderr is None:
        stderr = sys.stderr
    if is_windows is None:
        is_windows = sys.platform == "win32"

    stdin_is_tty = _isatty(stdin)
    stdout_is_tty = _isatty(stdout)
    stderr_is_tty = _isatty(stderr)

    term = env.get("TERM", "")
    colorterm = env.get("COLORTERM", "")
    term_program = env.get("TERM_PROGRAM", "")
    term_lower = term.strip().lower()
    is_dumb = term_lower in ("dumb", "unknown")

    ci_name = detect_ci(env)
    ci = ci_name is not None if is_ci is None else bool(is_ci)
    if is_ci is True and ci_name is None:
        ci_name = "CI"

    is_tmux, is_screen = detect_multiplexer(env, term)
    is_ssh = is_ssh_session(env)

    no_color = bool(env.get("NO_COLOR", ""))
    force_state, forced_min_depth = _parse_force_color(env)
    clicolor_off = env.get("CLICOLOR", "").strip() == "0"

    color_depth: ColorDepth
    if force_state is True:
        color_depth = _base_color_depth(env, term, is_windows)
        if color_depth is ColorDepth.NONE:
            color_depth = ColorDepth.ANSI16
        if forced_min_depth is not None and color_depth < forced_min_depth:
            color_depth = forced_min_depth
    elif force_state is False or no_color or clicolor_off:
        color_depth = ColorDepth.NONE
    elif not stdout_is_tty or is_dumb or ci:
        color_depth = ColorDepth.NONE
    else:
        color_depth = _base_color_depth(env, term, is_windows)

    if size is not None:
        width, height = int(size[0]), int(size[1])
    else:
        width, height = terminal_size(stdout, env, fallback_size)
    width = max(1, width)
    height = max(1, height)

    resolved_encoding = (
        encoding
        or _stream_encoding(stdout)
        or getattr(sys.stdout, "encoding", None)
        or (getattr(sys, "getfilesystemencoding", lambda: "")() or "")
    )
    supports_unicode = _detect_unicode(resolved_encoding, env, is_windows)

    supports_color = color_depth != ColorDepth.NONE
    supports_256 = color_depth >= ColorDepth.ANSI256
    supports_truecolor = color_depth >= ColorDepth.TRUECOLOR
    is_windows_terminal = bool(env.get("WT_SESSION") or env.get("WT_PROFILE_ID"))
    is_vscode = (
        term_program.strip().lower() == "vscode"
        or any(key.startswith("VSCODE_") for key in env)
    )
    supports_hyperlinks = _supports_hyperlinks(env, term, color_depth)
    supports_emoji = supports_unicode
    is_interactive = stdout_is_tty and not is_dumb and not ci

    return TerminalCapabilities(
        stdin_is_tty=stdin_is_tty,
        stdout_is_tty=stdout_is_tty,
        stderr_is_tty=stderr_is_tty,
        is_tty=stdout_is_tty,
        is_interactive=is_interactive,
        is_dumb=is_dumb,
        term=term,
        colorterm=colorterm,
        term_program=term_program,
        encoding=resolved_encoding,
        color_depth=color_depth,
        supports_color=supports_color,
        supports_ansi=supports_color,
        supports_256_colors=supports_256,
        supports_truecolor=supports_truecolor,
        supports_unicode=supports_unicode,
        supports_emoji=supports_emoji,
        supports_hyperlinks=supports_hyperlinks,
        width=width,
        height=height,
        is_ci=ci,
        ci_name=ci_name,
        is_ssh=is_ssh,
        is_tmux=is_tmux,
        is_screen=is_screen,
        is_multiplexer=is_tmux or is_screen,
        is_windows_terminal=is_windows_terminal,
        is_vscode=is_vscode,
        no_color=no_color,
        force_color=force_state,
    )


def color_enabled(
    stream: Optional[TextIO] = None,
    env: Optional[Mapping[str, str]] = None,
    **kwargs: Any,
) -> bool:
    """Convenience wrapper: whether colour should be emitted to ``stream``.

    Detects using ``env`` and treats ``stream`` as stdout unless ``stdout`` is
    passed explicitly in ``kwargs``.
    """

    if stream is not None and "stdout" not in kwargs:
        kwargs["stdout"] = stream
    return detect_terminal(env=env, **kwargs).supports_color


def strip_ansi(text: str) -> str:
    """Remove ANSI/VT escape sequences (CSI, OSC, DCS, two-byte escapes)."""

    if not text or "\x1b" not in text:
        return text
    return _ANSI_RE.sub("", text)
