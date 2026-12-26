"""Standalone CLI for ``python -m studio.shell``.

Default behaviour prefers the Textual app on an interactive TTY, falls back to
a Rich-rendered frame when Textual is unavailable, and finally to plain text.
``--plain``, ``--rich``, ``--screen``, and non-TTY output always render a
single frame, which makes the shell scriptable and testable.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

from .models import ScreenKind, SessionState
from .screens import ShellEngine
from .state import StateStore
from .theme import THEMES, list_themes


class _MemoryStateStore(StateStore):
    """State store that never touches disk (``--no-state``)."""

    def load(self) -> SessionState:
        self.state = SessionState()
        return self.state

    def save(self, state: Optional[SessionState] = None) -> bool:
        if state is not None:
            self.state = state
        return False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m studio.shell",
        description="QWAN Studio terminal shell",
    )
    parser.add_argument("--version", action="store_true", help="print shell version and exit")
    parser.add_argument("--theme", metavar="NAME", help="theme name (qwan-dark, qwan-light, qwan-high-contrast, qwan-mono)")
    parser.add_argument("--list-themes", action="store_true", help="list built-in themes and exit")
    parser.add_argument("--plain", action="store_true", help="render a single plain-text frame (no ANSI, no Textual)")
    parser.add_argument("--rich", action="store_true", help="render a single Rich frame")
    parser.add_argument("--no-color", action="store_true", help="disable colour (implies monochrome tier)")
    parser.add_argument(
        "--color",
        choices=("auto", "truecolor", "256", "16", "none"),
        default="auto",
        help="override terminal colour tier",
    )
    parser.add_argument("--ascii", action="store_true", help="force ASCII glyphs")
    parser.add_argument("--no-motion", action="store_true", help="disable non-essential animation")
    parser.add_argument("--width", type=int, default=0, help="override frame width in cells")
    parser.add_argument("--height", type=int, default=0, help="override frame height in rows")
    parser.add_argument("--project", metavar="PATH", default="", help="open a project folder in this session")
    parser.add_argument("--model", metavar="SPEC", default="", help="model spec / target label")
    parser.add_argument("--profile", metavar="NAME", default="dev", help="active profile chip")
    parser.add_argument("--state-path", metavar="PATH", help="override the shell state JSON path")
    parser.add_argument("--no-state", action="store_true", help="do not read or write persistent state")
    parser.add_argument("--reset-state", action="store_true", help="reset persisted layout/recents before rendering")
    parser.add_argument("--reset-onboarding", action="store_true", help="replay onboarding on next start")
    parser.add_argument("--no-onboarding", action="store_true", help="do not show onboarding automatically")
    parser.add_argument(
        "--screen",
        choices=(
            "workspace",
            "home",
            "recent",
            "help",
            "palette",
            "notifications",
            "onboarding",
            "compiler",
            "train",
            "inspect",
            "run",
            "chat",
            "plugins",
            "doctor",
        ),
        help="open a specific screen or overlay for a single frame",
    )
    parser.add_argument(
        "--keys",
        default="",
        help="comma-separated key names to apply before rendering (headless scripting)",
    )
    return parser


def _terminal_size(width: int, height: int) -> tuple[int, int]:
    fallback = shutil.get_terminal_size((100, 30))
    cols = int(width) if width > 0 else int(fallback.columns)
    rows = int(height) if height > 0 else int(fallback.lines)
    return max(1, cols), max(1, rows)


def _make_store(args: argparse.Namespace) -> StateStore:
    if args.no_state:
        store: StateStore = _MemoryStateStore()
    else:
        path = Path(args.state_path).expanduser() if args.state_path else None
        store = StateStore(path)
    store.load()
    if args.reset_state:
        store.reset(persist=not args.no_state)
    if args.reset_onboarding:
        store.reset_onboarding()
    return store


def _project_from_path(path: str) -> tuple[str, str, str]:
    if not path:
        return "", "", ""
    resolved = Path(path).expanduser()
    name = resolved.name or str(resolved)
    model = ""
    for candidate in ("model.qms", "model.qbin"):
        if (resolved / candidate).exists():
            model = candidate
            break
    return name, str(resolved), model


def _apply_screen(engine: ShellEngine, screen: Optional[str]) -> None:
    if not screen or screen == "workspace":
        return
    if screen == "home":
        engine.palette.context.navigate("home")
        return
    if screen == "recent":
        engine.show_recent()
        return
    if screen == "help":
        engine.open_help()
        return
    if screen == "palette":
        engine.open_palette()
        return
    if screen == "notifications":
        engine.toggle_notifications()
        return
    if screen == "onboarding":
        if engine.modals.active is None or engine.modals.kind != "onboarding":
            engine.store.reset_onboarding()
            engine.open_modal("onboarding")
        return
    if engine.views.resolve(screen) is not None:
        engine.palette.context.navigate(screen)
        engine._update_status_context()
        return
    engine.set_status(transient=f"Unknown screen: {screen}", tone=None)


def _apply_keys(engine: ShellEngine, keys: str) -> None:
    if not keys:
        return
    for token in keys.split(","):
        key = token.strip()
        if not key:
            continue
        if len(key) > 1 and key[0] == "\\":
            key = key[1:]
        engine.handle_key(key)


def _print_rich(engine: ShellEngine, width: int, height: int, no_color: bool) -> bool:
    try:
        from rich.console import Console  # lazy import
    except Exception:
        return False
    console = Console(
        highlight=False,
        color_system=None if no_color else "auto",
        force_terminal=not no_color,
    )
    console.print(engine.render_rich(width, height))
    return True


def _print_plain(engine: ShellEngine, width: int, height: int) -> None:
    text = engine.render_plain(width, height)
    sys.stdout.write(text)
    if not text.endswith("\n"):
        sys.stdout.write("\n")
    sys.stdout.flush()


def _launch_textual(engine: ShellEngine) -> bool:
    try:
        from .app import run_textual
    except Exception:
        return False
    try:
        return bool(run_textual(engine))
    except Exception as exc:
        if os.environ.get("QWAN_DEBUG"):
            raise
        engine.toasts.error("Textual unavailable", str(exc))
        return False


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.version:
        from . import __version__

        print(f"qwan-studio-shell {__version__}")
        return 0
    if args.list_themes:
        for name in list_themes():
            theme = THEMES[name]
            print(f"{name:20} {theme.label} — {theme.description}")
        return 0
    if args.plain and args.rich:
        parser.error("--plain and --rich are mutually exclusive")

    width, height = _terminal_size(args.width, args.height)
    store = _make_store(args)
    project_name, project_path, model_from_path = _project_from_path(args.project)
    model_target = args.model or model_from_path
    if args.project and not model_target:
        model_target = "model.qms"

    force_color: Optional[str] = None
    if args.color != "auto":
        force_color = args.color
    elif args.no_color:
        force_color = "none"

    one_shot = bool(
        args.plain
        or args.rich
        or args.screen
        or args.keys
        or not sys.stdout.isatty()
        or not sys.stdin.isatty()
    )
    auto_onboarding = (
        not args.no_onboarding
        and args.screen == "onboarding"
    )
    if args.screen is None and not one_shot:
        auto_onboarding = not args.no_onboarding

    engine = ShellEngine(
        theme_name=args.theme,
        ascii_mode=args.ascii,
        no_color=args.no_color or args.color == "none",
        force_color=force_color,
        no_motion=args.no_motion,
        store=store,
        width=width,
        height=height,
        project_name=project_name,
        project_path=project_path,
        model_target=model_target,
        profile=args.profile,
        auto_onboarding=auto_onboarding,
    )

    if one_shot:
        _apply_screen(engine, args.screen)
        _apply_keys(engine, args.keys)
        if args.screen is None and not args.keys:
            engine._update_status_context()
        if args.rich or (not args.plain and not args.no_color and _rich_is_available()):
            if _print_rich(engine, width, height, args.no_color):
                return 0
        _print_plain(engine, width, height)
        return 0

    # Interactive TTY: prefer Textual.
    if not args.plain and _launch_textual(engine):
        return 0
    if not args.no_color and _rich_is_available() and _print_rich(engine, width, height, args.no_color):
        return 0
    _print_plain(engine, width, height)
    return 0


def _rich_is_available() -> bool:
    try:
        import rich  # noqa: F401

        return True
    except Exception:
        return False


__all__ = ["build_parser", "main"]
