"""Deterministic demo runs for the QWAN training dashboard.

Every trace here is generated locally from a seeded mulberry32 PRNG and is
explicitly labelled ``is_demo = True`` / ``source = "demo"``. No training
process or server is implied. The three seed runs mirror the Run 1 Studio
dashboard: a completed tiny run, a live ``running`` small run, and a failed
LR-sweep run that demonstrates divergence diagnostics.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from .models import (
    CheckpointInfo,
    LogEntry,
    MetricPoint,
    MetricSeries,
    RunSummary,
    TrainConfig,
    TrainRunState,
    empty_summary,
    series_color,
)
from .util import (
    DeterministicRNG,
    clamp,
    default_series,
    gaussian,
    lr_at_step,
    make_rng,
    push_point,
    recompute_summary,
)

DEMO_EPOCH_BASE_MS = 1_764_000_000_000


def base_config(**overrides: Any) -> TrainConfig:
    config = TrainConfig()
    for key, value in overrides.items():
        if hasattr(config, key):
            setattr(config, key, value)
        else:
            config.extra[key] = value
    return config


@dataclass
class DemoRunSpec:
    id: str
    name: str
    description: str
    status: str
    config: TrainConfig
    seed: int
    at_step: int | None = None
    fail_at_step: int | None = None
    tags: list[str] = field(default_factory=list)


@dataclass
class _DemoModel:
    floor: float
    ceiling: float
    decay_step: float
    val_gap: float
    grad_base: float
    tps: float
    noise: float


def demo_model_for(config: TrainConfig) -> _DemoModel:
    is_small = "small" in config.model.lower()
    return _DemoModel(
        floor=0.31 if is_small else 0.22,
        ceiling=4.6 if is_small else 4.9,
        decay_step=max(1.0, config.total_steps * (0.22 if is_small else 0.16)),
        val_gap=0.05 if is_small else 0.08,
        grad_base=1.35 if is_small else 1.15,
        tps=18200.0 if is_small else 12400.0,
        noise=0.015,
    )


def _true_loss(model: _DemoModel, step: int, total_steps: int) -> float:
    decay = model.ceiling * math.exp(-step / model.decay_step)
    tail = 0.32 / (1.0 + step / max(1.0, total_steps * 0.18))
    return model.floor + decay + tail


def eval_point(
    config: TrainConfig,
    model: _DemoModel,
    rng: DeterministicRNG,
    step: int,
    epoch: int,
    fail_at_step: int | None = None,
) -> dict[str, float]:
    base = _true_loss(model, step, max(1, config.total_steps))
    jitter = gaussian(rng) * model.noise * (0.4 + base * 0.2)
    train = max(0.02, base + jitter)
    val = max(0.02, base + model.val_gap + gaussian(rng) * model.noise * 0.9)
    grad = max(
        0.05,
        model.grad_base * (0.35 + 1.8 * math.exp(-step / max(1.0, config.total_steps * 0.3)))
        + abs(gaussian(rng)) * 0.35,
    )
    if rng.random() < 0.045:
        grad *= 1.7 + rng.random() * 1.2
    lr = lr_at_step(config, step)
    tps = model.tps * (0.9 + rng.random() * 0.2) * (1.0 - 0.12 * (step / max(1, config.total_steps)))
    if fail_at_step is not None and step >= fail_at_step:
        over = step - fail_at_step
        if over == 0:
            train = 9.4
            val = 11.2
            grad = 68.0 + rng.random() * 12.0
        else:
            train = float("nan")
            val = float("nan")
            grad = float("nan")
    return {"train": train, "val": val, "lr": lr, "grad": grad, "tps": tps}


def evaluate_demo_at(config: TrainConfig, seed: int, step: int, fail_at_step: int | None = None) -> dict[str, float]:
    """Deterministic single-step sample used by the mock live feed."""
    model = demo_model_for(config)
    rng = make_rng((int(seed) * 2654435761 + int(step) * 40503 + 0x9E3779B9) & 0xFFFFFFFF)
    epoch = int(step / max(1, config.total_steps) * config.total_epochs)
    return eval_point(config, model, rng, step, epoch, fail_at_step)


def _make_demo_checkpoint(
    spec: DemoRunSpec,
    model: _DemoModel,
    step: int,
    kind: str,
    train_loss: float | None,
    val_loss: float | None,
    rng: DeterministicRNG,
) -> CheckpointInfo:
    config = spec.config
    epoch = int(step / max(1, config.total_steps) * config.total_epochs)
    params = 38_000_000 if "small" in config.model.lower() else 4_200_000
    precision_bytes = 4 if config.precision == "f32" else 2
    size_bytes = int(round(params * precision_bytes + 65536 + rng.random() * 8192))
    created_at = DEMO_EPOCH_BASE_MS + step * 1400
    tags = ["best-val"] if kind == "best" else (["final"] if kind == "final" else [])
    return CheckpointInfo(
        id=f"{spec.id}-ckpt-{step}",
        run_id=spec.id,
        kind=kind,
        step=step,
        epoch=epoch,
        train_loss=train_loss if train_loss is not None and math.isfinite(train_loss) else None,
        val_loss=val_loss if val_loss is not None and math.isfinite(val_loss) else None,
        learning_rate=lr_at_step(config, step),
        tokens_seen=step * config.batch_size * config.seq_len,
        size_bytes=size_bytes,
        created_at=created_at,
        path=f"runs/{spec.id}/step-{step:06d}.qbin",
        tags=tags,
    )


def generate_demo_run(spec: DemoRunSpec) -> TrainRunState:
    config = spec.config
    model = demo_model_for(config)
    rng = make_rng(spec.seed)
    series = default_series(spec.id)
    loss_train, loss_val, lr_series, grad_series, tps_series = series

    if spec.status == "completed":
        target_step = config.total_steps
    else:
        target_step = spec.at_step or 0
    stride = max(1, int(round(target_step / 140)))
    best_val = float("inf")
    best_step = 0
    started_at = DEMO_EPOCH_BASE_MS
    last_train: float | None = None
    last_val: float | None = None

    def record_at(step: int, epoch: int) -> None:
        nonlocal best_val, best_step, last_train, last_val
        sample = eval_point(config, model, rng, step, epoch)
        ts = started_at + step * 1350
        push_point(loss_train, MetricPoint(step, epoch, sample["train"], ts, "train"))
        push_point(loss_val, MetricPoint(step, epoch, sample["val"], ts, "val"))
        push_point(lr_series, MetricPoint(step, epoch, sample["lr"], ts))
        push_point(grad_series, MetricPoint(step, epoch, sample["grad"], ts))
        push_point(tps_series, MetricPoint(step, epoch, sample["tps"], ts))
        last_train = sample["train"]
        last_val = sample["val"]
        if math.isfinite(sample["val"]) and sample["val"] < best_val:
            best_val = sample["val"]
            best_step = step

    fail_step = spec.fail_at_step
    step = 0
    while step <= target_step:
        epoch = int(step / max(1, config.total_steps) * config.total_epochs)
        record_at(step, epoch)
        if fail_step is not None and step > fail_step:
            break
        step += stride
    if target_step > 0 and target_step % stride != 0:
        record_at(target_step, int(target_step / max(1, config.total_steps) * config.total_epochs))

    checkpoints: list[CheckpointInfo] = []
    ckpt_steps: list[int] = []
    if spec.status == "completed" or target_step > 0:
        ckpt_every = max(1, int(round(config.total_steps / 4)))
        s = ckpt_every
        while s < min(target_step, config.total_steps):
            ckpt_steps.append(s)
            s += ckpt_every
        if best_step > 0 and best_step < target_step and best_step not in ckpt_steps:
            if best_step % max(1, int(round(ckpt_every / 4))) == 0:
                ckpt_steps.append(best_step)
        if spec.status in ("completed", "stopped"):
            ckpt_steps.append(config.total_steps)
        elif target_step > 0:
            ckpt_steps.append(target_step)
    for s in sorted(set(ckpt_steps)):
        sample = eval_point(
            config,
            model,
            make_rng(spec.seed + s),
            s,
            int(s / max(1, config.total_steps) * config.total_epochs),
            fail_at_step=spec.fail_at_step,
        )
        kind = "final" if s == config.total_steps else ("best" if s == best_step else "epoch")
        cp = _make_demo_checkpoint(
            spec,
            model,
            s,
            kind,
            sample["train"],
            sample["val"],
            make_rng(spec.seed + s * 7),
        )
        checkpoints.append(cp)

    # Keep most recent checkpoints, best and final for a readable table.
    unique: list[CheckpointInfo] = []
    seen_steps: set[int] = set()
    for cp in checkpoints:
        if cp.step not in seen_steps:
            seen_steps.add(cp.step)
            unique.append(cp)
    unique.sort(key=lambda c: c.step)
    keep_ids: set[str] = set()
    for cp in unique:
        if cp.kind != "epoch":
            keep_ids.add(cp.id)
    for cp in unique[-6:]:
        keep_ids.add(cp.id)
    final_checkpoints = [cp for cp in unique if cp.id in keep_ids]

    failed = spec.status == "failed"
    error = None
    if failed:
        fail_step_actual = fail_step if fail_step is not None else target_step
        error = (
            f"Gradient overflow at step {fail_step_actual} "
            "(grad_norm > 68, loss became NaN). Try lowering LR or enabling gradient clipping."
        )

    run = TrainRunState(
        id=spec.id,
        name=spec.name,
        description=spec.description,
        status=spec.status,
        config=config,
        summary=RunSummary(
            current_step=target_step,
            total_steps=config.total_steps,
            epoch=int(target_step / max(1, config.total_steps) * config.total_epochs),
            total_epochs=config.total_epochs,
            loss=last_train if last_train is not None and math.isfinite(last_train) else None,
            best_loss=best_val if math.isfinite(best_val) else None,
            best_step=best_step or None,
            learning_rate=lr_at_step(config, target_step),
            grad_norm=None,
            tokens_per_sec=model.tps,
            tokens_seen=target_step * config.batch_size * config.seq_len,
            elapsed_ms=target_step * 1350,
            eta_ms=0 if spec.status == "completed" else ((config.total_steps - target_step) * 1350 if spec.status == "running" else None),
            progress=clamp(target_step / max(1, config.total_steps) * 100.0, 0.0, 100.0),
        ),
        series=series,
        checkpoints=final_checkpoints,
        selected_checkpoint_id=final_checkpoints[-1].id if final_checkpoints else None,
        compare_checkpoint_ids=[],
        started_at=started_at,
        updated_at=started_at + target_step * 1350,
        error=error,
        is_demo=True,
        source="demo",
        sparkline=[p.value for p in loss_train.points[-24:]],
    )
    recompute_summary(run)
    if grad_series.points:
        last_grad = grad_series.points[-1].value
        run.summary.grad_norm = last_grad if math.isfinite(last_grad) else None
    run.summary.tokens_per_sec = model.tps
    run.logs = _demo_logs(spec, target_step)
    return run


def _demo_logs(spec: DemoRunSpec, target_step: int) -> list[LogEntry]:
    base_ts = DEMO_EPOCH_BASE_MS
    logs = [
        LogEntry(base_ts, "info", f"run {spec.id} initialised: model={spec.config.model} dataset={spec.config.dataset}", spec.id, 0, 0, "demo"),
        LogEntry(
            base_ts + 1200,
            "info",
            f"optimizer={spec.config.optimizer} lr={spec.config.learning_rate:.1e} batch={spec.config.batch_size}x{spec.config.seq_len} precision={spec.config.precision}",
            spec.id,
            0,
            0,
            "demo",
        ),
    ]
    if spec.status == "failed":
        fail_step = spec.fail_at_step if spec.fail_at_step is not None else target_step
        logs.append(
            LogEntry(
                base_ts + fail_step * 1350,
                "error",
                f"[DEMO DATA] step {fail_step}: gradient overflow detected (grad_norm 68.0+), loss diverged to NaN",
                spec.id,
                fail_step,
                int(fail_step / max(1, spec.config.total_steps) * spec.config.total_epochs),
                "demo",
            )
        )
    elif spec.status == "completed":
        logs.append(
            LogEntry(
                base_ts + target_step * 1350,
                "info",
                f"[DEMO DATA] training completed at step {target_step}; final checkpoint saved",
                spec.id,
                target_step,
                spec.config.total_epochs,
                "demo",
            )
        )
    else:
        logs.append(
            LogEntry(
                base_ts + target_step * 1350,
                "info",
                f"[DEMO DATA] live demo simulation at step {target_step} / {spec.config.total_steps}",
                spec.id,
                target_step,
                int(target_step / max(1, spec.config.total_steps) * spec.config.total_epochs),
                "demo",
            )
        )
    return logs


def default_demo_specs() -> list[DemoRunSpec]:
    tiny_config = base_config(
        model="qwan-tiny",
        learning_rate=3e-3,
        total_steps=1200,
        total_epochs=4,
        warmup_steps=80,
        batch_size=32,
        seq_len=512,
    )
    small_config = base_config(
        model="qwan-small",
        dataset="qwan-corpus-v2 + synth-qa",
        learning_rate=1.8e-3,
        total_steps=2400,
        total_epochs=6,
        warmup_steps=160,
        batch_size=48,
        seq_len=1024,
        precision="bf16",
        seed=4242,
    )
    sweep_config = base_config(
        model="qwan-tiny",
        learning_rate=1.2e-2,
        total_steps=900,
        total_epochs=3,
        warmup_steps=40,
        batch_size=32,
        seq_len=512,
        seed=9001,
    )
    return [
        DemoRunSpec(
            id="demo-tiny-001",
            name="qwan-tiny \u00b7 ternary-lm",
            description="Demo trace \u2014 ternary-weight tiny LM, cosine LR, 4 epochs.",
            status="completed",
            config=tiny_config,
            seed=1337,
        ),
        DemoRunSpec(
            id="demo-small-002",
            name="qwan-small \u00b7 dense-bf16",
            description="Demo trace \u2014 38M dense baseline with bf16 activations (live simulation).",
            status="running",
            config=small_config,
            seed=4242,
            at_step=760,
        ),
        DemoRunSpec(
            id="demo-sweep-003",
            name="qwan-tiny \u00b7 lr-sweep-1.2e-2",
            description="Demo trace \u2014 intentionally high LR to showcase divergence diagnostics.",
            status="failed",
            config=sweep_config,
            seed=9001,
            at_step=340,
            fail_at_step=330,
        ),
    ]


def default_demo_runs() -> list[TrainRunState]:
    return [generate_demo_run(spec) for spec in default_demo_specs()]


def make_live_demo_run(index: int) -> TrainRunState:
    """Create a fresh deterministic running demo run for the app's New-run action."""
    seed = 7000 + index * 131
    config = base_config(
        model="qwan-tiny" if index % 2 == 0 else "qwan-small",
        learning_rate=2.4e-3 if index % 2 == 0 else 1.5e-3,
        total_steps=1200 if index % 2 == 0 else 1800,
        total_epochs=4 if index % 2 == 0 else 5,
        warmup_steps=80,
        batch_size=32 if index % 2 == 0 else 48,
        seq_len=512 if index % 2 == 0 else 1024,
        seed=seed,
    )
    spec = DemoRunSpec(
        id=f"demo-run-{index:03d}",
        name=f"{config.model} \u00b7 demo-live-{index:03d}",
        description="Demo trace \u2014 created from the dashboard New demo run action.",
        status="running",
        config=config,
        seed=seed,
        at_step=0,
    )
    run = generate_demo_run(spec)
    run.summary.current_step = 0
    run.summary.progress = 0.0
    run.summary.epoch = 0
    run.summary.loss = None
    run.summary.best_loss = None
    run.summary.best_step = None
    run.summary.grad_norm = None
    run.summary.tokens_seen = 0
    run.summary.elapsed_ms = 0
    run.summary.eta_ms = None
    run.summary.learning_rate = lr_at_step(config, 0)
    run.checkpoints = []
    run.selected_checkpoint_id = None
    run.sparkline = []
    run.logs = [
        LogEntry(DEMO_EPOCH_BASE_MS, "info", f"[DEMO DATA] run {spec.id} created; press Pause/Stop to control the simulation", spec.id, 0, 0, "demo")
    ]
    return run
