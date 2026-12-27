"""Standalone CLI for the QWAN Studio project wizard.

Run as ``python -m studio.views.wizard``.  On a TTY with Textual available it
launches :class:`studio.views.wizard.screen.WizardApp`; otherwise (or with
``--yes``/``--plain``/``--json``) it drives
:class:`studio.views.wizard.handlers.WizardHandlers` headlessly and never
blocks for input.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from studio.onboarding.models import (
    KnobValidationError,
    OnboardingValidationError,
    RETRIEVAL_MODES,
    normalize_retrieval_mode,
    normalize_template,
)
from studio.onboarding.state import OnboardingPaths, OnboardingStore

from .diff import apply_knob_overrides, render_diff_preview
from .handlers import WizardHandlers
from .models import RETRIEVAL_BACKENDS, WIZARD_STEPS
from .presets import list_presets as list_preset_objects
from .presets import preset_summary
from .render import render_wizard_plain
from .templates import list_templates, template_summary

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2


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


def _parse_overrides(items: Sequence[str]) -> dict[str, str]:
    overrides: dict[str, str] = {}
    for item in items:
        path, sep, value = item.partition("=")
        if not sep or not path.strip():
            raise argparse.ArgumentTypeError(
                f"invalid override {item!r}; expected PATH=VALUE"
            )
        overrides[path.strip()] = value.strip()
    return overrides


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m studio.views.wizard",
        description=(
            "QWAN Studio project wizard: choose chat / rag / train / agent / custom, "
            "name the project, pick a preset, review the knob diff and RBNN retrieval "
            "options, then create the project and open it in Studio."
        ),
        epilog=(
            "Examples:\n"
            "  python -m studio.views.wizard\n"
            "  python -m studio.views.wizard --template rag --name notes --yes\n"
            "  python -m studio.views.wizard --template agent --preset agent-workbench --set retrieval_index.scoring.top_k=8 --yes\n"
            "  python -m studio.views.wizard --template train --instant-train --no-open-studio --yes --plain\n"
            "  python -m studio.views.wizard --list-templates --json\n"
            "  python -m studio.views.wizard --list-presets\n"
            "  python -m studio.views.wizard --show-template rag --plain\n"
            "  python -m studio.views.wizard --name demo --template chat --preview --json"
        ),
    )
    parser.add_argument("--cwd", default=None, help="Workspace directory for the new project (default: current directory).")
    project = parser.add_argument_group("project")
    project.add_argument("--name", default=None, help="Project name.")
    project.add_argument("--directory", default=None, help="Target directory (default: ./<name>).")
    project.add_argument(
        "-t",
        "--template",
        type=_template_arg,
        default=None,
        metavar="{" + ",".join(item.id for item in list_templates()) + "}",
        help="Wizard template: chat, rag, train, agent, or custom (legacy names aliased).",
    )
    project.add_argument("--model-name", default=None, help="Model identifier (derived from project name when omitted).")
    project.add_argument("--description", default=None, help="Project description.")
    project.add_argument("--dataset", default=None, help="Dataset path (default: data/train.bin).")
    project.add_argument("--checkpoint", default=None, help="Optional checkpoint path.")
    train = project.add_mutually_exclusive_group()
    train.add_argument("--include-train", dest="include_train", action="store_true", default=None, help="Include a train block.")
    train.add_argument("--no-include-train", dest="include_train", action="store_false", help="Omit the train block.")
    project.add_argument("--git", dest="git", action="store_true", default=None, help="Initialize a git repository.")
    project.add_argument("--no-git", dest="git", action="store_false", help="Do not initialize git.")
    project.add_argument("--force", action="store_true", help="Allow writing into a non-empty directory.")
    project.add_argument("--dry-run", action="store_true", help="Validate and preview without writing files.")
    project.add_argument("--open-studio", dest="open_in_studio", action="store_true", default=None, help="Offer the open-in-studio handoff (default).")
    project.add_argument("--no-open-studio", dest="open_in_studio", action="store_false", help="Skip the open-in-studio handoff.")

    preset = parser.add_argument_group("preset and knobs")
    preset.add_argument("--preset", default=None, help="Starting preset id or alias (e.g. local-assistant, neural-rag, instant-train).")
    preset.add_argument(
        "-k",
        "--set",
        "--knob",
        dest="overrides",
        action="append",
        default=[],
        metavar="PATH=VALUE",
        help="Override one schematic knob (repeatable).",
    )
    preset.add_argument("--skip-knobs", action="store_true", help="Keep the preset's knob values and jump to preview.")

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
        choices=RETRIEVAL_BACKENDS,
        default=None,
        help="Local retrieval index backend (default: builtin).",
    )
    retrieval.add_argument("--corpus-path", default=None, metavar="REL_PATH", help="Relative corpus directory (default: corpus).")
    instant = retrieval.add_mutually_exclusive_group()
    instant.add_argument("--instant-train", dest="instant_train", action="store_true", default=None, help="Enable instant-train warm start.")
    instant.add_argument("--no-instant-train", dest="instant_train", action="store_false", help="Disable instant-train.")
    retrieval.add_argument("--skip-retrieval", action="store_true", help="Skip retrieval choices and create with preset defaults.")
    retrieval.add_argument("--skip", "--skip-all", dest="skip_all", action="store_true", help="Skip optional steps and create with defaults + current flags.")

    mode = parser.add_argument_group("mode and output")
    mode.add_argument("-y", "--yes", action="store_true", help="Run headlessly with supplied values and defaults.")
    mode.add_argument("--plain", action="store_true", help="Print the plain-text wizard screens (no Textual).")
    mode.add_argument("--json", dest="as_json", action="store_true", help="Print a JSON report of the run.")
    mode.add_argument("--no-textual", action="store_true", help="Never launch the interactive Textual UI.")
    mode.add_argument("--preview", action="store_true", help="Stop after the preview screen without creating the project.")
    mode.add_argument("--step", choices=WIZARD_STEPS, default=None, help="Render one wizard screen headlessly.")
    mode.add_argument("--no-state", action="store_true", help="Do not read or write onboarding completion state.")

    info = parser.add_argument_group("inspection")
    info.add_argument("--list-templates", action="store_true", help="List wizard templates and exit.")
    info.add_argument("--list-presets", action="store_true", help="List curated presets and exit.")
    info.add_argument("--show-template", type=_template_arg, default=None, metavar="TEMPLATE", help="Show one template's metadata and exit.")
    info.add_argument("--show-preset", default=None, metavar="PRESET", help="Show one preset's summary and exit.")
    return parser


def _info_payload(args: argparse.Namespace) -> dict[str, Any] | None:
    if args.list_templates:
        return {"templates": [spec.to_dict() for spec in list_templates()]}
    if args.list_presets:
        return {"presets": [preset_summary(p.id) for p in list_preset_objects()]}
    if args.show_template:
        return {"template": template_summary(args.show_template)}
    if args.show_preset:
        try:
            return {"preset": preset_summary(args.show_preset)}
        except OnboardingValidationError as exc:
            return {"ok": False, "errors": list(exc.errors)}
    return None


def _print_info(payload: dict[str, Any], *, as_json: bool) -> int:
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True))
        return EXIT_OK if payload.get("ok", True) else EXIT_FAILURE
    if "templates" in payload:
        for item in payload["templates"]:
            print(f"{item['id']:<8} {item['title']:<8} {item['tagline']}")
            print(f"         init={item['init_template']} preset={item['default_preset']} retrieval={item['retrieval_default']} dirs={','.join(item['directories'])}")
        return EXIT_OK
    if "presets" in payload:
        for item in payload["presets"]:
            print(f"{item['id']:<16} {item['name']}  template={item['template']} knobs={item['knob_count']}")
            if item.get("tagline"):
                print(f"                 {item['tagline']}")
        return EXIT_OK
    if "template" in payload:
        info = payload["template"]
        print(f"{info['title']} ({info['id']})")
        print(info["description"])
        print(f"init: {info['init_template']}  dirs: {', '.join(info['directories'])}")
        print(f"default preset: {info['default_preset']}  retrieval: {info['retrieval_default']}")
        return EXIT_OK
    if "preset" in payload:
        item = payload["preset"]
        print(f"{item['name']} ({item['id']})")
        print(item.get("tagline", ""))
        print(f"template: {item['template']}  knobs: {item['knob_count']}")
        return EXIT_OK
    if "errors" in payload:
        for error in payload["errors"]:
            print(f"error: {error}", file=sys.stderr)
        return EXIT_FAILURE
    return EXIT_OK


def _make_handlers(args: argparse.Namespace) -> tuple[WizardHandlers | None, list[str]]:
    cwd = Path(args.cwd or Path.cwd())
    store = None
    if not args.no_state:
        store = OnboardingStore(OnboardingPaths.discover())
    initial: dict[str, Any] = {}
    if args.name is not None:
        initial["name"] = args.name
    if args.directory is not None:
        initial["directory"] = args.directory
    if args.template is not None:
        initial["template"] = args.template
    if args.preset is not None:
        initial["preset_id"] = args.preset
    if args.model_name is not None:
        initial["model_name"] = args.model_name
    if args.description is not None:
        initial["description"] = args.description
    if args.dataset is not None:
        initial["dataset"] = args.dataset
    if args.checkpoint is not None:
        initial["checkpoint"] = args.checkpoint
    if args.include_train is not None:
        initial["include_train"] = bool(args.include_train)
    if args.git is not None:
        initial["git"] = bool(args.git)
    if args.force:
        initial["force"] = True
    if args.dry_run:
        initial["dry_run"] = True
    if args.open_in_studio is not None:
        initial["open_in_studio"] = bool(args.open_in_studio)
    if args.retrieval is not None:
        initial["retrieval_enabled"] = args.retrieval != "off"
        initial["retrieval_mode"] = args.retrieval
    if args.retrieval_backend is not None:
        initial["retrieval_backend"] = args.retrieval_backend
    if args.corpus_path is not None:
        initial["corpus_path"] = args.corpus_path
    if args.instant_train is not None:
        initial["instant_train"] = bool(args.instant_train)

    try:
        overrides = _parse_overrides(args.overrides)
    except argparse.ArgumentTypeError as exc:
        return None, [str(exc)]

    skip_knobs = bool(args.skip_knobs or args.skip_all)
    handlers = WizardHandlers(
        cwd=cwd,
        store=store,
        initial_draft=initial or None,
        preset_id=args.preset,
        knob_overrides=None if skip_knobs and overrides else (overrides or None),
        progress=_progress_printer if args.plain and not args.as_json else None,
    )
    errors = list(handlers.errors)
    if args.skip_knobs:
        handlers.draft.skipped_review = True
    if args.skip_all:
        handlers.draft.skipped_review = True
    return handlers, errors


def _progress_printer(message: str, fraction: float) -> None:
    print(f"  [{int(max(0.0, min(1.0, fraction)) * 100):3d}%] {message}", file=sys.stderr)


def _prepare_step(
    handlers: WizardHandlers,
    args: argparse.Namespace,
) -> tuple[bool, list[str]]:
    """Advance headlessly to the requested or final screen."""
    target = args.step or ("preview" if args.preview else "ready")
    if target not in WIZARD_STEPS:
        return False, [f"unknown wizard step {target!r}"]
    if handlers.errors:
        return False, list(handlers.errors)

    if handlers.step_id == "template":
        if target == "template":
            return True, []
        if handlers.validate_template():
            return False, list(handlers.errors) or ["invalid template"]
        if not handlers.next_step():
            return False, list(handlers.errors) or ["could not advance from template"]

    if handlers.step_id == "details":
        if target == "details":
            return True, []
        # Fill a safe default name so --yes/--skip never blocks.
        if not handlers.draft.name.strip():
            handlers.update_draft(name="qwan-project")
        if not handlers.next_step():
            return False, list(handlers.errors) or ["could not advance from details"]

    if handlers.step_id == "preset":
        if target == "preset":
            return True, []
        if args.skip_knobs or args.skip_all:
            handlers.skip_knobs()
            if args.overrides:
                try:
                    apply_knob_overrides(handlers.draft, _parse_overrides(args.overrides))
                except (argparse.ArgumentTypeError, KnobValidationError) as exc:
                    return False, [str(exc)]
                handlers.update_draft()
        else:
            if not handlers.draft.knobs:
                handlers.select_preset(handlers.draft.preset_id)
            if not handlers.next_step():
                return False, list(handlers.errors) or ["could not advance from preset"]

    if handlers.step_id == "preview":
        if target == "preview":
            return True, []
        if args.skip_retrieval or args.skip_all:
            # Respect explicit retrieval/instant flags and knob overrides;
            # defaults come from the preset when flags were omitted.
            if not handlers.create():
                return False, list(handlers.errors) or ["could not create project"]
        elif not handlers.next_step():
            return False, list(handlers.errors) or ["could not create project"]

    return True, []


def _prompt_flow(handlers: WizardHandlers) -> None:
    """Simple line-based prompts for TTY hosts without Textual."""
    def ask(label: str, default: str) -> str:
        try:
            value = input(f"{label} [{default}]: ").strip()
        except (EOFError, KeyboardInterrupt):
            return default
        return value or default

    handlers.update_draft(
        name=ask("Project name", handlers.draft.name or "qwan-project"),
        template=ask("Template", handlers.draft.template),
        directory=ask("Directory", handlers.draft.directory or ""),
    )
    if handlers.step_id == "template":
        handlers.next_step()
    if handlers.step_id == "details":
        handlers.next_step()
    if handlers.step_id == "preset":
        handlers.select_preset(ask("Preset", handlers.draft.preset_id))
        handlers.next_step()
    if handlers.step_id == "preview":
        handlers.set_retrieval(
            retrieval_mode=ask("Retrieval mode", handlers.draft.effective_retrieval_mode()),
            retrieval_backend=ask("Retrieval backend", handlers.draft.retrieval_backend or "builtin"),
            corpus_path=ask("Corpus path", handlers.draft.corpus_path or "corpus"),
        )
        handlers.next_step()


def _emit_plain(handlers: WizardHandlers, args: argparse.Namespace, target: str) -> None:
    print(render_wizard_plain(handlers, screen=target if args.step else None))


def _emit_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True, default=str))


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_USAGE

    info = _info_payload(args)
    if info is not None:
        return _print_info(info, as_json=args.as_json)

    handlers, errors = _make_handlers(args)
    if handlers is None:
        if args.as_json:
            _emit_json({"ok": False, "errors": errors})
        else:
            for error in errors:
                print(f"error: {error}", file=sys.stderr)
        return EXIT_USAGE

    interactive = (
        sys.stdin.isatty()
        and sys.stdout.isatty()
        and not args.yes
        and not args.plain
        and not args.as_json
        and not args.no_textual
        and not args.step
        and not args.preview
        and not errors
    )
    if interactive:
        try:
            from .screen import TEXTUAL_AVAILABLE, WizardApp
        except Exception:
            TEXTUAL_AVAILABLE, WizardApp = False, None
        if TEXTUAL_AVAILABLE and WizardApp is not None:
            app = WizardApp(handlers)
            try:
                app.run()
            except Exception as exc:
                print(f"Interactive wizard failed: {exc}", file=sys.stderr)
                return EXIT_FAILURE
            result = handlers.result
            if result is not None:
                if args.as_json:
                    _emit_json({"ok": result.ok, "result": result.to_dict(), "flow": handlers.snapshot()})
                else:
                    print(render_wizard_plain(handlers, screen="ready"), end="")
            return EXIT_OK if result is None or result.ok else EXIT_FAILURE
        # TTY without Textual: simple line prompts, then headless validation.
        _prompt_flow(handlers)

    if args.step:
        if args.step != handlers.step_id:
            ok, step_errors = _prepare_step(handlers, args)
            if not ok:
                if args.as_json:
                    _emit_json({"ok": False, "errors": step_errors, "flow": handlers.snapshot()})
                else:
                    for error in step_errors:
                        print(f"error: {error}", file=sys.stderr)
                return EXIT_FAILURE
        if args.as_json:
            _emit_json(
                {
                    "ok": not handlers.errors,
                    "step": args.step,
                    "snapshot": handlers.snapshot(),
                    "errors": list(handlers.errors),
                }
            )
        else:
            print(render_wizard_plain(handlers, screen=args.step), end="")
        return EXIT_OK if not handlers.errors else EXIT_FAILURE

    target = args.step or ("preview" if args.preview else "ready")

    if args.skip_all:
        handlers.draft.skipped_review = True
        if args.retrieval is None:
            handlers.draft.retrieval_enabled = False
            handlers.draft.retrieval_mode = "off"

    ok, step_errors = _prepare_step(handlers, args)
    if not ok:
        payload = {
            "ok": False,
            "errors": step_errors,
            "flow": handlers.snapshot(),
        }
        if args.as_json:
            _emit_json(payload)
        else:
            if step_errors:
                for error in step_errors:
                    print(f"error: {error}", file=sys.stderr)
            if args.plain:
                _emit_plain(handlers, args, handlers.step_id)
        return EXIT_FAILURE

    if target == "preview" or args.preview:
        if args.as_json:
            _emit_json(
                {
                    "ok": not handlers.errors,
                    "preview": handlers.preview(),
                    "diff": render_diff_preview(handlers.draft, changed_only=False),
                    "snapshot": handlers.snapshot(),
                    "errors": list(handlers.errors),
                }
            )
        else:
            print(render_wizard_plain(handlers, screen="preview"), end="")
        return EXIT_OK if not handlers.errors else EXIT_FAILURE

    if args.plain:
        print(render_wizard_plain(handlers, screen="preview"), end="")
        print()
        print(render_wizard_plain(handlers, screen="ready"), end="")
    elif not args.as_json:
        print(render_wizard_plain(handlers, screen="ready"), end="")

    if args.as_json:
        result = handlers.result
        _emit_json(
            {
                "ok": bool(result and result.ok),
                "result": result.to_dict() if result else None,
                "flow": handlers.snapshot(),
            }
        )
    return EXIT_OK if handlers.result is not None and handlers.result.ok else EXIT_FAILURE


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
