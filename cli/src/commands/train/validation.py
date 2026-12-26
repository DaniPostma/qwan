"""Configuration validation and dry-run planning for ``qwan train``."""

from __future__ import annotations

import math
import os
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from .config import (
    DEVICE_CHOICES,
    LOG_FORMAT_CHOICES,
    OBJECTIVE_CHOICES,
    OPTIMIZER_CHOICES,
    PRECISION_CHOICES,
    SCHEDULE_CHOICES,
    TrainConfig,
)
from .errors import Diagnostic


def _finite(value: float) -> bool:
    return isinstance(value, (int, float)) and math.isfinite(float(value))


def validate_config(
    config: TrainConfig,
    *,
    check_paths: bool = True,
    check_resume: bool = True,
) -> List[Diagnostic]:
    """Return all configuration diagnostics (errors and warnings)."""

    out: List[Diagnostic] = []

    def err(code: str, message: str, field: Optional[str] = None) -> None:
        out.append(Diagnostic("error", code, message, field=field))

    def warn(code: str, message: str, field: Optional[str] = None) -> None:
        out.append(Diagnostic("warning", code, message, field=field))

    # --- scalar ranges -------------------------------------------------
    if config.epochs < 1:
        err("VAL_EPOCHS", "epochs must be >= 1", "epochs")
    if config.batch_size < 1:
        err("VAL_BATCH", "batch-size must be >= 1", "batch_size")
    if config.grad_accum < 1:
        err("VAL_GRAD_ACCUM", "grad-accum must be >= 1", "grad_accum")
    if config.seed < 0:
        err("VAL_SEED", "seed must be >= 0", "seed")
    if config.eval_every < 0:
        err("VAL_EVAL_EVERY", "eval-every must be >= 0 (0 disables periodic evaluation)", "eval_every")
    if config.log_every < 1:
        err("VAL_LOG_EVERY", "log-every must be >= 1", "log_every")
    if config.max_seq_len < 0:
        err("VAL_MAX_SEQ", "max-seq-len must be >= 0 (0 = automatic)", "max_seq_len")
    if config.early_stop_patience < 0:
        err("VAL_EARLY_STOP", "early-stop-patience must be >= 0", "early_stop_patience")
    if config.checkpoint_every_steps < 0:
        err("VAL_CKPT_STEPS", "checkpoint-every-steps must be >= 0", "checkpoint_every_steps")
    if config.checkpoint_every_epochs < 0:
        err("VAL_CKPT_EPOCHS", "checkpoint-every-epochs must be >= 0", "checkpoint_every_epochs")

    # --- optimizer -----------------------------------------------------
    if config.optimizer not in OPTIMIZER_CHOICES:
        err("VAL_OPTIMIZER", f"optimizer must be one of {', '.join(OPTIMIZER_CHOICES)}", "optimizer")
    if not _finite(config.lr) or config.lr < 0:
        err("VAL_LR", "learning rate must be finite and >= 0", "lr")
    if not _finite(config.min_lr) or config.min_lr < 0:
        err("VAL_MIN_LR", "min-lr must be finite and >= 0", "min_lr")
    if _finite(config.lr) and _finite(config.min_lr) and config.min_lr > config.lr:
        err("VAL_MIN_LR", "min-lr must be <= lr", "min_lr")
    if not _finite(config.weight_decay) or config.weight_decay < 0:
        err("VAL_WD", "weight-decay must be finite and >= 0", "weight_decay")
    if not _finite(config.momentum) or config.momentum < 0 or config.momentum >= 1:
        err("VAL_MOMENTUM", "momentum must be in [0, 1)", "momentum")
    if config.nesterov and config.momentum <= 0:
        err("VAL_NESTEROV", "nesterov requires momentum > 0", "nesterov")
    if not _finite(config.beta1) or config.beta1 < 0 or config.beta1 >= 1:
        err("VAL_BETA1", "beta1 must be in [0, 1)", "beta1")
    if not _finite(config.beta2) or config.beta2 < 0 or config.beta2 >= 1:
        err("VAL_BETA2", "beta2 must be in [0, 1)", "beta2")
    if not _finite(config.eps) or config.eps <= 0:
        err("VAL_EPS", "eps must be finite and > 0", "eps")
    if not _finite(config.max_grad_norm) or config.max_grad_norm < 0:
        err("VAL_GRAD_NORM", "max-grad-norm must be finite and >= 0", "max_grad_norm")
    if not _finite(config.max_grad_value) or config.max_grad_value < 0:
        err("VAL_GRAD_VALUE", "max-grad-value must be finite and >= 0", "max_grad_value")

    # --- schedule ------------------------------------------------------
    if config.schedule not in SCHEDULE_CHOICES:
        err("VAL_SCHEDULE", f"schedule must be one of {', '.join(SCHEDULE_CHOICES)}", "schedule")
    if config.warmup_steps < 0:
        err("VAL_WARMUP", "warmup-steps must be >= 0", "warmup_steps")
    if config.total_steps < 1:
        err("VAL_TOTAL_STEPS", "total-steps must be >= 1", "total_steps")
    if config.decay_steps < 0:
        err("VAL_DECAY_STEPS", "decay-steps must be >= 0", "decay_steps")
    if not _finite(config.decay_rate) or config.decay_rate <= 0 or config.decay_rate > 1:
        err("VAL_DECAY_RATE", "decay-rate must be in (0, 1]", "decay_rate")
    if not _finite(config.power) or config.power <= 0:
        err("VAL_POWER", "power must be finite and > 0", "power")
    if not _finite(config.restart_period) or config.restart_period < 1:
        err("VAL_RESTART_PERIOD", "restart-period must be finite and >= 1", "restart_period")
    if not _finite(config.restart_mult) or config.restart_mult < 1:
        err("VAL_RESTART_MULT", "restart-mult must be finite and >= 1", "restart_mult")
    if not _finite(config.cycle_min_lr) or config.cycle_min_lr < 0:
        err("VAL_CYCLE_MIN_LR", "cycle-min-lr must be finite and >= 0", "cycle_min_lr")
    if (
        _finite(config.cycle_min_lr)
        and _finite(config.lr)
        and config.cycle_min_lr > config.lr
    ):
        err("VAL_CYCLE_MIN_LR", "cycle-min-lr must be <= lr", "cycle_min_lr")
    if config.schedule == "step" and config.decay_steps < 1:
        err("VAL_DECAY_STEPS", "step schedule requires decay-steps >= 1", "decay_steps")
    if config.schedule in ("linear", "cosine") and config.warmup_steps > config.total_steps:
        warn(
            "VAL_WARMUP",
            "warmup-steps exceeds total-steps; the schedule never leaves warmup",
            "warmup_steps",
        )
    if config.schedule == "constant" and config.warmup_steps > 0:
        warn("VAL_WARMUP", "warmup-steps is ignored by the constant schedule", "warmup_steps")

    # --- enums ---------------------------------------------------------
    if config.precision not in PRECISION_CHOICES:
        err("VAL_PRECISION", f"precision must be one of {', '.join(PRECISION_CHOICES)}", "precision")
    if config.device not in DEVICE_CHOICES and not config.cpu:
        err("VAL_DEVICE", f"device must be one of {', '.join(DEVICE_CHOICES)}", "device")
    if config.effective_device != "cpu":
        err("VAL_DEVICE", "only the self-based CPU runner is available", "device")
    if config.precision != "fp32" and config.effective_device == "cpu":
        warn(
            "VAL_PRECISION_CPU",
            f"precision {config.precision!r} requested on CPU; the native runner may upcast to fp32",
            "precision",
        )
    if config.log_format not in LOG_FORMAT_CHOICES:
        err("VAL_LOG_FORMAT", f"log-format must be one of {', '.join(LOG_FORMAT_CHOICES)}", "log_format")
    if config.objective not in OBJECTIVE_CHOICES:
        err("VAL_OBJECTIVE", f"objective must be one of {', '.join(OBJECTIVE_CHOICES)}", "objective")

    # --- checkpoint dir ------------------------------------------------
    if not config.checkpoint_dir or not str(config.checkpoint_dir).strip():
        err("VAL_CKPT_DIR", "checkpoint-dir must not be empty", "checkpoint_dir")
    elif check_paths:
        ckpt = Path(config.checkpoint_dir).expanduser()
        if ckpt.exists() and not ckpt.is_dir():
            err("VAL_CKPT_DIR", f"checkpoint-dir is not a directory: {ckpt}", "checkpoint_dir")

    # --- inputs --------------------------------------------------------
    if config.spec is None and config.dataset is None:
        err("VAL_INPUT", "at least one of --spec or --dataset is required", "spec")
    if config.spec is None and config.dataset is not None:
        warn("VAL_SPEC_DEFAULT", "no --spec given; the runner will use its built-in model defaults", "spec")
    if config.dataset is None and config.spec is not None:
        warn("VAL_DATASET_DEFAULT", "no --dataset given; training data must be supplied by the runner/spec", "dataset")

    if check_paths:
        if config.spec is not None:
            spec_path = Path(config.spec).expanduser()
            if not spec_path.exists():
                err("VAL_SPEC_NOT_FOUND", f"model spec not found: {spec_path}", "spec")
            elif spec_path.is_dir():
                err("VAL_SPEC_IS_DIR", f"model spec path is a directory: {spec_path}", "spec")
        if config.dataset is not None:
            ds_path = Path(config.dataset).expanduser()
            if not ds_path.exists():
                err("VAL_DATASET_NOT_FOUND", f"dataset not found: {ds_path}", "dataset")

    if check_resume and config.resume is not None:
        resume_token = str(config.resume).strip().lower()
        if resume_token not in ("latest", "auto", "true", "1", "last", "none", "null", "false", "0"):
            resume_path = Path(config.resume).expanduser()
            if not resume_path.exists():
                # Could still be a checkpoint name inside checkpoint_dir.
                candidate = Path(config.checkpoint_dir).expanduser() / config.resume
                if not candidate.exists():
                    err(
                        "VAL_RESUME_NOT_FOUND",
                        f"resume checkpoint not found: {resume_path}",
                        "resume",
                    )

    # --- option interactions ------------------------------------------
    if config.json and config.live:
        warn("VAL_JSON_LIVE", "--json disables the live renderer; progress logs go to stderr", "live")
    if config.json and config.log_format in ("human", "plain"):
        warn("VAL_JSON_FORMAT", "--json selects machine-readable result output", "json")
    return out


