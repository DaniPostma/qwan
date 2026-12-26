"""Compile orchestration: pipeline stage tracking, result assembly, watch logic."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from .diagnostics import dedupe_diagnostics, merge_diagnostics, parse_json_diagnostics
from .manifest import load_sidecar_manifest, normalize_manifest
from .models import (
    STAGE_LABELS,
    STAGE_ORDER,
    CancelToken,
    CompileOptions,
    CompileResult,
    Diagnostic,
    ExitCode,
    LogEntry,
    Stage,
    StageState,
    StageUpdate,
    TransportCallbacks,
    stage_index,
    normalize_stage,
)
from .transport import (
    CommandTransport,
    HttpTransport,
    TransportCancelled,
    TransportError,
    TransportTimeoutError,
    TransportUnavailableError,
    select_transport,
)


@dataclass
class RunnerCallbacks:
    on_stage: Callable[[StageUpdate], None] = lambda update: None
    on_diagnostic: Callable[[Diagnostic], None] = lambda diag: None
    on_log: Callable[[LogEntry], None] = lambda log: None


def _safe_call(fn: Callable[[Any], None], value: Any) -> None:
    try:
        fn(value)
    except Exception:
        pass


class StageTracker:
    """Tracks the six canonical compile stages and emits transition updates."""

    def __init__(self, on_update: Callable[[StageUpdate], None]) -> None:
        self._on_update = on_update
        self.states: dict[Stage, StageState] = {s: StageState.PENDING for s in STAGE_ORDER}
        self.fractions: dict[Stage, float] = {s: 0.0 for s in STAGE_ORDER}
        self.messages: dict[Stage, str] = {s: "" for s in STAGE_ORDER}
        self.raw_stages: dict[Stage, str] = {s: "" for s in STAGE_ORDER}
        self.current: Optional[Stage] = None
        self._last_emitted: dict[Stage, tuple[StageState, float, str]] = {}

    def _overall(self) -> float:
        total = 0.0
        for stage in STAGE_ORDER:
            state = self.states[stage]
            if state in (StageState.DONE, StageState.SKIPPED):
                total += 1.0
            elif state in (StageState.ACTIVE, StageState.ERROR, StageState.CANCELLED):
                total += self.fractions[stage]
        return max(0.0, min(1.0, total / len(STAGE_ORDER)))

    def _emit(self, stage: Stage, state: Optional[StageState] = None, fraction: Optional[float] = None, message: Optional[str] = None, raw: Optional[str] = None, force: bool = False) -> None:
        state = state if state is not None else self.states[stage]
        fraction = fraction if fraction is not None else self.fractions[stage]
        message = message if message is not None else self.messages[stage]
        raw = raw if raw is not None else self.raw_stages[stage]
        self.states[stage] = state
        self.fractions[stage] = max(0.0, min(1.0, fraction))
        self.messages[stage] = message
        if raw:
            self.raw_stages[stage] = raw
        signature = (state, round(self.fractions[stage], 4), message)
        if not force and self._last_emitted.get(stage) == signature:
            return
        self._last_emitted[stage] = signature
        update = StageUpdate(
            stage=stage,
            state=state,
            fraction=self.fractions[stage],
            overall=self._overall(),
            message=message,
            raw_stage=self.raw_stages[stage],
        )
        _safe_call(self._on_update, update)

    def begin(self) -> None:
        self._emit(Stage.PARSE, StageState.ACTIVE, 0.0, "starting compile", "parse", force=True)

    def _complete_before(self, target_index: int) -> None:
        for idx in range(target_index):
            stage = STAGE_ORDER[idx]
            if self.states[stage] == StageState.PENDING:
                self._emit(stage, StageState.SKIPPED, 1.0, "skipped")
            elif self.states[stage] == StageState.ACTIVE:
                self._emit(stage, StageState.DONE, 1.0, self.messages[stage] or "done")

    def progress(self, raw_stage: str, fraction: float, message: str = "") -> None:
        stage = normalize_stage(raw_stage)
        if stage is None:
            return
        idx = stage_index(stage)
        self._complete_before(idx)
        raw_lower = (raw_stage or "").strip().lower()
        is_terminal = raw_lower in ("done", "complete", "completed")
        if self.current is not None and self.current != stage:
            prev_index = stage_index(self.current)
            if prev_index < idx:
                # Earlier stages already completed by _complete_before if pending/active.
                pass
            elif prev_index == idx:
                pass
            else:
                # Non-monotonic update (e.g. retry/progress detail for an earlier
                # stage): keep completed stages done, but do not regress them.
                if self.states[stage] in (StageState.DONE, StageState.SKIPPED):
                    return
        self.current = stage
        if is_terminal:
            self._mark_all_done(message or "complete")
            return
        stage_fraction = max(0.0, min(1.0, float(fraction)))
        state = StageState.DONE if stage_fraction >= 1.0 else StageState.ACTIVE
        # Do not regress a completed or skipped stage back to active.
        if self.states[stage] in (StageState.DONE, StageState.SKIPPED):
            return
        if self.states[stage] == StageState.ACTIVE:
            stage_fraction = max(stage_fraction, self.fractions[stage])
            state = StageState.DONE if stage_fraction >= 1.0 else StageState.ACTIVE
        self._emit(stage, state, stage_fraction, message, raw_stage)

    def _mark_all_done(self, message: str = "done") -> None:
        self.current = None
        for stage in STAGE_ORDER:
            if self.states[stage] == StageState.ACTIVE or self.states[stage] == StageState.PENDING:
                msg = message if stage == Stage.EMIT else self.messages[stage]
                self._emit(stage, StageState.DONE, 1.0, msg)

    def complete(self) -> None:
        self._complete_before(len(STAGE_ORDER))
        for stage in STAGE_ORDER:
            if self.states[stage] in (StageState.ACTIVE, StageState.PENDING):
                self._emit(stage, StageState.DONE, 1.0, self.messages[stage] or "done")
        self.current = None

    def fail(self, message: str = "failed") -> None:
        target = self.current
        if target is None or self.states[target] in (StageState.DONE, StageState.SKIPPED):
            target = None
            for stage in STAGE_ORDER:
                if self.states[stage] in (StageState.PENDING, StageState.ACTIVE):
                    target = stage
                    break
        if target is None:
            target = Stage.EMIT
        self._emit(target, StageState.ERROR, self.fractions.get(target, 0.0), message or "failed")
        remaining = False
        for stage in STAGE_ORDER:
            if stage == target:
                remaining = True
                continue
            if remaining and self.states[stage] in (StageState.PENDING, StageState.ACTIVE):
                self._emit(stage, StageState.SKIPPED, 0.0, "skipped")
        self.current = None

    def cancel(self) -> None:
        target = self.current
        if target is None:
            for stage in STAGE_ORDER:
                if self.states[stage] == StageState.ACTIVE:
                    target = stage
                    break
        if target is None:
            target = Stage.PARSE if self.states[Stage.PARSE] == StageState.PENDING else Stage.EMIT
        self._emit(target, StageState.CANCELLED, self.fractions.get(target, 0.0), "cancelled")
        remaining = False
        for stage in STAGE_ORDER:
            if stage == target:
                remaining = True
                continue
            if remaining and self.states[stage] in (StageState.PENDING, StageState.ACTIVE):
                self._emit(stage, StageState.SKIPPED, 0.0, "cancelled")
        self.current = None


def _base_result(options: CompileOptions, start: float, iteration: int, changed: list[str]) -> CompileResult:
    return CompileResult(
        ok=False,
        exit_code=int(ExitCode.COMPILE_ERROR),
        input_spec=str(options.source_path) if options.source_path is not None else options.input_spec,
        output_path=str(options.output_path),
        model_name=options.model_name,
        quantization=options.quantization,
        alignment=options.alignment,
        duration_ms=(time.monotonic() - start) * 1000.0,
        watch_iteration=iteration,
        changed_files=list(changed),
    )


def error_result(
    options: CompileOptions,
    code: str,
    message: str,
    iteration: int = 0,
    changed: Optional[list[str]] = None,
    *,
    exit_code: int = int(ExitCode.COMPILE_ERROR),
    severity: str = "error",
) -> CompileResult:
    """Build a failed :class:`CompileResult` without invoking a transport."""

    result = _base_result(options, time.monotonic(), iteration, list(changed or []))
    result.duration_ms = 0.0
    result.exit_code = int(exit_code)
    result.error = {"code": code, "message": message}
    result.diagnostics = [
        Diagnostic(severity=severity, code=code, message=message)
    ]
    return result


def _emit_synthetic_diag(callbacks: RunnerCallbacks, diags: list[Diagnostic], diag: Diagnostic) -> None:
    diags.append(diag)
    _safe_call(callbacks.on_diagnostic, diag)


def run_once(
    options: CompileOptions,
    source_text: str,
    callbacks: Optional[RunnerCallbacks] = None,
    cancel_token: Optional[CancelToken] = None,
    *,
    iteration: int = 0,
    changed_files: Optional[list[str]] = None,
    transport_override: Any = None,
) -> CompileResult:
    """Run one compile invocation and return a normalized result.

    Compiler diagnostics never raise; transport failures are converted into a
    failed :class:`CompileResult` with the appropriate exit code.
    """

    callbacks = callbacks or RunnerCallbacks()
    changed = list(changed_files or [])
    start = time.monotonic()
    tracker = StageTracker(callbacks.on_stage)
    result = _base_result(options, start, iteration, changed)
    tracker.begin()

    transport = transport_override
    if transport is None:
        try:
            transport = select_transport(options)
        except TransportUnavailableError as exc:
            diag = Diagnostic(severity="error", code=exc.code, message=exc.message)
            _emit_synthetic_diag(callbacks, result.diagnostics, diag)
            result.exit_code = int(ExitCode.TRANSPORT_ERROR)
            result.error = {"code": exc.code, "message": exc.message}
            result.duration_ms = (time.monotonic() - start) * 1000.0
            tracker.fail(exc.message)
            return result

    transport_callbacks = TransportCallbacks(
        on_progress=lambda raw, fraction, message: tracker.progress(raw, fraction, message),
        on_diagnostic=lambda diag: _safe_call(callbacks.on_diagnostic, diag),
        on_log=lambda entry: _safe_call(callbacks.on_log, entry),
    )

    try:
        outcome = transport.run(options, source_text, transport_callbacks, cancel_token)
    except TransportCancelled as exc:
        diag = Diagnostic(severity="info", code=exc.code, message=exc.message)
        _emit_synthetic_diag(callbacks, result.diagnostics, diag)
        result.exit_code = int(ExitCode.CANCELLED)
        result.error = {"code": exc.code, "message": exc.message}
        result.duration_ms = (time.monotonic() - start) * 1000.0
        tracker.cancel()
        return result
    except TransportTimeoutError as exc:
        diag = Diagnostic(severity="error", code=exc.code, message=exc.message)
        _emit_synthetic_diag(callbacks, result.diagnostics, diag)
        result.exit_code = int(ExitCode.TRANSPORT_ERROR)
        result.error = {"code": exc.code, "message": exc.message}
        result.duration_ms = (time.monotonic() - start) * 1000.0
        tracker.fail(exc.message)
        return result
    except TransportUnavailableError as exc:
        diag = Diagnostic(severity="error", code=exc.code, message=exc.message)
        _emit_synthetic_diag(callbacks, result.diagnostics, diag)
        result.exit_code = int(ExitCode.TRANSPORT_ERROR)
        result.error = {"code": exc.code, "message": exc.message}
        result.duration_ms = (time.monotonic() - start) * 1000.0
        tracker.fail(exc.message)
        return result
    except TransportError as exc:
        diag = Diagnostic(severity="error", code=exc.code, message=exc.message)
        _emit_synthetic_diag(callbacks, result.diagnostics, diag)
        result.exit_code = int(exc.exit_code)
        result.error = {"code": exc.code, "message": exc.message}
        result.duration_ms = (time.monotonic() - start) * 1000.0
        tracker.fail(exc.message)
        return result
    except OSError as exc:
        diag = Diagnostic(severity="error", code="TRANSPORT_ERROR", message=str(exc))
        _emit_synthetic_diag(callbacks, result.diagnostics, diag)
        result.exit_code = int(ExitCode.TRANSPORT_ERROR)
        result.error = {"code": "TRANSPORT_ERROR", "message": str(exc)}
        result.duration_ms = (time.monotonic() - start) * 1000.0
        tracker.fail(str(exc))
        return result
    except Exception as exc:  # Defensive: a broken transport must not crash the CLI.
        diag = Diagnostic(severity="error", code="INTERNAL_ERROR", message=f"{type(exc).__name__}: {exc}")
        _emit_synthetic_diag(callbacks, result.diagnostics, diag)
        result.exit_code = int(ExitCode.INTERNAL_ERROR)
        result.error = {"code": "INTERNAL_ERROR", "message": str(exc)}
        result.duration_ms = (time.monotonic() - start) * 1000.0
        tracker.fail(str(exc))
        return result

    # Merge diagnostics: callback already saw them live; the final list is
    # authoritative for JSON/plain output and deduplicated.
    all_diags = merge_diagnostics(result.diagnostics, outcome.diagnostics)
    # Emit any diagnostic that only arrived on the outcome (e.g. synthesized).
    seen_keys = {d.key() for d in result.diagnostics}
    for diag in outcome.diagnostics:
        if diag.key() not in seen_keys:
            _safe_call(callbacks.on_diagnostic, diag)
            seen_keys.add(diag.key())
    result.diagnostics = dedupe_diagnostics(all_diags)
    result.logs = [
        entry
        for entry in outcome.logs
        if options.verbose >= 2 or entry.level != "debug"
    ]

    if outcome.canceled or (cancel_token is not None and cancel_token.is_cancelled()):
        result.ok = False
        result.exit_code = int(ExitCode.CANCELLED)
        result.error = {"code": "COMPILE_CANCELLED", "message": cancel_token.reason if cancel_token and cancel_token.reason else "compilation cancelled"}
        if not any(d.code == "COMPILE_CANCELLED" for d in result.diagnostics):
            _emit_synthetic_diag(
                callbacks,
                result.diagnostics,
                Diagnostic(severity="info", code="COMPILE_CANCELLED", message="compilation cancelled"),
            )
        result.duration_ms = (time.monotonic() - start) * 1000.0
        tracker.cancel()
        return result

    raw_result = outcome.result if isinstance(outcome.result, dict) else {}
    result.backend = outcome.backend or str(raw_result.get("backend", "") or "")
    result.preview = bool(raw_result.get("preview", False))

    if not outcome.success:
        error_diags = [d for d in result.diagnostics if d.severity == "error"]
        if not error_diags:
            code = outcome.error_code or "COMPILE_FAILED"
            message = outcome.error_message or "compilation failed"
            _emit_synthetic_diag(callbacks, result.diagnostics, Diagnostic(severity="error", code=code, message=message))
            error_diags = [d for d in result.diagnostics if d.severity == "error"]
        error_code = outcome.error_code or (error_diags[0].code if error_diags else "COMPILE_FAILED") or "COMPILE_FAILED"
        error_message = outcome.error_message or (error_diags[0].message if error_diags else "compilation failed")
        result.ok = False
        result.exit_code = int(ExitCode.COMPILE_ERROR)
        result.error = {"code": error_code, "message": error_message}
        result.duration_ms = (time.monotonic() - start) * 1000.0
        tracker.fail(error_message)
        return result

    # Success path: normalize manifest, sections, checksums and output details.
    output_path = Path(str(raw_result.get("outputPath") or options.output_path))
    if not output_path.is_absolute():
        output_path = (Path.cwd() / output_path).resolve() if (Path.cwd() / output_path).exists() else output_path
    sidecar, sidecar_error = load_sidecar_manifest(Path(options.output_path), options.manifest_override)
    if sidecar is None and str(raw_result.get("outputPath", "")) not in ("", str(options.output_path)):
        sidecar, sidecar_error = load_sidecar_manifest(output_path, options.manifest_override)
    if sidecar_error:
        _emit_synthetic_diag(
            callbacks,
            result.diagnostics,
            Diagnostic(severity="warning", code="MANIFEST_WARNING", message=sidecar_error),
        )
    manifest, sections, checksums, _ = normalize_manifest(
        raw_result, options, Path(options.output_path), sidecar=sidecar
    )

    result.ok = True
    result.exit_code = int(ExitCode.OK)
    result.error = None
    result.output_path = str(raw_result.get("outputPath") or options.output_path)
    result.manifest = manifest
    result.sections = sections
    result.checksums = checksums
    size_value = raw_result.get("size")
    if size_value is None and manifest is not None:
        size_value = manifest.get("fileSize")
    if size_value is None:
        candidate = Path(options.output_path)
        if candidate.is_file():
            size_value = candidate.stat().st_size
    try:
        result.size = int(size_value) if size_value is not None else None
    except (TypeError, ValueError):
        result.size = None
    result.build_id = (
        raw_result.get("build_id")
        or raw_result.get("buildId")
        or (manifest.get("buildId") if isinstance(manifest, dict) else None)
    )
    result.duration_ms = (time.monotonic() - start) * 1000.0
    tracker.complete()
    # Keep diagnostics unique after the warning injection above.
    result.diagnostics = dedupe_diagnostics(result.diagnostics)
    return result


def compile_result_ok(result: CompileResult) -> bool:
    return bool(result.ok)
