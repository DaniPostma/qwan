"""Training configuration model, layered merging, and qwan.toml/env loading.

Precedence (lowest to highest):

    defaults  <  qwan.toml [train]  <  QWAN_TRAIN_* env vars  <  CLI flags

``TrainConfig`` is deliberately a plain dataclass of JSON-serialisable scalars
so it can be passed to the A18 TUI, written to ``history.jsonl``, or rendered
in dry-run output without custom encoders.
"""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, MutableMapping, Optional, Sequence, Tuple

from .errors import ConfigError, Diagnostic

try:  # Python 3.11+
    import tomllib as _tomllib  # type: ignore[import-not-found]
except Exception:  # pragma: no cover - exercised on Python 3.10 only
    _tomllib = None  # type: ignore[assignment]


OPTIMIZER_CHOICES = ("sgd", "adam", "adamw")
SCHEDULE_CHOICES = (
    "constant",
    "linear",
    "cosine",
    "cosine_warm_restarts",
    "step",
    "inverse_sqrt",
)
PRECISION_CHOICES = ("fp32", "fp16", "bf16")
DEVICE_CHOICES = ("cpu", "auto")
LOG_FORMAT_CHOICES = ("human", "plain", "json", "jsonl")
OBJECTIVE_CHOICES = ("causal", "mlm")

OPTIMIZER_ALIASES = {
    "sgd": "sgd",
    "adam": "adam",
    "adamw": "adamw",
    "adam_w": "adamw",
    "adam-w": "adamw",
}
SCHEDULE_ALIASES = {
    "constant": "constant",
    "const": "constant",
    "none": "constant",
    "linear": "linear",
    "linear_warmup_decay": "linear",
    "linear-warmup-decay": "linear",
    "warmup_decay": "linear",
    "cosine": "cosine",
    "cosine_warm_restarts": "cosine_warm_restarts",
    "cosine-warm-restarts": "cosine_warm_restarts",
    "cosine_restarts": "cosine_warm_restarts",
    "warm_restarts": "cosine_warm_restarts",
    "step": "step",
    "step_decay": "step",
    "step-decay": "step",
    "inverse_sqrt": "inverse_sqrt",
    "inverse-sqrt": "inverse_sqrt",
    "inverse_sqrt_decay": "inverse_sqrt",
    "inv_sqrt": "inverse_sqrt",
}
PRECISION_ALIASES = {
    "fp32": "fp32",
    "float32": "fp32",
    "f32": "fp32",
    "full": "fp32",
    "fp16": "fp16",
    "float16": "fp16",
    "f16": "fp16",
    "half": "fp16",
    "bf16": "bf16",
    "bfloat16": "bf16",
}
LOG_FORMAT_ALIASES = {
    "human": "human",
    "pretty": "human",
    "rich": "human",
    "plain": "plain",
    "text": "plain",
    "json": "json",
    "jsonl": "jsonl",
    "ndjson": "jsonl",
    "json-lines": "jsonl",
}
OBJECTIVE_ALIASES = {
    "causal": "causal",
    "causal_lm": "causal",
    "causal-lm": "causal",
    "autoregressive": "causal",
    "mlm": "mlm",
    "masked": "mlm",
    "masked_lm": "mlm",
    "masked-lm": "mlm",
}
DEVICE_ALIASES = {
    "cpu": "cpu",
    "auto": "auto",
    "default": "auto",
    "host": "cpu",
}

