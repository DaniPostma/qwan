"""Standalone CLI entry point for QWAN Studio onboarding.

Run with ``python -m studio.onboarding`` or wire :func:`main` into the
``qwan onboarding`` command dispatcher.

Interactive TTY runs launch the Textual onboarding app.  ``--plain``,
``--json``, non-TTY environments, and hosts without Textual fall back to the
plain/Rich renderers.  ``--yes`` drives the same :class:`OnboardingFlow`
headlessly from flags, so every path shares validation, persistence, and
``qwan.json`` writing.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from .catalog import (
    catalog_stats,
    docs_links,
    list_presets,
    preset_ids,
    qwan_json_example,
    retrieval_intro,
    why_1000_knobs,
)
from .models import (
    OnboardingValidationError,
    RETRIEVAL_MODES,
    TEMPLATE_IDS,
    TEMPLATE_INFO,
    normalize_retrieval_mode,
    normalize_template,
)
from .render import (
    RICH_AVAILABLE,
    print_screen,
    render_examples_plain,
    render_help_1000_plain,
    render_presets_plain,
    render_status_plain,
)
from .state import OnboardingPaths, OnboardingStore
from .workflow import OnboardingFlow

__version__ = "1.0.0"

PROG = "qwan onboarding"

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2
EXIT_CANCELLED = 130


def _template_arg(value: str) -> str:
    try:
        return normalize_template(value)
    except OnboardingValidationError as exc:
        raise argparse.ArgumentTypeError("; ".join(exc.errors)) from exc


def _retrieval_arg(value: str) -> str:
    try:
        return normalize_retrieval_mode(value)
    except OnboardingValidationError as exc:
        raise argparse.ArgumentTypeError("; ".join(exc.errors)) from exc


def _set_arg(value: str) -> tuple[str, str]:
    path, sep, raw = value.partition("=")
    path = path.strip()
    if not sep or not path:
        raise argparse.ArgumentTypeError(
            f"expected PATH=VALUE (got {value!r})"
        )
    return path, raw


def build_parser(prog: str = PROG) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        description=(
            "QWAN Studio first-run onboarding: splash, project setup, preset "
            "selection, qwan.json knob review, the RBNN neural retrieval network "
            "+ instant-train intro, and a ready screen with open-in-studio "
            "handoff. Launches the interactive Textual flow on a TTY, or prints "
            "a plain/Rich summary when non-interactive or --plain/--json is used."
        ),
        epilog=(
            "Examples:\n"
            "  qwan onboarding\n"
            "  qwan onboarding --plain --why-knobs\n"
            "  qwan onboarding --preset tiny-lab --set inference.decoding.temperature=0.5 --name my-model --yes\n"
            "  qwan onboarding --template rag --retrieval hybrid --instant-train --yes\n"
            "  qwan onboarding --template chat --retrieval off --skip-knobs --yes\n"
            "  qwan onboarding --status --json\n"
            "  qwan onboarding --skip\n"
            "  qwan onboarding --reset"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    project = parser.add_argument_group("project")
    project.add_argument(
        "--name",
        default=None,
        metavar="NAME",
        help="Project name (required for --yes unless a saved profile provides one).",
    )
    project.add_argument(
        "-d",
        "--dir",
        "--directory",
        dest="directory",
        default=None,
        metavar="PATH",
        help="Target directory (default: ./<name>).",
    )
    project.add_argument(
        "-t",
        "--template",
        type=_template_arg,
        default=None,
        metavar="{" + ",".join(TEMPLATE_IDS) + "}",
        help="Project wizard template: chat, rag, train, agent, or custom (legacy names are aliased).",
    )
    project.add_argument(
        "--model-name",
        default=None,
        metavar="IDENT",
        help=".qms model identifier (default: derived from the project name).",
    )
    project.add_argument(
        "--description",
        default=None,
        metavar="TEXT",
        help="Short project description.",
    )
    project.add_argument(
        "--dataset",
        default=None,
        metavar="REL_PATH",
        help="Relative dataset path hint (default: data/train.bin).",
    )
    project.add_argument(
        "--checkpoint",
        default=None,
        metavar="REL_PATH",
        help="Relative checkpoint path hint.",
    )
    train = project.add_mutually_exclusive_group()
    train.add_argument(
        "--train",
        dest="include_train",
        action="store_true",
        default=None,
        help="Include a train block for templates that support it.",
    )
    train.add_argument(
        "--no-train",
        dest="include_train",
        action="store_false",
        help="Omit the train block.",
    )
    git = project.add_mutually_exclusive_group()
    git.add_argument(
        "--git",
        dest="git",
        action="store_true",
        default=None,
        help="Initialize a git repository in the project.",
    )
    git.add_argument(
        "--no-git",
        dest="git",
        action="store_false",
        help="Do not initialize a git repository.",
    )
    project.add_argument(
        "--force",
        action="store_true",
        default=None,
        help="Overwrite generated files in a non-empty directory.",
    )
    project.add_argument(
        "--dry-run",
        action="store_true",
        default=None,
        help="Validate and show the plan without writing files or saving completion.",
    )

    choices = parser.add_argument_group("preset and knobs")
    choices.add_argument(
        "-p",
        "--preset",
        default=None,
        metavar="ID",
        help="Starting preset ID (see --list-presets).",
    )
    choices.add_argument(
        "--set",
        dest="knob_sets",
        action="append",
        type=_set_arg,
        default=[],
        metavar="PATH=VALUE",
        help="Override one reviewed knob (repeatable), e.g. --set inference.decoding.temperature=0.5.",
    )
    choices.add_argument(
        "--skip-knobs",
        action="store_true",
        help="Keep the selected preset untouched and skip knob review.",
    )

    retrieval = parser.add_argument_group("retrieval network and instant-train")
    retrieval.add_argument(
        "--retrieval",
        type=_retrieval_arg,
        default=None,
        metavar="{" + ",".join(RETRIEVAL_MODES) + "}",
        help="RBNN neural retrieval mode: hybrid, dense, bm25, or off.",
    )
    retrieval.add_argument(
        "--retrieval-backend",
        choices=("builtin", "ann", "exact", "disk"),
        default=None,
        help="Local retrieval index backend (default: builtin).",
    )
    retrieval.add_argument(
        "--corpus-path",
        default=None,
        metavar="REL_PATH",
        help="Relative corpus directory for RBNN indexing (default: corpus).",
    )
    instant = retrieval.add_mutually_exclusive_group()
    instant.add_argument(
        "--instant-train",
        dest="instant_train",
        action="store_true",
        default=None,
        help="Enable instant-train warm start (1 epoch, 64 steps, LoRA + fast deltas).",
    )
    instant.add_argument(
        "--no-instant-train",
        dest="instant_train",
        action="store_false",
        help="Disable instant-train and use full training defaults.",
    )
    retrieval.add_argument(
        "--open-studio",
        dest="open_in_studio",
        action="store_true",
        default=None,
        help="Offer the open-in-studio handoff on the ready screen (default).",
    )
    retrieval.add_argument(
        "--no-open-studio",
        dest="open_in_studio",
        action="store_false",
        help="Skip the open-in-studio handoff on the ready screen.",
    )
    retrieval.add_argument(
        "--skip-retrieval",
        action="store_true",
        help="Skip retrieval choices and create with preset defaults.",
    )

    actions = parser.add_argument_group("actions")
    actions.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Run the flow headlessly with the supplied flags and create the project.",
    )
    actions.add_argument(
        "--skip",
        action="store_true",
        help="Skip onboarding, record the skip marker, and exit.",
    )
    actions.add_argument(
        "--reset",
        action="store_true",
        help="Clear saved onboarding state and completion marker before continuing.",
    )
    actions.add_argument(
        "--rerun",
        action="store_true",
        help="Start a fresh run, rehydrating the saved profile as editable defaults.",
    )
    actions.add_argument(
        "--status",
        action="store_true",
        help="Show onboarding completion/profile state and paths.",
    )
    actions.add_argument(
        "--why-knobs",
        action="store_true",
        help="Explain the ~1000-knob qwan.json schema, docs links, and an example.",
    )
    actions.add_argument(
        "--examples",
        action="store_true",
        help="Show example qwan.json documents and --set snippets.",
    )
    actions.add_argument(
        "--list-presets",
        "--presets",
        dest="list_presets",
        action="store_true",
        help="List available onboarding presets.",
    )

    output = parser.add_argument_group("output and environment")
    output.add_argument(
        "-w",
        "--workspace",
        default=None,
        metavar="PATH",
        help="Working directory for relative project paths (default: current directory).",
    )
    output.add_argument(
        "--plain",
        action="store_true",
        help="Do not launch the TUI or Rich styling; print plain text.",
    )
    output.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Print a machine-readable JSON snapshot and exit.",
    )
    output.add_argument(
        "--tui",
        action="store_true",
        help="Force the interactive Textual app (requires a TTY).",
    )
    output.add_argument(
        "--theme",
        choices=("dark", "light", "mono", "ansi"),
        default=None,
        help="Palette name for Rich/Textual output.",
    )
    output.add_argument(
        "--width",
        type=int,
        default=None,
        metavar="COLS",
        help="Output width for plain/Rich rendering (default: 88).",
    )
    output.add_argument(
        "--version",
        action="version",
        version=f"QWAN Studio onboarding {__version__}",
    )
    return parser


def build_initial_draft(args: argparse.Namespace) -> dict[str, Any] | None:
    """Collect only explicitly supplied project flags into a draft mapping."""
    draft: dict[str, Any] = {}
    for attr in (
        "name",
        "directory",
        "template",
        "model_name",
        "description",
        "dataset",
        "checkpoint",
    ):
        value = getattr(args, attr, None)
        if value is not None:
            draft[attr] = value
    for attr in (
        "retrieval_mode",
        "retrieval_backend",
        "corpus_path",
    ):
        value = getattr(args, attr, None)
        if value is not None:
            draft[attr] = value
    if getattr(args, "retrieval", None) is not None:
        draft["retrieval_enabled"] = args.retrieval != "off"
        draft["retrieval_mode"] = args.retrieval
    for attr in (
        "include_train",
        "git",
        "force",
        "dry_run",
        "instant_train",
        "open_in_studio",
    ):
        value = getattr(args, attr, None)
        if value is not None:
            draft[attr] = bool(value)
    if args.skip_knobs:
        draft["skipped_review"] = True
    return draft or None


def build_knob_overrides(args: argparse.Namespace) -> dict[str, Any]:
    return {path: raw for path, raw in (args.knob_sets or [])}


def _json_dump(payload: Any, stream: Any = None) -> None:
    out = stream if stream is not None else sys.stdout
    out.write(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False, default=str) + "\n")


def build_help_snapshot(flow: OnboardingFlow) -> dict[str, Any]:
    return {
        "stats": catalog_stats(),
        "sections": [section.to_dict() for section in why_1000_knobs()],
        "retrieval_intro": [section.to_dict() for section in retrieval_intro()],
        "templates": [
            {"id": key, **dict(value)} for key, value in TEMPLATE_INFO.items()
        ],
        "docs": [link.to_dict() for link in docs_links()],
        "example": flow.qwan_json_example(),
        "presets": [preset.to_dict() for preset in list_presets()],
    }


def build_examples_snapshot(flow: OnboardingFlow) -> dict[str, Any]:
    return {
        "selected_preset": flow.preset.id if flow.draft.preset_id in preset_ids() else "local-assistant",
        "examples": {preset_id: qwan_json_example(preset_id) for preset_id in preset_ids()},
        "docs": [link.to_dict() for link in docs_links()],
    }


def build_presets_snapshot() -> dict[str, Any]:
    return {"presets": [preset.to_dict() for preset in list_presets()]}


def _can_use_textual() -> bool:
    try:
        from . import ui as ui_module
    except Exception:
        return False
    return bool(getattr(ui_module, "TEXTUAL_AVAILABLE", False))


def _run_headless(
    flow: OnboardingFlow,
    *,
    skip_retrieval: bool = False,
) -> tuple[int, dict[str, Any]]:
    """Drive the flow from splash to ready without user interaction."""
    flow.start()
    if flow.errors:
        return EXIT_FAILURE, {
            "ok": False,
            "errors": list(flow.errors),
            "flow": flow.snapshot(),
        }
    # splash -> project -> preset -> knobs
    for expected in ("project", "preset", "knobs"):
        if flow.step_id != expected:
            if not flow.next_step():
                return EXIT_FAILURE, {
                    "ok": False,
                    "errors": list(flow.errors) or ["could not advance onboarding"],
                    "flow": flow.snapshot(),
                }
    skip_review = bool(flow.draft.skipped_review)
    if skip_review:
        ok = flow.skip_knob_review()
    else:
        ok = flow.next_step()
    if not ok or flow.step_id != "retrieval":
        return EXIT_FAILURE, {
            "ok": False,
            "errors": list(flow.errors) or ["could not advance to retrieval intro"],
            "flow": flow.snapshot(),
        }
    if skip_retrieval:
        ok = flow.skip_retrieval()
    else:
        ok = flow.next_step()
    if not ok or flow.outcome is None or not flow.outcome.ok:
        return EXIT_FAILURE, {
            "ok": False,
            "errors": list(flow.errors) or (list(flow.outcome.errors) if flow.outcome else []),
            "result": flow.result.to_dict() if flow.result else None,
            "flow": flow.snapshot(),
        }
    payload: dict[str, Any] = {
        "ok": True,
        "result": flow.result.to_dict() if flow.result else None,
        "flow": flow.snapshot(),
    }
    return EXIT_OK, payload


def _text_out(text: str) -> None:
    try:
        sys.stdout.write(text.rstrip("\n") + "\n")
    except BrokenPipeError:
        pass


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the standalone onboarding CLI or TUI and return an exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.tui and (args.plain or args.as_json):
        print("error: --tui cannot be combined with --plain or --json", file=sys.stderr)
        return EXIT_USAGE
    if args.plain and args.as_json:
        # JSON wins; no usage error so scripts can pass both safely.
        args.plain = True
    if args.width is not None and args.width < 24:
        print("error: --width must be at least 24", file=sys.stderr)
        return EXIT_USAGE

    workspace = Path(args.workspace).expanduser() if args.workspace else Path.cwd()
    if not workspace.exists() or not workspace.is_dir():
        print(f"error: workspace is not a directory: {workspace}", file=sys.stderr)
        return EXIT_USAGE

    env: Mapping[str, str] = dict(os.environ)
    if args.theme:
        env = dict(env)
        env["QWAN_ONBOARDING_THEME"] = args.theme

    try:
        store = OnboardingStore(OnboardingPaths.discover(env=env))
        flow = OnboardingFlow(
            store=store,
            cwd=workspace,
            env=env,
            initial_draft=build_initial_draft(args),
            preset_id=args.preset,
            knob_overrides=build_knob_overrides(args),
        )
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        if args.as_json:
            _json_dump({"ok": False, "errors": [str(exc)]})
        else:
            print(f"error: could not initialise onboarding: {exc}", file=sys.stderr)
        return EXIT_FAILURE

    if args.reset:
        flow.reset_onboarding()
        # Reset clears persisted profile; keep explicit CLI inputs for this run.
        flow = OnboardingFlow(
            store=store,
            cwd=workspace,
            env=env,
            initial_draft=build_initial_draft(args),
            preset_id=args.preset,
            knob_overrides=build_knob_overrides(args),
        )
    elif args.rerun:
        # Re-arm completion while retaining saved profile defaults in the draft.
        flow.rerun_onboarding()

    # -- informational actions ------------------------------------------------
    if args.status:
        if store.save_error:
            print(f"error: {store.save_error}", file=sys.stderr)
            return EXIT_FAILURE
        if args.as_json:
            payload = store.status()
            payload["flow"] = flow.snapshot()
            _json_dump(payload)
        else:
            text = render_status_plain(store)
            if args.width and args.width != 88:
                # Status is short; width only matters for wrapped values.
                text = render_status_plain(store)
            _text_out(text)
        return EXIT_OK

    if args.list_presets:
        if args.as_json:
            _json_dump(build_presets_snapshot())
        else:
            _text_out(render_presets_plain())
        return EXIT_OK

    if args.why_knobs:
        try:
            store.mark_seen_why()
        except Exception:
            pass
        if args.as_json:
            _json_dump(build_help_snapshot(flow))
        else:
            if args.plain or not RICH_AVAILABLE or not sys.stdout.isatty():
                _text_out(render_help_1000_plain(flow, args.width or 88))
            else:
                print_screen(flow, "why-knobs", plain=False, width=args.width or 88)
        return EXIT_OK

    if args.examples:
        if args.as_json:
            _json_dump(build_examples_snapshot(flow))
        else:
            _text_out(render_examples_plain(flow))
        return EXIT_OK

    # -- state-changing actions ----------------------------------------------
    if args.skip:
        result = flow.skip_onboarding(reason="skipped with qwan onboarding --skip")
        if args.as_json:
            _json_dump(result.to_dict())
        else:
            _text_out(
                "Onboarding skipped. Run `qwan onboarding --rerun` any time to start again, "
                "or `qwan onboarding --reset` to clear state."
            )
        return EXIT_OK

    if args.yes:
        code, payload = _run_headless(flow, skip_retrieval=bool(args.skip_retrieval))
        if args.as_json:
            _json_dump(payload)
        else:
            if code == EXIT_OK:
                print_screen(
                    flow,
                    "ready",
                    plain=bool(args.plain or not sys.stdout.isatty()),
                    width=args.width or 88,
                )
            else:
                errors = payload.get("errors") or ["Onboarding failed."]
                for error in errors:
                    print(f"error: {error}", file=sys.stderr)
                if flow.step_id == "ready" and flow.outcome is not None and not flow.outcome.ok:
                    print_screen(
                        flow,
                        "ready",
                        plain=bool(args.plain or not sys.stdout.isatty()),
                        width=args.width or 88,
                    )
                elif flow.step_id in ("project", "preset", "knobs", "retrieval"):
                    print_screen(
                        flow,
                        flow.step_id,
                        plain=bool(args.plain or not sys.stdout.isatty()),
                        width=args.width or 88,
                        stream=sys.stderr,
                    )
        return code

    # -- interactive TUI, or plain/Rich fallback ------------------------------
    if sys.stdin.isatty() and sys.stdout.isatty() and not args.plain and not args.as_json:
        if args.tui or _can_use_textual():
            if not _can_use_textual():
                print(
                    "error: --tui requested but Textual is not available; "
                    "install textual or use --plain",
                    file=sys.stderr,
                )
                return EXIT_FAILURE
            from . import ui as ui_module

            try:
                app = ui_module.OnboardingApp(
                    flow=flow,
                    cwd=workspace,
                    env=env,
                )
                app.run()
            except KeyboardInterrupt:
                return EXIT_CANCELLED
            except Exception as exc:  # noqa: BLE001 - degrade to plain output
                print(
                    f"warning: interactive onboarding failed ({type(exc).__name__}: {exc}); "
                    "showing plain output",
                    file=sys.stderr,
                )
            else:
                result = getattr(app, "result", None) or flow.result
                if result is not None:
                    if result.cancelled:
                        return EXIT_CANCELLED
                    if result.skipped:
                        return EXIT_OK
                    return result.exit_code
                if flow.outcome is not None and not flow.outcome.ok:
                    return EXIT_FAILURE
                return EXIT_OK
        elif not _can_use_textual():
            print(
                "warning: Textual is not installed; showing the plain onboarding screen.",
                file=sys.stderr,
            )

    if args.as_json:
        _json_dump(flow.snapshot())
        return EXIT_FAILURE if flow.errors else EXIT_OK

    try:
        use_plain = bool(args.plain or not sys.stdout.isatty())
        print_screen(flow, flow.step_id, plain=use_plain, width=args.width or 88)
    except BrokenPipeError:
        return EXIT_OK
    return EXIT_FAILURE if flow.errors else EXIT_OK


__all__ = [
    "EXIT_CANCELLED",
    "EXIT_FAILURE",
    "EXIT_OK",
    "EXIT_USAGE",
    "PROG",
    "__version__",
    "build_examples_snapshot",
    "build_help_snapshot",
    "build_initial_draft",
    "build_knob_overrides",
    "build_parser",
    "build_presets_snapshot",
    "main",
]


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