def validate_or_raise(config: TrainConfig, *, check_paths: bool = True, check_resume: bool = True) -> List[Diagnostic]:
    from .errors import ValidationError

    diagnostics = validate_config(config, check_paths=check_paths, check_resume=check_resume)
    errors = [d for d in diagnostics if d.is_error]
    if errors:
        raise ValidationError(
            f"{len(errors)} validation error(s): {errors[0].message}",
            diagnostics=diagnostics,
        )
    return diagnostics


@dataclass
class DryRunPlan:
    config: TrainConfig
    argv: List[str]
    executable: Optional[str]
    runner_found: bool
    checkpoint_dir: str
    checkpoint_count: int
    history_count: int
    resume_resolved: Optional[str]
    diagnostics: List[Diagnostic]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": not any(d.is_error for d in self.diagnostics),
            "dry_run": True,
            "config": self.config.to_dict(include_sources=True),
            "effective_device": self.config.effective_device,
            "argv": list(self.argv),
            "command": " ".join(shlex.quote(a) for a in self.argv),
            "executable": self.executable,
            "runner_found": self.runner_found,
            "checkpoint_dir": self.checkpoint_dir,
            "checkpoints_found": self.checkpoint_count,
            "history_entries": self.history_count,
            "resume_resolved": self.resume_resolved,
            "diagnostics": [d.to_dict() for d in self.diagnostics],
        }