# Field aliases accepted in qwan.toml [train] and environment variables.
KEY_ALIASES = {
    "model": "spec",
    "model_spec": "spec",
    "data": "dataset",
    "data_dir": "dataset",
    "dataset_dir": "dataset",
    "epoch": "epochs",
    "max_epochs": "epochs",
    "batch": "batch_size",
    "bs": "batch_size",
    "learning_rate": "lr",
    "base_lr": "lr",
    "min_learning_rate": "min_lr",
    "opt": "optimizer",
    "optimizer_type": "optimizer",
    "scheduler": "schedule",
    "lr_schedule": "schedule",
    "schedule_type": "schedule",
    "checkpoint_directory": "checkpoint_dir",
    "checkpoint_path": "checkpoint_dir",
    "ckpt_dir": "checkpoint_dir",
    "resume_from": "resume",
    "checkpoint": "resume",
    "random_seed": "seed",
    "dtype": "precision",
    "accum_steps": "grad_accum",
    "gradient_accumulation": "grad_accum",
    "grad_accum_steps": "grad_accum",
    "gradient_accumulation_steps": "grad_accum",
    "eval_interval": "eval_every",
    "format": "log_format",
    "logs_format": "log_format",
    "json_output": "json",
    "tui": "use_tui_placeholder",
    "no_tui": "no_tui",
    "live_ui": "live",
    "dry_run": "dry_run",
    "run_metadata": "keep_history",
    "seq_len": "max_seq_len",
    "max_seq_length": "max_seq_len",
    "wd": "weight_decay",
    "decouple_weight_decay": "decouple_weight_decay",
    "grad_clip": "max_grad_norm",
    "clip_grad_norm": "max_grad_norm",
    "clip_grad_value": "max_grad_value",
}

SECRET_FREE_ENV_PREFIX = "QWAN_TRAIN_"


@dataclass
class TrainConfig:
    """Normalised configuration for one training run."""

    spec: Optional[str] = None
    dataset: Optional[str] = None
    epochs: int = 1
    batch_size: int = 8
    lr: float = 3.0e-4
    min_lr: float = 0.0
    optimizer: str = "adamw"
    weight_decay: float = 0.0
    momentum: float = 0.9
    nesterov: bool = False
    beta1: float = 0.9
    beta2: float = 0.999
    eps: float = 1.0e-8
    max_grad_norm: float = 0.0
    max_grad_value: float = 0.0
    schedule: str = "constant"
    warmup_steps: int = 0
    total_steps: int = 1000
    decay_steps: int = 0
    decay_rate: float = 0.5
    power: float = 0.5
    restart_period: float = 100.0
    restart_mult: float = 2.0
    cycle_min_lr: float = 0.0
    checkpoint_dir: str = "checkpoints"
    resume: Optional[str] = None
    seed: int = 0
    precision: str = "fp32"
    device: str = "cpu"
    cpu: bool = False
    grad_accum: int = 1
    eval_every: int = 1
    log_format: str = "human"
    json: bool = False
    no_tui: bool = False
    live: bool = False
    dry_run: bool = False
    log_every: int = 1
    max_seq_len: int = 0
    objective: str = "causal"
    shuffle: bool = True
    drop_last: bool = False
    early_stop_patience: int = 0
    keep_history: bool = True
    checkpoint_every_steps: int = 0
    checkpoint_every_epochs: int = 0
    runner: Optional[str] = None
    config_file: Optional[str] = None
    config_sources: Dict[str, str] = field(default_factory=dict, repr=False)
    warnings: List[str] = field(default_factory=list, repr=False)

    # ------------------------------------------------------------------
    # Derived helpers
    # ------------------------------------------------------------------
    @property
    def effective_device(self) -> str:
        if self.cpu:
            return "cpu"
        device = (self.device or "cpu").strip().lower()
        if device in ("cpu", "auto", "default", "host", ""):
            return "cpu"
        return device

    @property
    def checkpoint_path(self) -> Path:
        return Path(self.checkpoint_dir).expanduser()

    def to_dict(self, *, include_sources: bool = False) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for f in fields(self):
            if f.name in ("config_sources", "warnings"):
                continue
            value = getattr(self, f.name)
            out[f.name] = value
        if include_sources:
            out["config_sources"] = dict(self.config_sources)
            if self.warnings:
                out["warnings"] = list(self.warnings)
        return out

    def copy(self) -> "TrainConfig":
        data = self.to_dict(include_sources=True)
        data["warnings"] = list(self.warnings)
        return TrainConfig(**data)

    def runner_arguments(self) -> List[str]:
        """Build the canonical argv tail passed to the native ``qwan-train``.

        Flags are emitted deterministically (sorted by name) and only include
        non-default/meaningful options except for the core configuration which
        is always explicit so the native runner never has to guess defaults.
        The contract is documented in docs/swarm/A17-report.md.
        """

        args: List[str] = []

        def add(flag: str, value: Any) -> None:
            if value is None:
                return
            if isinstance(value, bool):
                if value:
                    args.append(flag)
                return
            args.extend([flag, str(value)])

        add("--spec", self.spec)
        add("--dataset", self.dataset)
        add("--epochs", self.epochs)
        add("--batch-size", self.batch_size)
        add("--lr", _format_float(self.lr))
        add("--min-lr", _format_float(self.min_lr))
        add("--optimizer", self.optimizer)
        add("--weight-decay", _format_float(self.weight_decay))
        if self.optimizer == "sgd":
            add("--momentum", _format_float(self.momentum))
            add("--nesterov", self.nesterov)
        if self.optimizer in ("adam", "adamw"):
            add("--beta1", _format_float(self.beta1))
            add("--beta2", _format_float(self.beta2))
            add("--eps", _format_float(self.eps))
        add("--max-grad-norm", _format_float(self.max_grad_norm))
        add("--max-grad-value", _format_float(self.max_grad_value))
        add("--schedule", self.schedule)
        add("--warmup-steps", self.warmup_steps)
        add("--total-steps", self.total_steps)
        if self.schedule == "step":
            add("--decay-steps", self.decay_steps)
            add("--decay-rate", _format_float(self.decay_rate))
        if self.schedule == "inverse_sqrt":
            add("--power", _format_float(self.power))
        if self.schedule == "cosine_warm_restarts":
            add("--restart-period", _format_float(self.restart_period))
            add("--restart-mult", _format_float(self.restart_mult))
            add("--cycle-min-lr", _format_float(self.cycle_min_lr))
        add("--checkpoint-dir", self.checkpoint_dir)
        add("--resume", self.resume)
        add("--seed", self.seed)
        add("--precision", self.precision)
        add("--device", self.effective_device)
        if self.cpu:
            args.append("--cpu")
        add("--grad-accum", self.grad_accum)
        add("--eval-every", self.eval_every)
        add("--log-format", self.log_format if self.log_format in ("plain", "jsonl") else "human")
        add("--log-every", self.log_every)
        add("--max-seq-len", self.max_seq_len)
        add("--objective", self.objective)
        if not self.shuffle:
            args.append("--no-shuffle")
        add("--drop-last", self.drop_last)
        add("--early-stop-patience", self.early_stop_patience)
        add("--checkpoint-every-steps", self.checkpoint_every_steps)
        add("--checkpoint-every-epochs", self.checkpoint_every_epochs)
        return args

    def runner_command(self, executable: str = "qwan-train") -> List[str]:
        return [executable, *self.runner_arguments()]


