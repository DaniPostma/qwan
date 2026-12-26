"""Standalone CLI entry point for the QWAN Studio project home view.

Run with ``python -m studio.views.project`` (with ``PYTHONPATH=cli/src``) or
embed :class:`ProjectHomeView` from ``qwan studio``.  Interactive TTY runs
launch Textual; ``--plain``, ``--json`` and non-TTY environments use the Rich
or deterministic plain renderers.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

from .models import ProjectSnapshot, ProjectStatus
from .render import (
    render_project_json,
    render_project_plain,
    render_project_rich,
)
from .state import ProjectViewModel

__version__ = "1.0.0"
PROG = "python -m studio.views.project"

EXIT_OK = 0
EXIT_ERROR = 3
EXIT_MISSING_ROOT = 4
EXIT_INTERRUPTED = 130


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description=(
            "QWAN Studio project home view: filetree, qwan.json summary, corpus, "
            "models/adapters/traces, indexes, jobs, activity and quick actions. "
            "Launches Textual on an interactive TTY, otherwise prints a Rich or "
            "plain summary."
        ),
    )
    parser.add_argument(
        "path",
        nargs="?",
        default=None,
        metavar="PATH",
        help="Project directory (overrides upward discovery and QWAN_PROJECT).",
    )
    parser.add_argument(
        "--project",
        dest="project",
        default=None,
        metavar="PATH",
        help="Explicit project root (same as positional PATH).",
    )
    parser.add_argument(
        "--plain",
        action="store_true",
        help="Do not launch the TUI; print the project overview and exit.",
    )
    parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Print the machine-readable project snapshot JSON and exit.",
    )
    parser.add_argument(
        "--width",
        type=int,
        default=120,
        help="Output width used by plain/Rich fallback renderers (default: 120).",
    )
    parser.add_argument(
        "--ascii",
        action="store_true",
        help="Use ASCII tree glyphs in fallback output.",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Disable Rich color output in fallback mode.",
    )
    parser.add_argument(
        "--no-watch",
        action="store_true",
        help="Disable the polling file watcher in the interactive view.",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=2.0,
        metavar="SECONDS",
        help="File watcher poll interval in seconds (default: 2.0).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"QWAN Studio project view {__version__}",
    )
    return parser


def _explicit_root(args: argparse.Namespace) -> Optional[str]:
    value = args.project or args.path
    return str(value) if value else None


def _validate_explicit_root(root: Optional[str]) -> Optional[str]:
    if not root:
        return None
    path = Path(root).expanduser()
    try:
        if not path.exists():
            return f"project root does not exist: {path}"
        if not path.is_dir():
            return f"project root is not a directory: {path}"
    except OSError as exc:
        return f"cannot access project root {path}: {exc}"
    return None


def _can_use_textual() -> bool:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    try:
        from . import view as view_module
    except Exception:
        return False
    return bool(getattr(view_module, "TEXTUAL_AVAILABLE", False))


def _print_output(
    snapshot: ProjectSnapshot,
    actions: Any,
    *,
    args: argparse.Namespace,
    activity: Optional[Sequence[Any]] = None,
) -> None:
    if args.as_json:
        try:
            sys.stdout.write(
                render_project_json(snapshot, actions, activity=activity) + "\n"
            )
        except BrokenPipeError:
            pass
        return
    use_rich = False
    if not args.no_color and not args.as_json and sys.stdout.isatty():
        try:
            import rich.console  # type: ignore  # noqa: F401
            import rich.panel  # type: ignore  # noqa: F401
            import rich.table  # type: ignore  # noqa: F401

            use_rich = True
        except Exception:
            use_rich = False
    if use_rich:
        try:
            from rich.console import Console  # type: ignore

            console = Console(no_color=args.no_color, width=max(40, args.width))
            console.print(
                render_project_rich(
                    snapshot,
                    actions,
                    width=args.width,
                    ascii_only=args.ascii,
                    activity=activity,
                )
            )
            return
        except Exception:
            pass
    try:
        sys.stdout.write(
            render_project_plain(
                snapshot,
                actions,
                width=args.width,
                ascii_only=args.ascii,
                activity=activity,
            )
        )
    except BrokenPipeError:
        pass


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the standalone project view / fallback renderer."""

    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    explicit = _explicit_root(args)
    problem = _validate_explicit_root(explicit)
    if problem:
        if args.as_json:
            sys.stdout.write(
                json.dumps(
                    {
                        "schema": "qwan.studio.project-snapshot/1",
                        "status": ProjectStatus.MISSING.value,
                        "error": problem,
                        "root": explicit,
                    },
                    indent=2,
                    sort_keys=True,
                )
                + "\n"
            )
        print(f"error: {problem}", file=sys.stderr)
        return EXIT_MISSING_ROOT

    try:
        if explicit is not None:
            model = ProjectViewModel(
                explicit,
                auto_watch=False,
                poll_interval=args.poll_interval,
            )
        else:
            model = ProjectViewModel(
                None,
                auto_watch=False,
                poll_interval=args.poll_interval,
            )
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"error: could not scan project: {exc}", file=sys.stderr)
        return EXIT_ERROR

    snapshot = model.snapshot
    actions = model.actions

    if snapshot.status == ProjectStatus.MISSING.value and explicit is not None:
        problem = f"project root not found: {snapshot.root}"
        if args.as_json:
            sys.stdout.write(
                json.dumps(
                    {
                        "schema": "qwan.studio.project-snapshot/1",
                        "status": snapshot.status,
                        "error": problem,
                        "snapshot": snapshot.to_dict(),
                    },
                    indent=2,
                    sort_keys=True,
                    default=str,
                )
                + "\n"
            )
        print(f"error: {problem}", file=sys.stderr)
        return EXIT_MISSING_ROOT

    if not args.as_json and not args.plain and _can_use_textual():
        try:
            from . import view as view_module

            app = view_module.ProjectHomeApp(
                model=model,
                auto_watch=not args.no_watch,
                poll_interval=args.poll_interval,
            )
            app.run()
            return EXIT_OK
        except KeyboardInterrupt:
            return EXIT_INTERRUPTED
        except Exception as exc:  # noqa: BLE001 - degrade to fallback output
            print(
                f"warning: interactive project view failed "
                f"({type(exc).__name__}: {exc}); showing fallback output",
                file=sys.stderr,
            )

    _print_output(
        snapshot,
        actions,
        args=args,
        activity=model.recent_activity(),
    )
    if snapshot.status == ProjectStatus.ERROR.value:
        return EXIT_ERROR
    return EXIT_OK


__all__ = [
    "EXIT_ERROR",
    "EXIT_INTERRUPTED",
    "EXIT_MISSING_ROOT",
    "EXIT_OK",
    "PROG",
    "__version__",
    "build_parser",
    "main",
]


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