def build_dry_run_plan(
    config: TrainConfig,
    diagnostics: Optional[List[Diagnostic]] = None,
    *,
    environ: Optional[Mapping[str, str]] = None,
    cwd: Optional[str] = None,
) -> DryRunPlan:
    """Build a dry-run plan without spawning a process or writing files."""

    from .checkpoints import discover_checkpoints, discover_history
    from .process import find_train_executable, runner_arguments_for

    diags = list(diagnostics if diagnostics is not None else validate_config(config))
    executable = (
        find_train_executable(config, environ=dict(environ) if environ is not None else None, cwd=cwd, autodiscover=True)
        if not any(d.is_error for d in diags)
        else None
    )
    argv = runner_arguments_for(config, executable or config.runner or "qwan-train", include_executable=True)
    ckpt_dir = Path(config.checkpoint_dir).expanduser()
    try:
        checkpoints = discover_checkpoints(ckpt_dir) if ckpt_dir.is_dir() else []
    except OSError:
        checkpoints = []
    try:
        history = discover_history(ckpt_dir) if ckpt_dir.is_dir() else []
    except OSError:
        history = []
    if executable is None and not any(d.is_error for d in diags):
        diags.append(
            Diagnostic(
                "warning",
                "RUNNER_NOT_FOUND",
                "native qwan-train executable not found on PATH; pass --runner or set QWAN_TRAIN_BIN",
                field="runner",
            )
        )
    return DryRunPlan(
        config=config,
        argv=argv,
        executable=executable,
        runner_found=executable is not None,
        checkpoint_dir=str(ckpt_dir),
        checkpoint_count=len(checkpoints),
        history_count=len(history),
        resume_resolved=config.resume,
        diagnostics=diags,
    )
