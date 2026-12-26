"""Command-line entry point for ``qwan studio``."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Sequence

from .constants import APP_NAME, FALLBACK_VERSION, TABS
from .fallback import build_overview, print_overview
from .state import StudioStateStore


def _version() -> str:
    try:
        candidate = Path(__file__).resolve().parents[4] / "VERSION"
        if candidate.is_file():
            text = candidate.read_text(encoding="utf-8").strip()
            if text:
                return text
    except OSError:
        pass
    return FALLBACK_VERSION


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qwan studio",
        description=(
            f"{APP_NAME} - full-screen Textual launcher for the QWAN local model workbench. "
            "Falls back to a plain overview when no interactive terminal is available."
        ),
    )
    parser.add_argument(
        "-w",
        "--workspace",
        metavar="PATH",
        default=None,
        help="workspace directory to open (defaults to the restored workspace or current directory)",
    )
    parser.add_argument(
        "-m",
        "--model",
        metavar="PATH",
        default=None,
        help="model artifact (.qbin/.qms/...) to select on launch",
    )
    parser.add_argument(
        "-t",
        "--tab",
        choices=TABS,
        default=None,
        help="tab to open on launch (defaults to restored tab)",
    )
    parser.add_argument(
        "--theme",
        choices=("dark", "light"),
        default=None,
        help="theme to use on launch (defaults to restored theme)",
    )
    parser.add_argument(
        "--no-splash",
        action="store_true",
        help="skip the boot splash screen",
    )
    parser.add_argument(
        "--tui",
        action="store_true",
        help="force the interactive Textual UI (fails over to overview if unavailable)",
    )
    parser.add_argument(
        "--no-tui",
        "--overview",
        dest="no_tui",
        action="store_true",
        help="print the session overview without launching the TUI",
    )
    parser.add_argument(
        "--plain",
        action="store_true",
        help="with the overview, force plain text output even on a TTY",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print the session overview as JSON (implies --no-tui)",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"{APP_NAME} {_version()}",
    )
    return parser


def run_studio(
    argv: Sequence[str] | None = None,
    *,
    stream=None,
) -> int:
    """Run the studio command. Returns a process exit code."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    out = stream or sys.stdout

    workspace_override: Path | None = None
    if args.workspace:
        workspace_override = Path(args.workspace).expanduser()
        if not workspace_override.is_dir():
            sys.stderr.write(f"qwan studio: workspace directory not found: {args.workspace}\n")
            return 2

    store = StudioStateStore(fallback_workspace=Path.cwd())

    interactive = bool(
        not args.json
        and not args.no_tui
        and (
            args.tui
            or (sys.stdin.isatty() and sys.stdout.isatty())
        )
    )

    def _is_tty(handle) -> bool:
        isatty = getattr(handle, "isatty", None)
        if not callable(isatty):
            return False
        try:
            return bool(isatty())
        except Exception:
            return False

    if interactive:
        if workspace_override is not None:
            store.state.workspace = str(workspace_override.resolve())
        try:
            from .tui import StudioApp
        except Exception as exc:  # ImportError or textual initialization failure
            reason = f"Textual is unavailable ({type(exc).__name__}: {exc})"
            overview = build_overview(
                store,
                active_tab=args.tab,
                model=args.model,
                theme=args.theme,
                workspace=workspace_override,
                reason=reason,
            )
            use_rich = _is_tty(out) and not args.plain and not args.json
            return print_overview(overview, plain=args.plain, as_json=args.json, use_rich=use_rich, stream=out)
        splash = not args.no_splash and not (
            os.environ.get("QWAN_STUDIO_NO_SPLASH") or os.environ.get("QWAN_NO_SPLASH")
        )
        app = StudioApp(
            store=store,
            active_tab=args.tab,
            model=args.model,
            theme=args.theme,
            splash=splash,
            boot_seconds=0.9,
        )
        app.run()
        store.save()
        return 0

    reason = ""
    if not args.no_tui and not args.json:
        reason = "no interactive terminal (stdin/stdout is not a TTY); showing the overview"
    overview = build_overview(
        store,
        active_tab=args.tab,
        model=args.model,
        theme=args.theme,
        workspace=workspace_override,
        reason=reason,
    )
    use_rich = _is_tty(out) and not args.plain and not args.json
    return print_overview(
        overview,
        plain=args.plain,
        as_json=args.json,
        use_rich=use_rich,
        stream=out,
    )


def main(argv: Sequence[str] | None = None) -> int:
    return run_studio(argv)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
