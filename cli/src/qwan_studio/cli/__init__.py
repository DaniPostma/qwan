"""qwan-studio console script entry.

`qwan-studio` with no args launches the Textual TUI when stdout is a TTY, or
prints concise help otherwise. `qwan-studio studio [...]` (alias `menu`) launches
the TUI or renders plain text with ``--plain`` / ``--print``. Everything else
delegates to the Typer command surface in :mod:`qwan_studio.cli.main`.
"""

from __future__ import annotations

import os
import sys
from typing import Any

from .main import app as _typer_app
from .commands.meta_cmd import _BANNER as _CLI_BANNER

_CONCISE_HELP = _CLI_BANNER + """

Common commands:
  qwan-studio init mylab --sample     Create a workspace
  qwan-studio compile                 Compile the dataset into a bank
  qwan-studio ask "QUESTION"          Ask and get a certificate or abstention
  qwan-studio proof show last         Inspect the last proof
  qwan-studio proof verify CERT --independent
  qwan-studio studio                  Launch the TUI

Run `qwan-studio help --all` for every command,
`qwan-studio man --list` for manuals, or `qwan-studio man overview`.
"""


class _StubClient:
    """Minimal StudioClient stub so the TUI can launch offline (no daemon)."""

    on_event: Any = None

    async def connect(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def home(self):
        from qwan_studio.tui.viewmodels import HomeVM
        return HomeVM()

    async def settings(self):
        from qwan_studio.tui.viewmodels import SettingsVM
        return SettingsVM(categories=["Appearance", "Keybindings", "Workspace"],
                          settings=[])

    async def ask(self, *, question, **kwargs):
        from qwan_studio.tui.viewmodels import AnswerVM
        return AnswerVM(
            session_id="offline", query_id="offline", question=question,
            status="abstained", reason_code="offline",
            answer="No engine connected — this is an offline preview. "
                   "Run `qwan-studio ask` against a bank, or start the daemon, "
                   "to get a certified answer with proof.",
            energy_threshold=0.5, spectral_gap_threshold=0.25,
        )


def _run_tui(client, *, plain: bool = False, restore: bool = True,
             screen: str | None = "home") -> int:
    from qwan_studio.tui.app import QwanStudio
    # The studio has its own calm-dark/light themes; don't let a global
    # NO_COLOR from the surrounding shell flatten the whole interface to grey.
    os.environ.pop("NO_COLOR", None)
    app = QwanStudio(client, plain=plain, restore=restore, screen=screen)
    return app.run() or 0


def _plain_vm(screen: str):
    from qwan_studio.tui import viewmodels as vm
    if screen == "ask":
        return vm._certified_answer()
    if screen == "proof":
        return vm._certified_proof()
    if screen in ("diff", "proof-diff"):
        return vm.DiffVM(proof_a="prf_a", proof_b="prf_b")
    if screen == "bank":
        return vm.BankVM()
    if screen == "verify":
        return vm.VerifyVM()
    if screen == "preferences":
        return vm.SettingsVM()
    if screen == "home":
        return vm.HomeVM()
    return None


def _run_plain(args) -> int:
    from qwan_studio.tui.plain import render_plain
    screen = getattr(args, "screen", "home") or "home"
    if screen == "proof-diff":
        screen = "diff"
    if getattr(args, "open", None) and str(args.open).startswith("qwan://proof/"):
        screen = "proof"
    width = min(max(40, os.get_terminal_size().columns if sys.stdout.isatty() else 80), 100)
    print(render_plain(screen, _plain_vm(screen), width=width))
    return 0


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]

    # No args: TUI on a TTY, concise help when piped/non-TTY.
    if not argv:
        if sys.stdout.isatty() and sys.stdin.isatty():
            return _run_tui(_StubClient())
        sys.stdout.write(_CONCISE_HELP)
        return 0

    # Explicit `studio` (alias `menu`) subcommand.
    if argv[0] in ("studio", "menu"):
        import argparse
        parser = argparse.ArgumentParser(prog="qwan-studio studio",
                                         description="Launch the QWAN Studio TUI")
        parser.add_argument("--screen", default="home", help="initial screen id")
        parser.add_argument("--plain", action="store_true", help="plain-text render, no Textual")
        parser.add_argument("--print", action="store_true", help="alias for --plain")
        parser.add_argument("--no-restore", action="store_true", help="do not restore layout")
        parser.add_argument("--open", default=None, help="open qwan:// URL, e.g. qwan://proof/<id>")
        args = parser.parse_args(argv[1:])
        if args.plain or args.print:
            return _run_plain(args)
        if not (sys.stdout.isatty() and sys.stdin.isatty()):
            from ..api.base import ServiceError
            from .common import emit_error
            err = ServiceError("PROMPT_REQUIRED",
                               "studio requires a TTY (or pass --plain/--print)",
                               hint="run `qwan-studio studio --plain` for line-oriented output")
            emit_error(err)
            return 2
        return _run_tui(_StubClient(), plain=args.plain, restore=not args.no_restore,
                        screen=args.screen)

    # Everything else -> typer command surface (ask, proof, bank, compile, ...).
    try:
        return _typer_app(args=argv, standalone_mode=False) or 0
    except SystemExit as exc:
        return int(exc.code or 0)
    except Exception as exc:  # pragma: no cover - top-level safety
        from ..api.base import ServiceError
        from .common import emit_error, exit_code
        err = exc if isinstance(exc, ServiceError) else ServiceError("INTERNAL", str(exc))
        emit_error(err)
        return exit_code(err)


if __name__ == "__main__":
    sys.exit(main())