def _format_float(value: float) -> str:
    # repr() round-trips exactly and avoids scientific-notation surprises for
    # values like 0.0003 which are still accepted by the runner.
    return repr(float(value))


@dataclass
class ConfigMergeResult:
    config: TrainConfig
    diagnostics: List[Diagnostic] = field(default_factory=list)
    config_path: Optional[str] = None

    @property
    def errors(self) -> List[Diagnostic]:
        return [d for d in self.diagnostics if d.is_error]


def _as_bool(value: Any, *, field_name: str, source: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("1", "true", "yes", "on", "y"):
            return True
        if lowered in ("0", "false", "no", "off", "n"):
            return False
    raise ConfigError(
        f"invalid boolean for {field_name!r} from {source}: {value!r}"
    )


def _as_int(value: Any, *, field_name: str, source: str) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer():
            return int(value)
    if isinstance(value, str):
        text = value.strip().replace("_", "")
        try:
            if text.lower().startswith("0x"):
                return int(text, 16)
            return int(text, 10)
        except ValueError:
            pass
    raise ConfigError(f"invalid integer for {field_name!r} from {source}: {value!r}")


def _as_float(value: Any, *, field_name: str, source: str) -> float:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip().replace("_", "")
        try:
            return float(text)
        except ValueError:
            pass
    raise ConfigError(f"invalid number for {field_name!r} from {source}: {value!r}")


def _as_optional_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in ("none", "null"):
        return None
    return text


def _normalise_key(key: str) -> str:
    key = str(key).strip().lower().replace("-", "_")
    return KEY_ALIASES.get(key, key)


class _FieldSpec:
    def __init__(self, name: str, kind: str, choices: Optional[Mapping[str, str]] = None) -> None:
        self.name = name
        self.kind = kind
        self.choices = choices


def _field_specs() -> Dict[str, _FieldSpec]:
    specs: Dict[str, _FieldSpec] = {}
    defaults = TrainConfig()
    for f in fields(TrainConfig):
        if f.name in ("config_sources", "warnings"):
            continue
        if f.name == "cpu":
            specs[f.name] = _FieldSpec(f.name, "bool")
        elif f.name == "json":
            specs[f.name] = _FieldSpec(f.name, "bool")
        elif f.name in ("no_tui", "live", "dry_run", "nesterov", "shuffle", "drop_last", "keep_history"):
            specs[f.name] = _FieldSpec(f.name, "bool")
        elif f.name in ("spec", "dataset", "resume", "runner", "config_file"):
            specs[f.name] = _FieldSpec(f.name, "optional_str")
        elif f.name == "optimizer":
            specs[f.name] = _FieldSpec(f.name, "choice", OPTIMIZER_ALIASES)
        elif f.name == "schedule":
            specs[f.name] = _FieldSpec(f.name, "choice", SCHEDULE_ALIASES)
        elif f.name == "precision":
            specs[f.name] = _FieldSpec(f.name, "choice", PRECISION_ALIASES)
        elif f.name == "device":
            specs[f.name] = _FieldSpec(f.name, "choice", DEVICE_ALIASES)
        elif f.name == "log_format":
            specs[f.name] = _FieldSpec(f.name, "choice", LOG_FORMAT_ALIASES)
        elif f.name == "objective":
            specs[f.name] = _FieldSpec(f.name, "choice", OBJECTIVE_ALIASES)
        elif isinstance(getattr(defaults, f.name), bool):
            specs[f.name] = _FieldSpec(f.name, "bool")
        elif isinstance(getattr(defaults, f.name), int):
            specs[f.name] = _FieldSpec(f.name, "int")
        elif isinstance(getattr(defaults, f.name), float):
            specs[f.name] = _FieldSpec(f.name, "float")
        else:
            specs[f.name] = _FieldSpec(f.name, "str")
    return specs


_FIELD_SPECS = _field_specs()


def _coerce_value(name: str, value: Any, spec: _FieldSpec, source: str) -> Any:
    if value is None:
        return None
    if spec.kind == "bool":
        return _as_bool(value, field_name=name, source=source)
    if spec.kind == "int":
        return _as_int(value, field_name=name, source=source)
    if spec.kind == "float":
        return _as_float(value, field_name=name, source=source)
    if spec.kind == "optional_str":
        return _as_optional_str(value)
    if spec.kind == "choice":
        text = str(value).strip().lower().replace(" ", "_")
        if spec.choices is not None and text in spec.choices:
            return spec.choices[text]
        raise ConfigError(
            f"invalid value for {name!r} from {source}: {value!r} "
            f"(expected one of: {', '.join(sorted(set(spec.choices.values())))})"
        )
    return str(value).strip()


# ----------------------------------------------------------------------
# qwan.toml parsing
# ----------------------------------------------------------------------
_STRING_RE = re.compile(r"""^(['"])(.*)\1$""", re.DOTALL)
_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _strip_toml_comment(line: str) -> str:
    in_quote: Optional[str] = None
    escaped = False
    for idx, ch in enumerate(line):
        if in_quote:
            if escaped:
                escaped = False
            elif ch == "\\" and in_quote == '"':
                escaped = True
            elif ch == in_quote:
                in_quote = None
        else:
            if ch in ("'", '"'):
                in_quote = ch
            elif ch == "#":
                return line[:idx]
    return line


def _split_toml_items(text: str) -> List[str]:
    items: List[str] = []
    current: List[str] = []
    depth = 0
    in_quote: Optional[str] = None
    escaped = False
    for ch in text:
        if in_quote:
            current.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\" and in_quote == '"':
                escaped = True
            elif ch == in_quote:
                in_quote = None
            continue
        if ch in ("'", '"'):
            in_quote = ch
            current.append(ch)
        elif ch in "[{":
            depth += 1
            current.append(ch)
        elif ch in "]}":
            depth -= 1
            current.append(ch)
        elif ch == "," and depth == 0:
            item = "".join(current).strip()
            if item:
                items.append(item)
            current = []
        else:
            current.append(ch)
    tail = "".join(current).strip()
    if tail:
        items.append(tail)
    if in_quote is not None or depth != 0:
        raise ValueError("unbalanced quotes or brackets in TOML value")
    return items


def _parse_toml_scalar(text: str) -> Any:
    text = text.strip()
    if not text:
        raise ValueError("empty TOML value")
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [_parse_toml_scalar(item) for item in _split_toml_items(inner)]
    if text.startswith("{") and text.endswith("}"):
        inner = text[1:-1].strip()
        out: Dict[str, Any] = {}
        if inner:
            for item in _split_toml_items(inner):
                if "=" not in item:
                    raise ValueError(f"invalid inline table entry: {item!r}")
                k, v = item.split("=", 1)
                out[k.strip().strip("'\"")] = _parse_toml_scalar(v)
        return out
    if _STRING_RE.match(text):
        quote = text[0]
        body = text[1:-1]
        if quote == '"':
            try:
                return json.loads(text)
            except Exception:
                return bytes(body, "utf-8").decode("unicode_escape")
        return body
    lowered = text.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if lowered in ("inf", "+inf"):
        return float("inf")
    if lowered == "-inf":
        return float("-inf")
    if lowered in ("nan", "+nan", "-nan"):
        return float("nan")
    cleaned = text.replace("_", "")
    try:
        if re.match(r"^[+-]?0[xob]", cleaned, re.IGNORECASE):
            return int(cleaned, 0)
        if re.match(r"^[+-]?[0-9]+$", cleaned):
            return int(cleaned, 10)
        if re.match(r"^[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?$", cleaned):
            return float(cleaned)
    except ValueError:
        pass
    raise ValueError(f"unsupported TOML value: {text!r}")


def parse_toml_text(text: str) -> Dict[str, Any]:
    """Parse the subset of TOML needed for qwan.toml.

    Uses stdlib ``tomllib`` when available (Python 3.11+) and a small
    compatible parser otherwise.  Supports comments, tables, dotted keys,
    inline tables, arrays, strings, numbers, and booleans.
    """

    if _tomllib is not None:
        try:
            return _tomllib.loads(text)
        except Exception as exc:
            raise ConfigError(f"failed to parse qwan.toml: {exc}") from exc
    root: Dict[str, Any] = {}
    current: Dict[str, Any] = root
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        line = _strip_toml_comment(raw_line).strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            header = line.strip("[]").strip()
            if not header:
                raise ConfigError(f"qwan.toml line {lineno}: empty table name")
            if header.startswith("["):
                raise ConfigError(f"qwan.toml line {lineno}: array-of-tables not supported")
            target = root
            for part in header.split("."):
                part = part.strip().strip("'\"")
                if not part:
                    raise ConfigError(f"qwan.toml line {lineno}: invalid table name")
                node = target.get(part)
                if node is None:
                    node = {}
                    target[part] = node
                if not isinstance(node, dict):
                    raise ConfigError(f"qwan.toml line {lineno}: table conflicts with value")
                target = node
            current = target
            continue
        if "=" not in line:
            raise ConfigError(f"qwan.toml line {lineno}: expected key = value")
        key_text, value_text = line.split("=", 1)
        key_text = key_text.strip()
        if not key_text or not _BARE_KEY_RE.match(key_text.replace(" ", "")):
            raise ConfigError(f"qwan.toml line {lineno}: invalid key {key_text!r}")
        try:
            value = _parse_toml_scalar(value_text)
        except ValueError as exc:
            raise ConfigError(f"qwan.toml line {lineno}: {exc}") from exc
        target = current
        parts = [p.strip().strip("'\"") for p in key_text.split(".")]
        for part in parts[:-1]:
            node = target.get(part)
            if node is None:
                node = {}
                target[part] = node
            if not isinstance(node, dict):
                raise ConfigError(f"qwan.toml line {lineno}: dotted key conflicts with value")
            target = node
        target[parts[-1]] = value
    return root


def find_config_file(
    start: Optional[str] = None,
    explicit: Optional[str] = None,
    *,
    environ: Optional[Mapping[str, str]] = None,
) -> Optional[Path]:
    """Find qwan.toml: explicit path, $QWAN_CONFIG, then parent walk from start."""

    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise ConfigError(f"config file not found: {path}")
        return path
    env = os.environ if environ is None else environ
    env_path = env.get("QWAN_CONFIG")
    if env_path:
        path = Path(env_path).expanduser()
        if not path.is_file():
            raise ConfigError(f"QWAN_CONFIG points to a missing file: {path}")
        return path
    base = Path(start or os.getcwd()).expanduser().resolve()
    if base.is_file():
        base = base.parent
    for directory in (base, *base.parents):
        candidate = directory / "qwan.toml"
        if candidate.is_file():
            return candidate
    return None


def load_train_section(config_path: Path) -> Tuple[Dict[str, Any], List[Diagnostic]]:
    """Load the [train] table (or top-level train keys) from qwan.toml."""

    diagnostics: List[Diagnostic] = []
    try:
        text = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read config file {config_path}: {exc}") from exc
    data = parse_toml_text(text)
    section = data.get("train")
    if isinstance(section, dict):
        raw = dict(section)
    elif section is None:
        # Also accept top-level scalar training keys, but do not pull unrelated
        # sections (compile, studio, ...) or unrelated keys into the config.
        raw = {}
        for key, value in data.items():
            if isinstance(value, dict):
                continue
            normalised = _normalise_key(key)
            if normalised in _FIELD_SPECS or normalised == "use_tui_placeholder":
                raw[key] = value
    else:
        raise ConfigError(f"{config_path}: [train] must be a table")
    return raw, diagnostics


def env_overrides(environ: Optional[Mapping[str, str]] = None) -> Tuple[Dict[str, Any], List[Diagnostic]]:
    """Extract QWAN_TRAIN_* overrides (raw string values keyed by field)."""

    env = os.environ if environ is None else environ
    out: Dict[str, Any] = {}
    diagnostics: List[Diagnostic] = []
    for key, value in env.items():
        if not key.startswith(SECRET_FREE_ENV_PREFIX):
            continue
        suffix = key[len(SECRET_FREE_ENV_PREFIX):]
        if not suffix:
            continue
        field_name = _normalise_key(suffix)
        if field_name == "use_tui_placeholder":
            # QWAN_TRAIN_TUI=false is the inverse of --no-tui.
            try:
                enabled = _as_bool(value, field_name="tui", source=key)
            except ConfigError as exc:
                diagnostics.append(Diagnostic("error", "CFG_ENV", str(exc), field="no_tui", source=key))
                continue
            out["no_tui"] = not enabled
            continue
        if field_name not in _FIELD_SPECS:
            diagnostics.append(
                Diagnostic(
                    "warning",
                    "CFG_UNKNOWN_ENV",
                    f"ignoring unknown environment variable {key}",
                    source=key,
                )
            )
            continue
        out[field_name] = value
    return out, diagnostics


def _apply_layer(
    config: TrainConfig,
    raw: Mapping[str, Any],
    *,
    source: str,
    diagnostics: List[Diagnostic],
) -> None:
    for raw_key, value in raw.items():
        field_name = _normalise_key(raw_key)
        if field_name == "use_tui_placeholder":
            # TOML `tui = false` behaves like --no-tui.
            try:
                enabled = _as_bool(value, field_name="tui", source=source)
            except ConfigError as exc:
                diagnostics.append(Diagnostic("error", "CFG_VALUE", str(exc), field=field_name, source=source))
                continue
            setattr(config, "no_tui", not enabled)
            config.config_sources["no_tui"] = source
            continue
        if field_name not in _FIELD_SPECS:
            diagnostics.append(
                Diagnostic(
                    "warning",
                    "CFG_UNKNOWN_KEY",
                    f"ignoring unknown key {raw_key!r} in {source}",
                    field=str(raw_key),
                    source=source,
                )
            )
            continue
        spec = _FIELD_SPECS[field_name]
        try:
            coerced = _coerce_value(field_name, value, spec, source)
        except ConfigError as exc:
            diagnostics.append(
                Diagnostic("error", "CFG_VALUE", str(exc), field=field_name, source=source)
            )
            continue
        setattr(config, field_name, coerced)
        config.config_sources[field_name] = source


def merge_config(
    cli_values: Optional[Mapping[str, Any]] = None,
    *,
    environ: Optional[Mapping[str, str]] = None,
    cwd: Optional[str] = None,
    config_path: Optional[str] = None,
    autodiscover: bool = True,
) -> ConfigMergeResult:
    """Merge defaults, qwan.toml, env, and CLI values into a TrainConfig.

    ``cli_values`` should contain only explicitly provided flags (argparse
    ``SUPPRESS`` defaults).  Unknown CLI attributes are ignored so callers can
    pass an argparse namespace safely.
    """

    diagnostics: List[Diagnostic] = []
    config = TrainConfig()
    config.config_sources = {name: "default" for name in _FIELD_SPECS}

    resolved_path: Optional[Path] = None
    try:
        explicit = config_path
        if explicit is None and cli_values:
            candidate = cli_values.get("config")
            if isinstance(candidate, str) and candidate:
                explicit = candidate
        if explicit is not None:
            resolved_path = find_config_file(cwd, explicit, environ=environ)
        elif autodiscover:
            resolved_path = find_config_file(cwd, environ=environ)
    except ConfigError as exc:
        diagnostics.append(Diagnostic("error", "CFG_PATH", str(exc), field="config", source="cli"))
        return ConfigMergeResult(config=config, diagnostics=diagnostics, config_path=None)

    if resolved_path is not None:
        config.config_file = str(resolved_path)
        try:
            raw_cfg, _ = load_train_section(resolved_path)
        except ConfigError as exc:
            diagnostics.append(
                Diagnostic("error", "CFG_PARSE", str(exc), field="config", source=str(resolved_path))
            )
            return ConfigMergeResult(config=config, diagnostics=diagnostics, config_path=str(resolved_path))
        _apply_layer(config, raw_cfg, source=f"toml:{resolved_path.name}", diagnostics=diagnostics)

    env_raw, env_diags = env_overrides(environ)
    diagnostics.extend(env_diags)
    _apply_layer(config, env_raw, source="env", diagnostics=diagnostics)

    if cli_values:
        cli_raw: Dict[str, Any] = {}
        for key, value in cli_values.items():
            if key in ("config", "dry_run") and key not in _FIELD_SPECS:
                continue
            if key == "config":
                continue
            if key not in _FIELD_SPECS:
                continue
            # argparse SUPPRESS means absent keys are simply not present; None
            # may still appear for optional flags with no value.
            if value is None and key not in ("spec", "dataset", "resume", "runner"):
                continue
            cli_raw[key] = value
        _apply_layer(config, cli_raw, source="cli", diagnostics=diagnostics)

    # --cpu is a shorthand that forces CPU and records explicit provenance.
    if config.cpu:
        config.device = "cpu"
        if cli_values and cli_values.get("cpu"):
            config.config_sources["device"] = "cli"
            config.config_sources["cpu"] = "cli"
        else:
            config.config_sources["device"] = config.config_sources.get("device", "config")
            config.config_sources["cpu"] = config.config_sources.get("cpu", "config")

    config.warnings = [d.message for d in diagnostics if not d.is_error]
    return ConfigMergeResult(config=config, diagnostics=diagnostics, config_path=str(resolved_path) if resolved_path else None)


def normalize_cli_namespace(namespace: Any) -> Dict[str, Any]:
    """Convert an argparse namespace to a dict of explicitly supplied values."""

    if namespace is None:
        return {}
    if isinstance(namespace, Mapping):
        return dict(namespace)
    return dict(vars(namespace))
