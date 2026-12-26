"""Argument parser and command entry point for ``qwan train``.

Public integration surface:

    build_parser(prog=...) -> argparse.ArgumentParser
    add_train_arguments(parser) -> parser (for an existing subparser)
    run_train(argv, ...) -> int exit code (never raises for expected failures)
    main(argv=None) -> int (console entry wrapper)

All expected failure modes are mapped to the stable exit codes in
``errors.ExitCode``; ``--json`` reserves stdout for one final JSON document
and sends human progress/warnings to stderr.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, TextIO

from .checkpoints import (
    RunHistoryWriter,
    discover_checkpoints,
    discover_history,
    make_run_id,
    resolve_resume,
)
from .config import (
    TrainConfig,
    env_overrides,
    merge_config,
    normalize_cli_namespace,
)
from .errors import (
    ConfigError,
    Diagnostic,
    ExitCode,
    LaunchError,
    NotFoundError,
    TrainError,
    UsageError,
    ValidationError,
)
from .log_parser import TrainEvent
from .process import (
    CallableTrainRunner,
    ProcessLauncher,
    RunnerSpec,
    SubprocessLauncher,
    SubprocessTrainRunner,
    TrainRunner,
    find_train_executable,
    run_training,
)
from .render import (
    BaseRenderer,
    JsonRenderer,
    MetricsTracker,
    NullRenderer,
    PlainRenderer,
    RichLiveRenderer,
    RichLogRenderer,
    build_summary,
    create_renderer,
    format_duration,
    render_summary_rich,
)
from .tui_bridge import is_train_tui_available, launch_train_tui
from .validation import build_dry_run_plan, validate_config


class TrainArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that raises UsageError instead of calling sys.exit."""

    def error(self, message: str) -> None:  # type: ignore[override]
        raise UsageError(f"{self.prog}: {message}")


