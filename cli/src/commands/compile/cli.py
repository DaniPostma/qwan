"""Argument parser and command entry point for ``qwan compile``.

Public entry points:

- ``build_parser()`` / ``add_arguments(parser)`` for standalone or embedded use.
- ``register(subparsers)`` to attach the ``compile`` subcommand to a parent CLI.
- ``run_from_namespace(args)`` / ``main(argv)`` returning an integer exit code.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import os
import shlex
import sys
import threading
from pathlib import Path
from typing import Any, Optional, TextIO

from .config import (
    env_bool,
    env_float,
    env_int,
    env_value,
    load_config,
    parse_bool,
    pick,
)
from .models import (
    ALIGNMENTS,
    QUANTIZATIONS,
    CompileOptions,
    CompileResult,
    ExitCode,
    sanitize_model_name,
    is_valid_alignment,
)
from .render import make_renderer
from .runner import RunnerCallbacks, error_result, run_once
from .watch import collect_watch_paths, make_watch_session


class UsageError(Exception):
    """Invalid flags, input, or configuration (exit code 2)."""


class CompileArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise UsageError(message)


def _get(args: Any, key: str, default: Any = None) -> Any:
    if isinstance(args, dict):
        return args.get(key, default)
    return getattr(args, key, default)


def _verbose_level(value: Any) -> int:
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, int):
        return max(0, value)
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 1 if value else 0


def _cfg_int(cfg: dict[str, Any], key: str, fallback_keys: tuple[str, ...] = ()) -> Optional[int]:
    candidates = [key, *fallback_keys]
    for name in candidates:
        value = cfg.get(name)
        if value is None or isinstance(value, bool):
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return None


def _cfg_float(cfg: dict[str, Any], key: str) -> Optional[float]:
    value = cfg.get(key)
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _shlex_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if str(item)]
    text = str(value).strip()
    if not text:
        return []
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def _tui_available() -> bool:
    if importlib.util.find_spec("textual") is None:
        return False
    return True


def _read_source_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise UsageError(f"input spec is not valid UTF-8: {path}: {exc}") from exc
    except OSError as exc:
        raise UsageError(f"cannot read input spec {path}: {exc}") from exc


def _failure_payload(
    code: str,
    message: str,
    exit_code: int,
    *,
    input_spec: Optional[str] = None,
    output: Optional[str] = None,
    model_name: Optional[str] = None,
    quantization: Optional[str] = None,
    alignment: Optional[int] = None,
) -> dict[str, Any]:
    return {
        "schema": "qwan.compile.result.v1",
        "ok": False,
        "exitCode": int(exit_code),
        "input": input_spec,
        "output": output,
        "model": model_name,
        "quantization": quantization,
        "alignment": alignment,
        "durationMs": 0.0,
        "preview": False,
        "backend": "",
        "size": None,
        "sections": [],
        "checksums": {},
        "manifest": None,
        "diagnostics": [
            {"severity": "error" if exit_code != 4 else "info", "code": code, "message": message}
        ],
        "error": {"code": code, "message": message},
    }


def _emit_failure(
    code: str,
    message: str,
    exit_code: int,
    *,
    json_mode: bool,
    stdout: TextIO,
    stderr: TextIO,
    input_spec: Optional[str] = None,
    output: Optional[str] = None,
    model_name: Optional[str] = None,
    quantization: Optional[str] = None,
    alignment: Optional[int] = None,
) -> int:
    if json_mode:
        payload = _failure_payload(
            code,
            message,
            exit_code,
            input_spec=input_spec,
            output=output,
            model_name=model_name,
            quantization=quantization,
            alignment=alignment,
        )
        stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
        stdout.flush()
    else:
        stderr.write(f"qwan compile: error: {message}\n")
        stderr.flush()
    return int(exit_code)


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------


def add_arguments(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """Add all ``qwan compile`` flags to an existing parser."""

    parser.add_argument(
        "input_pos",
        nargs="?",
        metavar="INPUT",
        help="model spec file (.qms); use '-' to read from stdin",
    )
    parser.add_argument(
        "-i",
        "--input",
        "--spec",
        dest="input_flag",
        metavar="SPEC",
        default=None,
        help="input model spec (alias for the positional INPUT; '-' reads stdin)",
    )
    parser.add_argument(
        "-o",
        "--out",
        dest="out",
        metavar="PATH",
        default=None,
        help="output .qbin path or directory (default: compiled/<model>.qbin)",
    )
    parser.add_argument(
        "--quant",
        choices=QUANTIZATIONS,
        default=None,
        metavar="fp32|int8|int4",
        help="weight quantization for emitted tensors (default: fp32)",
    )
    parser.add_argument(
        "--align",
        type=int,
        default=None,
        metavar="BYTES",
        help="section payload alignment, power of two 64..65536 (default: 64)",
    )
    parser.add_argument(
        "-w",
        "--watch",
        action="store_true",
        default=False,
        help="recompile when the spec, imports, or dataset change (debounced)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        default=False,
        dest="json",
        help="emit machine-readable JSON result (NDJSON per run with --watch)",
    )
    tui_group = parser.add_mutually_exclusive_group()
    tui_group.add_argument(
        "--tui",
        dest="tui",
        action="store_true",
        default=None,
        help="force the live Textual compile view",
    )
    tui_group.add_argument(
        "--no-tui",
        dest="tui",
        action="store_false",
        default=None,
        help="disable the live TUI and use plain/Rich terminal output",
    )
    parser.add_argument(
        "-j",
        "--jobs",
        type=int,
        default=None,
        metavar="N",
        help="worker/thread count hint passed to the compiler (default: 1)",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="count",
        default=0,
        help="increase verbosity (-v logs, -vv raw transport lines)",
    )
    parser.add_argument(
        "--transport",
        choices=("auto", "command", "http"),
        default=None,
        help="compile transport: native command, Studio HTTP bridge, or auto (default)",
    )
    parser.add_argument(
        "--compile-cmd",
        "--command",
        dest="compile_cmd",
        metavar="CMD",
        default=None,
        help=(
            "native compiler command; supports placeholders {input} {out} {quant} "
            "{align} {jobs} {model} {dataset} {tokenizer}"
        ),
    )
    parser.add_argument(
        "--endpoint",
        metavar="URL",
        default=None,
        help="Studio compiler bridge endpoint (default: http://127.0.0.1:8000/api/compile)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="compile timeout in seconds (0 disables; default: 0)",
    )
    parser.add_argument(
        "--transport-arg",
        dest="transport_arg",
        action="append",
        default=None,
        metavar="ARG",
        help="extra argument appended to the native compiler command (repeatable)",
    )
    parser.add_argument(
        "--dataset",
        metavar="DIR",
        default=None,
        help="dataset directory for native/frontend compilation",
    )
    parser.add_argument(
        "--tokenizer",
        metavar="PATH",
        default=None,
        help="tokenizer source path for native/frontend compilation",
    )
    parser.add_argument(
        "--model-name",
        dest="model_name",
        metavar="NAME",
        default=None,
        help="model name recorded in the manifest (default: input stem)",
    )
    parser.add_argument(
        "--no-tokenizer",
        action="store_true",
        default=False,
        help="exclude tokenizer sections from the build",
    )
    parser.add_argument(
        "--no-index",
        action="store_true",
        default=False,
        help="exclude retrieval index sections from the build",
    )
    parser.add_argument(
        "--no-patterns",
        action="store_true",
        default=False,
        help="exclude pattern sections from the build",
    )
    parser.add_argument(
        "--manifest",
        metavar="PATH",
        default=None,
        help="read the output manifest from this sidecar path",
    )
    parser.add_argument(
        "--debounce",
        type=float,
        default=None,
        metavar="SECONDS",
        help="watch-mode debounce interval (default: 0.35)",
    )
    parser.add_argument(
        "--poll-interval",
        dest="poll_interval",
        type=float,
        default=None,
        metavar="SECONDS",
        help="watch-mode filesystem poll interval (default: 0.2)",
    )
    return parser


def build_parser(prog: str = "qwan compile") -> CompileArgumentParser:
    parser = CompileArgumentParser(
        prog=prog,
        description="Compile a QWAN model spec into a qbin v2 model using the native qwan-compile binary or Studio bridge.",
        epilog=(
            "Environment: QWAN_COMPILE_TRANSPORT, QWAN_COMPILE_CMD/QWAN_COMPILE_BIN, "
            "QWAN_COMPILE_ENDPOINT, QWAN_COMPILE_JOBS, QWAN_COMPILE_ALIGN, QWAN_COMPILE_QUANT, "
            "QWAN_COMPILE_TIMEOUT, QWAN_COMPILE_DATASET, QWAN_COMPILE_TOKENIZER, QWAN_NO_TUI."
        ),
    )
    add_arguments(parser)
    return parser


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


def _resolve_options_and_source(
    args: Any,
    stdout_stream: Optional[TextIO] = None,
    stderr_stream: Optional[TextIO] = None,
) -> tuple[CompileOptions, str, int, bool, Optional[bool]]:
    is_json = bool(_get(args, "json", False))
    verbose = _verbose_level(_get(args, "verbose", 0))

    pos_input = _get(args, "input_pos", None)
    flag_input = _get(args, "input_flag", None)
    if pos_input and flag_input and str(pos_input) != str(flag_input):
        raise UsageError("input spec provided both positionally and with --input/--spec")
    raw_input = flag_input or pos_input
    if not raw_input:
        raise UsageError("an input model spec is required (positional INPUT or --input/--spec)")

    raw_input_text = str(raw_input)
    source_path: Optional[Path] = None
    if raw_input_text == "-":
        try:
            source_text = sys.stdin.read()
        except OSError as exc:
            raise UsageError(f"cannot read spec from stdin: {exc}") from exc
    else:
        candidate = Path(raw_input_text).expanduser()
        if not candidate.exists():
            raise UsageError(f"input spec not found: {raw_input_text}")
        if candidate.is_dir():
            raise UsageError(
                f"input spec must be a file, not a directory: {raw_input_text} "
                "(use --dataset for dataset directories)"
            )
        if not candidate.is_file():
            raise UsageError(f"input spec is not a regular file: {raw_input_text}")
        source_path = candidate
        source_text = _read_source_file(candidate)

    cfg = load_config(Path.cwd())
    if not cfg and source_path is not None:
        cfg = load_config(source_path.parent)

    compact_input = raw_input_text if source_path is not None else "<stdin>"

    transport = str(
        pick(
            _get(args, "transport", None),
            env_value("QWAN_COMPILE_TRANSPORT"),
            cfg.get("transport"),
            "auto",
        )
    ).lower()
    if transport not in ("auto", "command", "http"):
        raise UsageError(f"invalid --transport {transport!r}; expected auto, command, or http")

    command = pick(
        _get(args, "compile_cmd", None),
        env_value("QWAN_COMPILE_CMD"),
        cfg.get("command", cfg.get("compile_cmd")),
        None,
    )
    if command is not None:
        command = str(command)

    endpoint = pick(
        _get(args, "endpoint", None),
        env_value("QWAN_COMPILE_ENDPOINT"),
        cfg.get("endpoint"),
        None,
    )
    if endpoint is not None:
        endpoint = str(endpoint)

    quant = pick(
        _get(args, "quant", None),
        env_value("QWAN_COMPILE_QUANT"),
        cfg.get("quant", cfg.get("quantization")),
        "fp32",
    )
    quant = str(quant).strip().lower()
    if quant not in QUANTIZATIONS:
        raise UsageError(
            f"invalid quantization {quant!r}; expected one of {', '.join(QUANTIZATIONS)}"
        )

    align_raw = pick(
        _get(args, "align", None),
        env_int("QWAN_COMPILE_ALIGN"),
        _cfg_int(cfg, "align"),
        64,
    )
    try:
        align = int(align_raw)
    except (TypeError, ValueError) as exc:
        raise UsageError(f"invalid --align value {align_raw!r}; expected an integer") from exc
    if not is_valid_alignment(align):
        raise UsageError(
            f"invalid alignment {align}; expected a power of two between {ALIGNMENTS[0]} and {ALIGNMENTS[-1]}"
        )

    jobs_raw = pick(
        _get(args, "jobs", None),
        env_int("QWAN_COMPILE_JOBS"),
        _cfg_int(cfg, "jobs", ("threads",)),
        1,
    )
    try:
        jobs = int(jobs_raw)
    except (TypeError, ValueError) as exc:
        raise UsageError(f"invalid --jobs value {jobs_raw!r}; expected an integer") from exc
    if jobs < 1 or jobs > 1024:
        raise UsageError(f"invalid --jobs value {jobs}; expected 1..1024")

    timeout = float(
        pick(
            _get(args, "timeout", None),
            env_float("QWAN_COMPILE_TIMEOUT"),
            _cfg_float(cfg, "timeout"),
            0.0,
        )
    )
    if not math.isfinite(timeout) or timeout < 0:
        raise UsageError(f"invalid --timeout {timeout}; expected a non-negative number")

    debounce = float(
        pick(
            _get(args, "debounce", None),
            env_float("QWAN_COMPILE_DEBOUNCE"),
            _cfg_float(cfg, "debounce"),
            0.35,
        )
    )
    if not math.isfinite(debounce) or debounce < 0:
        raise UsageError(f"invalid --debounce {debounce}; expected a non-negative number")

    poll_interval = float(
        pick(
            _get(args, "poll_interval", None),
            env_float("QWAN_COMPILE_POLL_INTERVAL"),
            _cfg_float(cfg, "poll_interval"),
            0.2,
        )
    )
    if not math.isfinite(poll_interval) or poll_interval <= 0:
        raise UsageError(f"invalid --poll-interval {poll_interval}; expected a positive number")

    explicit_transport_args = _get(args, "transport_arg", None)
    if explicit_transport_args is not None:
        transport_args = tuple(str(a) for a in explicit_transport_args)
    else:
        cfg_args = _shlex_list(cfg.get("transport_args"))
        env_args = _shlex_list(env_value("QWAN_COMPILE_TRANSPORT_ARGS"))
        transport_args = tuple([*cfg_args, *env_args])

    dataset_value = pick(
        _get(args, "dataset", None),
        env_value("QWAN_COMPILE_DATASET"),
        cfg.get("dataset"),
        None,
    )
    dataset_path: Optional[Path] = None
    if dataset_value:
        dataset_path = Path(str(dataset_value)).expanduser()
        if not dataset_path.exists():
            raise UsageError(f"dataset path not found: {dataset_path}")

    tokenizer_value = pick(
        _get(args, "tokenizer", None),
        env_value("QWAN_COMPILE_TOKENIZER"),
        cfg.get("tokenizer"),
        None,
    )
    tokenizer_path: Optional[Path] = None
    if tokenizer_value:
        tokenizer_path = Path(str(tokenizer_value)).expanduser()
        if not tokenizer_path.exists():
            raise UsageError(f"tokenizer path not found: {tokenizer_path}")

    include_tokenizer = parse_bool(cfg.get("include_tokenizer"), True)
    include_index = parse_bool(cfg.get("include_index"), True)
    include_patterns = parse_bool(cfg.get("include_patterns"), True)
    env_inc = env_bool("QWAN_COMPILE_INCLUDE_TOKENIZER")
    if env_inc is not None:
        include_tokenizer = env_inc
    env_inc = env_bool("QWAN_COMPILE_INCLUDE_INDEX")
    if env_inc is not None:
        include_index = env_inc
    env_inc = env_bool("QWAN_COMPILE_INCLUDE_PATTERNS")
    if env_inc is not None:
        include_patterns = env_inc
    if _get(args, "no_tokenizer", False):
        include_tokenizer = False
    if _get(args, "no_index", False):
        include_index = False
    if _get(args, "no_patterns", False):
        include_patterns = False

    explicit_model = pick(
        _get(args, "model_name", None),
        env_value("QWAN_COMPILE_MODEL"),
        cfg.get("model_name"),
        None,
    )
    if explicit_model:
        model_name = sanitize_model_name(str(explicit_model))
    elif source_path is not None:
        model_name = sanitize_model_name(source_path.stem)
    else:
        model_name = "qwan-model"

    out_value = _get(args, "out", None)
    if out_value:
        out_path = Path(str(out_value)).expanduser()
        if str(out_value).endswith(("/", os.sep)) or out_path.is_dir():
            out_path = out_path / f"{model_name}.qbin"
    else:
        out_path = Path("compiled") / f"{model_name}.qbin"
    if out_path.exists() and out_path.is_dir():
        raise UsageError(f"output path is a directory: {out_path}")
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise UsageError(f"cannot create output directory {out_path.parent}: {exc}") from exc

    manifest_override: Optional[Path] = None
    manifest_value = _get(args, "manifest", None)
    if manifest_value:
        manifest_override = Path(str(manifest_value)).expanduser()
        if not manifest_override.is_file():
            raise UsageError(f"manifest file not found: {manifest_override}")

    watch = bool(_get(args, "watch", False))
    if watch and source_path is None:
        raise UsageError("--watch requires an input spec file (stdin is not watchable)")

    tui_flag = _get(args, "tui", None)
    if is_json and tui_flag is True:
        raise UsageError("--json and --tui cannot be combined")
    if is_json:
        tui_flag = False

    options = CompileOptions(
        input_spec=compact_input,
        source_path=source_path,
        output_path=out_path,
        quantization=quant,
        alignment=align,
        model_name=model_name,
        include_tokenizer=include_tokenizer,
        include_index=include_index,
        include_patterns=include_patterns,
        dataset_path=dataset_path,
        tokenizer_path=tokenizer_path,
        threads=jobs,
        verbose=verbose,
        transport=transport,
        command=command,
        endpoint=endpoint,
        timeout=timeout,
        transport_args=transport_args,
        watch=watch,
        debounce=debounce,
        poll_interval=poll_interval,
        manifest_override=manifest_override,
    )

    # Decide TUI mode: explicit flag wins; otherwise auto-enable on a TTY.
    config_tui = cfg.get("tui")
    env_no_tui = env_bool("QWAN_NO_TUI")
    if env_no_tui is None:
        env_no_tui = env_bool("QWAN_COMPILE_NO_TUI")
    auto_tui = False
    if tui_flag is None:
        out_stream = stdout_stream or sys.stdout
        err_stream = stderr_stream or sys.stderr
        auto_tui = (
            not is_json
            and not env_no_tui
            and parse_bool(config_tui, True)
            and _stream_tty(out_stream)
            and _stream_tty(err_stream)
            and _tui_available()
        )
    use_tui = bool(tui_flag) if tui_flag is not None else auto_tui
    return options, source_text, verbose, is_json, use_tui


def _stream_tty(stream: Any) -> bool:
    try:
        return bool(stream.isatty())
    except Exception:
        return False


def run_namespace(args: Any, stdout: Optional[TextIO] = None, stderr: Optional[TextIO] = None) -> int:
    """Run the compile command from a parsed argparse namespace."""

    out_stream = stdout or sys.stdout
    err_stream = stderr or sys.stderr
    is_json = bool(_get(args, "json", False))
    input_display: Optional[str] = None
    output_display: Optional[str] = None
    model_display: Optional[str] = None
    quant_display: Optional[str] = None
    align_display: Optional[int] = None

    try:
        options, source_text, verbose, is_json, use_tui = _resolve_options_and_source(
            args, out_stream, err_stream
        )
        input_display = options.input_spec
        output_display = str(options.output_path)
        model_display = options.model_name
        quant_display = options.quantization
        align_display = options.alignment
    except UsageError as exc:
        return _emit_failure(
            "USAGE_ERROR",
            str(exc),
            int(ExitCode.USAGE_ERROR),
            json_mode=is_json,
            stdout=out_stream,
            stderr=err_stream,
            input_spec=input_display,
            output=output_display,
            model_name=model_display,
            quantization=quant_display,
            alignment=align_display,
        )

    assert use_tui is not None
    if use_tui and not _tui_available():
        err_stream.write("qwan compile: warning: Textual is not installed; using non-TUI output\n")
        err_stream.flush()
        use_tui = False

    if use_tui:
        try:
            from .tui import run_tui
        except ImportError as exc:
            err_stream.write(
                f"qwan compile: warning: Textual TUI unavailable ({exc}); using non-TUI output\n"
            )
            err_stream.flush()
            use_tui = False
        else:
            session = make_watch_session(options, source_text) if options.watch else None
            return int(run_tui(options, source_text, session))

    renderer = make_renderer(
        json_mode=is_json,
        verbose=verbose,
        stdout=out_stream,
        stderr=err_stream,
        watch=options.watch,
    )
    callbacks = RunnerCallbacks(
        on_stage=renderer.stage,
        on_diagnostic=renderer.diagnostic,
        on_log=renderer.log,
    )

    def execute(iteration: int, changed: list[str], text: str) -> CompileResult:
        renderer.start(options, iteration=iteration, changed=changed)
        result = run_once(
            options,
            text,
            callbacks,
            None,
            iteration=iteration,
            changed_files=changed,
        )
        renderer.finish(result)
        return result

    if not options.watch:
        try:
            result = execute(0, [], source_text)
            renderer.close()
            return int(result.exit_code)
        except KeyboardInterrupt:
            renderer.close()
            return _emit_failure(
                "INTERRUPTED",
                "compilation interrupted",
                int(ExitCode.INTERRUPTED),
                json_mode=is_json,
                stdout=out_stream,
                stderr=err_stream,
                input_spec=options.input_spec,
                output=str(options.output_path),
                model_name=options.model_name,
                quantization=options.quantization,
                alignment=options.alignment,
            )
        except Exception as exc:  # defensive top-level guard
            renderer.close()
            return _emit_failure(
                "INTERNAL_ERROR",
                f"{type(exc).__name__}: {exc}",
                int(ExitCode.INTERNAL_ERROR),
                json_mode=is_json,
                stdout=out_stream,
                stderr=err_stream,
                input_spec=options.input_spec,
                output=str(options.output_path),
                model_name=options.model_name,
                quantization=options.quantization,
                alignment=options.alignment,
            )

    # Watch mode: initial compile, then debounced recompiles.
    session = make_watch_session(options, source_text)
    # Baseline is captured before the initial compile so edits during a build
    # trigger the next run.
    session.baseline()
    stop_event = threading.Event()
    last_result: Optional[CompileResult] = None
    iteration = 0
    try:
        last_result = execute(0, [], source_text)
        while True:
            renderer.watching()
            changes = session.wait_for_change(stop_event)
            if changes is None:
                break
            iteration += 1
            try:
                assert options.source_path is not None
                new_source = options.source_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                renderer.start(options, iteration=iteration, changed=changes)
                failure = error_result(
                    options,
                    "INPUT_READ_ERROR",
                    f"cannot read input spec {options.source_path}: {exc}",
                    iteration,
                    changes,
                )
                renderer.finish(failure)
                last_result = failure
                continue
            session.extend_paths(collect_watch_paths(options, new_source))
            last_result = execute(iteration, changes, new_source)
    except KeyboardInterrupt:
        pass
    except Exception as exc:  # defensive top-level guard
        renderer.close()
        return _emit_failure(
            "INTERNAL_ERROR",
            f"{type(exc).__name__}: {exc}",
            int(ExitCode.INTERNAL_ERROR),
            json_mode=is_json,
            stdout=out_stream,
            stderr=err_stream,
            input_spec=options.input_spec,
            output=str(options.output_path),
            model_name=options.model_name,
            quantization=options.quantization,
            alignment=options.alignment,
        )
    finally:
        stop_event.set()
        renderer.close()
    return int(last_result.exit_code) if last_result is not None else int(ExitCode.OK)


def run_from_namespace(
    args: Any,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
) -> int:
    """Integration handler compatible with parent CLI dispatchers."""

    return run_namespace(args, stdout, stderr)


def register(subparsers: Any, name: str = "compile") -> argparse.ArgumentParser:
    """Attach the ``compile`` subcommand to a parent argparse subparser group."""

    parser = subparsers.add_parser(
        name,
        help="Compile a model spec to a .qbin v2 model",
        description="Compile a QWAN model spec using the native compiler or Studio bridge.",
    )
    add_arguments(parser)
    parser.set_defaults(handler=run_from_namespace, compile_handler=run_from_namespace)
    return parser


def main(
    argv: Optional[list[str]] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
) -> int:
    """Standalone entry point for ``qwan compile``."""

    out_stream = stdout or sys.stdout
    err_stream = stderr or sys.stderr
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    want_json = "--json" in raw_argv
    parser = build_parser()
    try:
        args = parser.parse_args(raw_argv)
    except UsageError as exc:
        return _emit_failure(
            "USAGE_ERROR",
            str(exc),
            int(ExitCode.USAGE_ERROR),
            json_mode=want_json,
            stdout=out_stream,
            stderr=err_stream,
        )
    except SystemExit as exc:  # --help exits 0
        code = exc.code
        if code is None:
            return 0
        return int(code) if isinstance(code, int) else (0 if code == 0 else 2)
    return run_namespace(args, out_stream, err_stream)


# Console-script style alias.
cli_main = main

__all__ = [
    "CompileArgumentParser",
    "UsageError",
    "add_arguments",
    "build_parser",
    "cli_main",
    "main",
    "register",
    "run_from_namespace",
    "run_namespace",
]