def add_train_arguments(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """Add all ``qwan train`` flags to an existing parser.

    Every option uses ``SUPPRESS`` defaults so only explicitly supplied flags
    land in the namespace and the config layer can apply qwan.toml/env
    precedence correctly.
    """

    suppress = argparse.SUPPRESS
    parser.add_argument(
        "spec_path",
        nargs="?",
        default=suppress,
        metavar="SPEC",
        help="optional positional path to the model spec (same as --spec)",
    )
    parser.add_argument("--spec", metavar="PATH", default=suppress, help="model spec (.qms) or model config path")
    parser.add_argument("--dataset", metavar="PATH", default=suppress, help="training dataset file or directory")
    parser.add_argument("--epochs", type=int, metavar="N", default=suppress, help="number of epochs (default: 1)")
    parser.add_argument("--batch-size", type=int, metavar="N", default=suppress, help="micro-batch size (default: 8)")
    parser.add_argument("--lr", type=float, metavar="RATE", default=suppress, help="base learning rate (default: 3e-4)")
    parser.add_argument("--min-lr", type=float, metavar="RATE", default=suppress, help="minimum learning rate for decay schedules")
    parser.add_argument(
        "--optimizer",
        metavar="NAME",
        default=suppress,
        help="optimizer: sgd | adam | adamw (default: adamw)",
    )
    parser.add_argument("--weight-decay", type=float, metavar="F", default=suppress, help="weight decay (default: 0.0)")
    parser.add_argument("--momentum", type=float, metavar="F", default=suppress, help="SGD momentum in [0, 1)")
    parser.add_argument("--nesterov", action="store_true", default=suppress, help="use Nesterov momentum with SGD")
    parser.add_argument("--beta1", type=float, metavar="F", default=suppress, help="Adam/AdamW beta1")
    parser.add_argument("--beta2", type=float, metavar="F", default=suppress, help="Adam/AdamW beta2")
    parser.add_argument("--eps", type=float, metavar="F", default=suppress, help="Adam/AdamW epsilon")
    parser.add_argument("--max-grad-norm", type=float, metavar="F", default=suppress, help="global gradient norm clip (0 disables)")
    parser.add_argument("--max-grad-value", type=float, metavar="F", default=suppress, help="elementwise gradient clip (0 disables)")
    parser.add_argument(
        "--schedule",
        metavar="NAME",
        default=suppress,
        help="lr schedule: constant | linear | cosine | cosine_warm_restarts | step | inverse_sqrt",
    )
    parser.add_argument("--warmup-steps", type=int, metavar="N", default=suppress, help="linear warmup steps")
    parser.add_argument("--total-steps", type=int, metavar="N", default=suppress, help="decay horizon in optimizer steps")
    parser.add_argument("--decay-steps", type=int, metavar="N", default=suppress, help="step-decay interval")
    parser.add_argument("--decay-rate", type=float, metavar="F", default=suppress, help="step-decay multiplier in (0, 1]")
    parser.add_argument("--power", type=float, metavar="F", default=suppress, help="inverse-sqrt power")
    parser.add_argument("--restart-period", type=float, metavar="F", default=suppress, help="cosine warm-restart period")
    parser.add_argument("--restart-mult", type=float, metavar="F", default=suppress, help="cosine warm-restart multiplier")
    parser.add_argument("--cycle-min-lr", type=float, metavar="RATE", default=suppress, help="cosine warm-restart trough lr")
    parser.add_argument("--checkpoint-dir", metavar="DIR", default=suppress, help="checkpoint/history directory (default: checkpoints)")
    parser.add_argument(
        "--resume",
        metavar="PATH",
        nargs="?",
        const="latest",
        default=suppress,
        help="resume from a checkpoint path, name, or 'latest' (bare --resume = latest)",
    )
    parser.add_argument("--seed", type=int, metavar="N", default=suppress, help="deterministic seed (default: 0)")
    parser.add_argument("--precision", metavar="DTYPE", default=suppress, help="fp32 | fp16 | bf16 (default: fp32)")
    parser.add_argument("--device", metavar="DEVICE", default=suppress, help="compute device: cpu | auto (default: cpu)")
    parser.add_argument("--cpu", action="store_true", default=suppress, help="force CPU execution")
    parser.add_argument("--grad-accum", type=int, metavar="N", default=suppress, help="gradient accumulation micro-batches per step")
    parser.add_argument("--eval-every", type=int, metavar="N", default=suppress, help="evaluate every N epochs (0 disables)")
    parser.add_argument(
        "--log-format",
        metavar="FMT",
        default=suppress,
        help="log format: human | plain | json | jsonl (default: human)",
    )
    parser.add_argument("--log-every", type=int, metavar="N", default=suppress, help="optimizer steps between train logs")
    parser.add_argument("--max-seq-len", type=int, metavar="N", default=suppress, help="maximum sequence length (0 = automatic)")
    parser.add_argument("--objective", metavar="NAME", default=suppress, help="causal | mlm (default: causal)")
    parser.add_argument("--shuffle", dest="shuffle", action="store_true", default=suppress, help="shuffle training data (default: on)")
    parser.add_argument("--no-shuffle", dest="shuffle", action="store_false", default=suppress, help="disable data shuffling")
    parser.add_argument("--drop-last", action="store_true", default=suppress, help="drop incomplete final batch")
    parser.add_argument("--early-stop-patience", type=int, metavar="N", default=suppress, help="early-stopping patience in epochs (0 disables)")
    parser.add_argument("--checkpoint-every-steps", type=int, metavar="N", default=suppress, help="periodic checkpoint interval in steps (0 disables)")
    parser.add_argument("--checkpoint-every-epochs", type=int, metavar="N", default=suppress, help="periodic checkpoint interval in epochs (0 disables)")
    parser.add_argument("--keep-history", dest="keep_history", action="store_true", default=suppress, help="write history.jsonl (default: on)")
    parser.add_argument("--no-history", dest="keep_history", action="store_false", default=suppress, help="do not write checkpoint/history metadata")
    parser.add_argument("--json", action="store_true", default=suppress, help="emit one machine-readable JSON result on stdout")
    parser.add_argument("--no-tui", action="store_true", default=suppress, help="disable the Textual training TUI")
    parser.add_argument("--live", action="store_true", default=suppress, help="use the one-shot Rich Live dashboard")
    parser.add_argument("--dry-run", action="store_true", default=suppress, help="validate config and print the launch plan without running")
    parser.add_argument("--config", metavar="PATH", default=suppress, help="path to qwan.toml (default: auto-discover upward)")
    parser.add_argument("--runner", metavar="PATH", default=suppress, help="path/name of the qwan-train executable")
    return parser


def build_parser(prog: str = "qwan train") -> argparse.ArgumentParser:
    parser = TrainArgumentParser(
        prog=prog,
        description="Train a QWAN model with the self-based native qwan-train runner.",
        argument_default=argparse.SUPPRESS,
        add_help=True,
    )
    add_train_arguments(parser)
    return parser


_RESUME_TOKENS = ("latest", "auto", "true", "1", "last", "none", "null", "false", "0")


def _absolutise_paths(config: TrainConfig, cwd: Optional[str]) -> None:
    """Resolve relative input/checkpoint paths against an explicit cwd."""

    if not cwd:
        return
    base = Path(cwd).expanduser()
    try:
        base = base.resolve()
    except OSError:
        pass
    for field_name in ("spec", "dataset", "checkpoint_dir"):
        value = getattr(config, field_name)
        if not value:
            continue
        path = Path(str(value)).expanduser()
        if not path.is_absolute():
            setattr(config, field_name, str(base / path))
    resume = config.resume
    if resume and str(resume).strip().lower() not in _RESUME_TOKENS:
        path = Path(str(resume)).expanduser()
        if not path.is_absolute():
            candidate = base / path
            if candidate.exists() or not Path(str(resume)).exists():
                config.resume = str(candidate)


def _looks_like_tty(stream: Any) -> bool:
    try:
        return bool(stream.isatty())
    except Exception:
        return False


def _env_truthy(value: Optional[str]) -> bool:
    if value is None:
        return False
    return value.strip().lower() in ("1", "true", "yes", "on")


def _print_diagnostics(diagnostics: Sequence[Diagnostic], stream: TextIO, *, warnings_only: bool = False) -> None:
    for diag in diagnostics:
        if warnings_only and diag.is_error:
            continue
        try:
            stream.write(diag.format_line() + "\n")
            stream.flush()
        except (OSError, ValueError):
            pass


def emit_error(
    error: TrainError,
    *,
    json_mode: bool,
    stdout: TextIO,
    stderr: TextIO,
) -> None:
    if json_mode:
        try:
            stdout.write(json.dumps(error.to_dict(), ensure_ascii=False, sort_keys=True) + "\n")
            stdout.flush()
        except (OSError, ValueError):
            pass
        # Still surface diagnostics on stderr for humans tailing logs.
        if error.diagnostics:
            _print_diagnostics(error.diagnostics, stderr)
    else:
        try:
            stderr.write(f"error: {error.message}\n")
            for diag in error.diagnostics:
                if diag.message != error.message:
                    stderr.write(diag.format_line() + "\n")
            stderr.flush()
        except (OSError, ValueError):
            pass


def _format_plan(plan: Any) -> str:
    cfg: TrainConfig = plan.config
    lines: List[str] = ["qwan train — dry run (no process launched)"]
    if cfg.config_file:
        lines.append(f"  config:         {cfg.config_file}")
    lines.append(f"  spec:           {cfg.spec or '(runner default)'}")
    lines.append(f"  dataset:        {cfg.dataset or '(runner default)'}")
    lines.append(
        f"  epochs:         {cfg.epochs}  batch-size: {cfg.batch_size}  grad-accum: {cfg.grad_accum}"
    )
    lines.append(
        f"  optimizer:      {cfg.optimizer}  lr: {cfg.lr:g}  min-lr: {cfg.min_lr:g}  weight-decay: {cfg.weight_decay:g}"
    )
    lines.append(f"  schedule:       {cfg.schedule}  warmup-steps: {cfg.warmup_steps}")
    lines.append(
        f"  precision:      {cfg.precision}  device: {cfg.effective_device}  seed: {cfg.seed}"
    )
    lines.append(
        f"  checkpoint-dir: {plan.checkpoint_dir}  ({plan.checkpoint_count} checkpoint(s), "
        f"{plan.history_count} history record(s))"
    )
    lines.append(f"  resume:         {plan.resume_resolved or '(none)'}")
    lines.append(f"  runner:         {plan.executable or '(not found)'}")
    lines.append("  command:")
    lines.append("    " + " ".join(_shell_quote(a) for a in plan.argv))
    if plan.diagnostics:
        lines.append("  diagnostics:")
        for diag in plan.diagnostics:
            lines.append("    " + diag.format_line())
    return "\n".join(lines)


def _shell_quote(value: str) -> str:
    import shlex

    return shlex.quote(str(value))


def _emit_dry_run(plan: Any, *, json_mode: bool, stdout: TextIO) -> None:
    if json_mode:
        try:
            stdout.write(json.dumps(plan.to_dict(), ensure_ascii=False, sort_keys=True) + "\n")
            stdout.flush()
        except (OSError, ValueError):
            pass
    else:
        try:
            stdout.write(_format_plan(plan) + "\n")
            stdout.flush()
        except (OSError, ValueError):
            pass


def _emit_final_summary(
    config: TrainConfig,
    renderer: BaseRenderer,
    tracker: MetricsTracker,
    summary: Dict[str, Any],
    *,
    stdout: TextIO,
) -> None:
    if config.json:
        try:
            stdout.write(json.dumps(summary, ensure_ascii=False, sort_keys=True) + "\n")
            stdout.flush()
        except (OSError, ValueError):
            pass
        return
    if config.log_format in ("json", "jsonl"):
        record = {"kind": "summary", "type": "summary", **summary}
        try:
            stdout.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
            stdout.flush()
        except (OSError, ValueError):
            pass
        return
    if isinstance(renderer, RichLiveRenderer):
        # RichLiveRenderer.finish() already printed the summary panel.
        return
    if isinstance(renderer, RichLogRenderer):
        render_summary_rich(renderer.console, summary)
        return
    # Plain summary
    metrics = summary.get("metrics", {}) or {}
    lines = [
        f"status: {summary.get('status')}  exit: {summary.get('exit_code')}  "
        f"duration: {summary.get('duration_human')}",
        f"epoch: {metrics.get('epoch', '—')}  step: {metrics.get('step', '—')}  "
        f"loss: {metrics.get('loss', '—')}  best_loss: {metrics.get('best_loss', '—')}  "
        f"eval_loss: {metrics.get('eval_loss', '—')}",
    ]
    if metrics.get("last_checkpoint"):
        lines.append(f"last checkpoint: {metrics['last_checkpoint']}")
    if summary.get("error"):
        lines.append(f"error: {summary['error']}")
    try:
        stdout.write("\n".join(lines) + "\n")
        stdout.flush()
    except (OSError, ValueError):
        pass


def _parse_argv(parser: argparse.ArgumentParser, argv: Sequence[str]) -> argparse.Namespace:
    return parser.parse_args(list(argv))


def run_train(
    argv: Optional[Sequence[str]] = None,
    *,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    stdin: Optional[TextIO] = None,
    environ: Optional[Mapping[str, str]] = None,
    cwd: Optional[str] = None,
    runner: Optional[TrainRunner] = None,
    launcher: Optional[ProcessLauncher] = None,
    parser: Optional[argparse.ArgumentParser] = None,
) -> int:
    """Execute the ``qwan train`` command and return an exit code."""

    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    inp = stdin if stdin is not None else sys.stdin
    env = dict(os.environ if environ is None else environ)
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    prog = "qwan train"
    active_parser = parser or build_parser(prog)
    json_mode = "--json" in raw_argv or _env_truthy(env.get("QWAN_TRAIN_JSON"))

    try:
        try:
            namespace = _parse_argv(active_parser, raw_argv)
        except SystemExit as exc:  # --help
            try:
                code = int(exc.code) if exc.code is not None else 0
            except (TypeError, ValueError):
                code = 0
            return code
        except UsageError as exc:
            emit_error(exc, json_mode=json_mode, stdout=out, stderr=err)
            return int(exc.exit_code)

        cli_values = normalize_cli_namespace(namespace)
        spec_path = cli_values.pop("spec_path", None)
        if spec_path and not cli_values.get("spec"):
            cli_values["spec"] = spec_path
        if "no_shuffle" in cli_values:  # defensive for custom parser wrappers
            no_shuffle = cli_values.pop("no_shuffle")
            if no_shuffle:
                cli_values["shuffle"] = False
        if "no_history" in cli_values:
            no_history = cli_values.pop("no_history")
            if no_history:
                cli_values["keep_history"] = False

        merge_result = merge_config(
            cli_values,
            environ=env,
            cwd=cwd,
            config_path=cli_values.pop("config", None),
        )
        config = merge_result.config
        _absolutise_paths(config, cwd)
        json_mode = bool(config.json or json_mode)
        merge_errors = [d for d in merge_result.diagnostics if d.is_error]
        if merge_errors:
            error = ConfigError(
                f"{len(merge_errors)} configuration error(s): {merge_errors[0].message}",
                diagnostics=merge_result.diagnostics,
            )
            emit_error(error, json_mode=json_mode, stdout=out, stderr=err)
            return int(error.exit_code)
        # Non-fatal merge warnings (unknown keys/env) are printed to stderr.
        _print_diagnostics(merge_result.diagnostics, err, warnings_only=True)

        validation_diags = validate_config(config)
        errors = [d for d in validation_diags if d.is_error]
        if errors:
            error = ValidationError(
                f"{len(errors)} validation error(s): {errors[0].message}",
                diagnostics=merge_result.diagnostics + validation_diags,
            )
            emit_error(error, json_mode=json_mode, stdout=out, stderr=err)
            return int(error.exit_code)
        _print_diagnostics(validation_diags, err, warnings_only=True)

        # Resolve --resume after validation (needs discovery for 'latest').
        if config.resume is not None and not config.dry_run:
            try:
                resolved = resolve_resume(config.resume, config.checkpoint_dir)
            except NotFoundError as exc:
                emit_error(exc, json_mode=json_mode, stdout=out, stderr=err)
                return int(exc.exit_code)
            except OSError as exc:
                error = NotFoundError(f"failed to resolve resume checkpoint: {exc}")
                emit_error(error, json_mode=json_mode, stdout=out, stderr=err)
                return int(error.exit_code)
            config.resume = resolved
        elif config.resume is not None and config.dry_run:
            # Dry-run can still resolve when a checkpoint exists; absent latest
            # is reported as a warning rather than preventing plan output.
            try:
                config.resume = resolve_resume(config.resume, config.checkpoint_dir)
            except (NotFoundError, OSError) as exc:
                validation_diags.append(
                    Diagnostic("warning", "VAL_RESUME_UNRESOLVED", str(exc), field="resume")
                )

        if config.dry_run:
            plan = build_dry_run_plan(
                config,
                diagnostics=merge_result.diagnostics + validation_diags,
                environ=env,
                cwd=cwd,
            )
            # Filter out the duplicate warning from build_dry_run_plan's own
            # validation pass; it only appends RUNNER_NOT_FOUND when needed.
            _emit_dry_run(plan, json_mode=json_mode, stdout=out)
            return 0 if not any(d.is_error for d in plan.diagnostics) else int(ExitCode.VALIDATION)

        # Interactive TUI path (A18). --live asks for the one-shot Rich Live
        # dashboard and therefore bypasses the Textual TUI.
        interactive = _looks_like_tty(inp) and _looks_like_tty(out)
        wants_tui = (
            interactive
            and not config.no_tui
            and not config.live
            and not config.json
            and not _env_truthy(env.get("QWAN_NO_TUI"))
        )
        if wants_tui and is_train_tui_available():
            active_runner_for_tui = runner
            if active_runner_for_tui is None and launcher is not None:
                active_runner_for_tui = SubprocessTrainRunner(launcher=launcher)
            try:
                return int(
                    launch_train_tui(
                        config,
                        runner=active_runner_for_tui,
                        history_writer=None,
                        stdout=out,
                        stderr=err,
                        stdin=inp,
                        dry_run=False,
                        argv=raw_argv,
                    )
                )
            except NotFoundError:
                pass

        # Prepare/validate the native executable before writing history or
        # creating directories, so a missing binary fails cheaply.
        active_runner: TrainRunner
        if runner is not None:
            active_runner = runner
        else:
            active_runner = SubprocessTrainRunner(launcher=launcher)
            try:
                active_runner.prepare(config, environ=env, cwd=cwd)  # type: ignore[attr-defined]
            except LaunchError as exc:
                emit_error(exc, json_mode=json_mode, stdout=out, stderr=err)
                return int(exc.exit_code)

        ckpt_dir = Path(config.checkpoint_dir).expanduser()
        try:
            ckpt_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            error = ConfigError(f"cannot create checkpoint directory {ckpt_dir}: {exc}")
            emit_error(error, json_mode=json_mode, stdout=out, stderr=err)
            return int(ExitCode.FAILURE)

        run_id = make_run_id()
        history_writer = RunHistoryWriter(
            ckpt_dir,
            run_id=run_id,
            enabled=bool(config.keep_history),
        )
        history_writer.record_run_start(config, argv=raw_argv)

        renderer = create_renderer(config, stdout=out, stderr=err)
        tracker = MetricsTracker(config=config)

        def on_event(event: TrainEvent) -> None:
            tracker.update(event)
            renderer.on_event(event)

        result = None
        try:
            result = active_runner.run(
                config,
                on_event,
                history_writer=history_writer,
                environ=env,
                cwd=cwd,
                stdin=None,
            )
        except TrainError as exc:
            history_writer.record_run_end(
                exit_code=int(exc.exit_code),
                status="failed",
                message=exc.message,
                final_step=tracker.step,
                final_epoch=tracker.epoch,
                checkpoint=tracker.last_checkpoint,
            )
            history_writer.close()
            renderer.close()
            emit_error(exc, json_mode=json_mode, stdout=out, stderr=err)
            return int(exc.exit_code)
        except KeyboardInterrupt:
            error = TrainError("interrupted", exit_code=ExitCode.INTERRUPTED)
            history_writer.record_run_end(
                exit_code=int(ExitCode.INTERRUPTED),
                status="interrupted",
                message="interrupted",
                final_step=tracker.step,
                final_epoch=tracker.epoch,
                checkpoint=tracker.last_checkpoint,
            )
            history_writer.close()
            renderer.close()
            emit_error(error, json_mode=json_mode, stdout=out, stderr=err)
            return int(ExitCode.INTERRUPTED)
        except Exception as exc:
            error = TrainError(f"training session failed: {exc}", exit_code=ExitCode.RUNTIME)
            history_writer.record_run_end(
                exit_code=int(ExitCode.RUNTIME),
                status="failed",
                message=str(exc),
                final_step=tracker.step,
                final_epoch=tracker.epoch,
                checkpoint=tracker.last_checkpoint,
            )
            history_writer.close()
            renderer.close()
            emit_error(error, json_mode=json_mode, stdout=out, stderr=err)
            return int(ExitCode.RUNTIME)

        exit_code = int(result.exit_code)
        status = "completed" if result.ok else (
            "interrupted" if result.interrupted else "failed"
        )
        history_writer.record_run_end(
            exit_code=exit_code,
            status=status,
            elapsed=result.duration,
            message=result.error_message,
            final_step=tracker.step,
            final_epoch=tracker.epoch,
            checkpoint=tracker.last_checkpoint,
        )
        history_writer.close()
        renderer.finish(config, result, tracker)
        summary = build_summary(config, result, tracker, run_id=run_id)
        if history_writer.errors:
            summary.setdefault("warnings", [])
            summary["warnings"] = list(summary.get("warnings", [])) + list(history_writer.errors)
        if validation_diags:
            warnings = [d.to_dict() for d in validation_diags if not d.is_error]
            if warnings:
                summary["diagnostics"] = warnings
        _emit_final_summary(config, renderer, tracker, summary, stdout=out)
        renderer.close()
        return exit_code
    except KeyboardInterrupt:
        try:
            err.write("error: interrupted\n")
            err.flush()
        except (OSError, ValueError):
            pass
        return int(ExitCode.INTERRUPTED)
    except TrainError as exc:
        emit_error(exc, json_mode=json_mode, stdout=out, stderr=err)
        return int(exc.exit_code)
    except OSError as exc:
        error = TrainError(f"I/O error: {exc}", exit_code=ExitCode.FAILURE)
        emit_error(error, json_mode=json_mode, stdout=out, stderr=err)
        return int(error.exit_code)
    except Exception as exc:  # defensive: unexpected bug still yields a code
        if _env_truthy(env.get("QWAN_DEBUG")):
            traceback.print_exc(file=err)
        error = TrainError(f"unexpected error: {exc}", exit_code=ExitCode.RUNTIME)
        emit_error(error, json_mode=json_mode, stdout=out, stderr=err)
        return int(error.exit_code)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Console-style entry point (``argv`` excludes the command name)."""

    return run_train(sys.argv[1:] if argv is None else argv)


__all__ = [
    "TrainArgumentParser",
    "add_train_arguments",
    "build_parser",
    "emit_error",
    "main",
    "run_train",
]
