"""Validation and path resolution for project scaffolding."""

from __future__ import annotations

import math
import re
from pathlib import Path

from .models import (
    DEFAULT_CHECKPOINT_DIR,
    DEFAULT_DATASET,
    TEMPLATE_ALIASES,
    TEMPLATE_IDS,
    TEMPLATES,
    InitOptions,
    ModelSettings,
    ResolvedProject,
    ValidationError,
)


# Keywords reserved by docs/spec/model-spec-language.md section 1.
QMS_KEYWORDS = frozenset(
    {
        "qms",
        "import",
        "as",
        "model",
        "meta",
        "tokenizer",
        "tensor",
        "op",
        "graph",
        "input",
        "output",
        "node",
        "train",
        "let",
        "return",
        "true",
        "false",
        "zeros",
        "ones",
        "const",
        "file",
        "inline",
        "quant",
        "per_tensor",
        "per_channel",
        "per_group",
        "f32",
        "f16",
        "i8",
        "i4",
        "i32",
        "u32",
        "bool",
    }
)

_WINDOWS_RESERVED = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)

_PROJECT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_MODEL_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_URL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_PATH_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")

_INT_BOUNDS: dict[str, tuple[int, int]] = {
    "vocab_size": (268, 1_048_576),
    "dim": (1, 4096),
    "layers": (1, 64),
    "seq_len": (1, 65536),
    "num_classes": (2, 100_000),
    "embedding_dim": (1, 4096),
    "feature_dim": (1, 8192),
    "hidden_dim": (1, 8192),
    "epochs": (1, 10_000),
    "batch_size": (1, 1_048_576),
    "seed": (0, (1 << 63) - 1),
}

_FIELD_LABELS: dict[str, str] = {
    "vocab_size": "--vocab-size",
    "dim": "--dim",
    "layers": "--layers",
    "seq_len": "--seq-len",
    "num_classes": "--num-classes",
    "embedding_dim": "--embedding-dim",
    "feature_dim": "--feature-dim",
    "hidden_dim": "--hidden-dim",
    "epochs": "--epochs",
    "batch_size": "--batch-size",
    "seed": "--seed",
}


def normalize_template(raw: str) -> str:
    """Map a template name or alias to its canonical id."""
    if not isinstance(raw, str):
        raise ValidationError([f"unknown template {raw!r}"])
    key = raw.strip().lower()
    if key in TEMPLATE_ALIASES:
        return TEMPLATE_ALIASES[key]
    alt = key.replace(" ", "-")
    if alt in TEMPLATE_ALIASES:
        return TEMPLATE_ALIASES[alt]
    choices = ", ".join(TEMPLATE_IDS)
    raise ValidationError([f"unknown template '{raw}'; choose one of: {choices}"])


def validate_project_name(name: str) -> list[str]:
    """Validate a project name that may also be used as a directory name."""
    errors: list[str] = []
    if not name:
        errors.append("project name is required")
        return errors
    if len(name) > 64:
        errors.append("project name must be 64 characters or fewer")
    if name in {".", ".."}:
        errors.append("project name cannot be '.' or '..'")
        return errors
    if "/" in name or "\\" in name:
        errors.append("project name cannot contain path separators")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        errors.append("project name cannot contain control characters")
    if not _PROJECT_NAME_RE.match(name):
        errors.append(
            "project name must start with a letter or digit and use only "
            "letters, digits, '.', '_' or '-'"
        )
    if name.endswith(".") or name.endswith(" "):
        errors.append("project name cannot end with '.' or a space")
    if name.split(".")[0].lower() in _WINDOWS_RESERVED:
        errors.append(f"project name '{name}' is a reserved device name")
    return errors


def validate_model_name(name: str) -> list[str]:
    errors: list[str] = []
    if not name:
        return ["model name is required"]
    if len(name) > 64:
        errors.append("model name must be 64 characters or fewer")
    if not _MODEL_NAME_RE.match(name):
        errors.append(
            "model name must be an ASCII identifier: letters, digits, and '_' "
            "and cannot start with a digit"
        )
    if name in QMS_KEYWORDS:
        errors.append(f"model name '{name}' is a reserved .qms keyword")
    return errors


def derive_model_name(project_name: str) -> str:
    """Turn a project name into a safe .qms model identifier."""
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", project_name.strip())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned:
        cleaned = "qwan_model"
    if cleaned[0].isdigit():
        cleaned = "model_" + cleaned
    if cleaned in QMS_KEYWORDS:
        cleaned = "model_" + cleaned
    if len(cleaned) > 64:
        cleaned = cleaned[:64].rstrip("_") or "qwan_model"
        if cleaned in QMS_KEYWORDS:
            cleaned = "model_" + cleaned[:58]
    return cleaned


def validate_dataset_path(value: str, label: str = "dataset path") -> str:
    """Validate and normalize a relative, local dataset/checkpoint path."""
    if not isinstance(value, str) or not value.strip():
        raise ValidationError([f"{label} cannot be empty"])
    raw = value.strip()
    errors: list[str] = []
    if len(raw) > 256:
        errors.append(f"{label} must be 256 characters or fewer")
    if "\x00" in raw or any(ord(ch) < 32 for ch in raw):
        errors.append(f"{label} cannot contain control characters or NUL bytes")
    if "\\" in raw:
        errors.append(f"{label} must use '/' separators (found a backslash)")
    if _URL_SCHEME_RE.match(raw) or _PATH_SCHEME_RE.match(raw):
        errors.append(f"{label} must be a local relative path, not a URL or drive path")
    if raw.startswith("/"):
        errors.append(f"{label} must be relative, not absolute")
    if raw.startswith("~"):
        errors.append(f"{label} must not start with '~'")
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        errors.append(f"{label} cannot contain '..' components")
    if not parts:
        errors.append(f"{label} must name a file or directory")
    if errors:
        raise ValidationError(errors)
    return "/".join(parts)


def validate_description(value: str | None, template: str) -> str:
    if value is None:
        return TEMPLATES[template].default_description
    text = value.strip()
    if not text:
        raise ValidationError(["description cannot be empty"])
    if len(text) > 240:
        raise ValidationError(["description must be 240 characters or fewer"])
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValidationError(["description must be a single line of printable text"])
    return text


def validate_settings(settings: ModelSettings) -> list[str]:
    """Validate numeric settings and return a list of messages."""
    errors: list[str] = []
    for field_name, (low, high) in _INT_BOUNDS.items():
        value = getattr(settings, field_name)
        flag = _FIELD_LABELS[field_name]
        if isinstance(value, bool) or not isinstance(value, int):
            errors.append(f"{flag} must be an integer")
            continue
        if value < low or value > high:
            errors.append(f"{flag} must be between {low} and {high} (got {value})")
    lr = settings.learning_rate
    if isinstance(lr, bool) or not isinstance(lr, (int, float)):
        errors.append("--lr must be a number")
    else:
        lr_f = float(lr)
        if not math.isfinite(lr_f) or lr_f <= 0.0 or lr_f > 10.0:
            errors.append("--lr must be greater than 0 and at most 10.0")
    return errors


def _display_directory(target: Path) -> str:
    try:
        rel = target.relative_to(Path.cwd())
    except ValueError:
        return str(target)
    text = str(rel)
    return "." if text in ("", ".") else text


def resolve_target(options: InitOptions) -> tuple[Path, str]:
    """Resolve the target directory and project name without touching disk."""
    errors: list[str] = []
    name = options.name.strip() if isinstance(options.name, str) else options.name
    dir_value = (
        options.directory.strip()
        if isinstance(options.directory, str)
        else options.directory
    )

    if dir_value:
        if "\x00" in dir_value:
            raise ValidationError(["directory cannot contain NUL bytes"])
        candidate = Path(dir_value).expanduser()
        if not candidate.is_absolute():
            candidate = Path.cwd() / candidate
        target = candidate.resolve(strict=False)
    elif name:
        errors.extend(validate_project_name(name))
        target = (Path.cwd() / name).resolve(strict=False)
    elif options.command == "new":
        raise ValidationError(
            ["project name or --dir is required for 'qwan new'"]
        )
    else:
        target = Path.cwd().resolve(strict=False)

    if target == Path(target.anchor):
        errors.append("refusing to scaffold into a filesystem root directory")

    if name and not any("project name" in e for e in errors):
        errors.extend(validate_project_name(name))
    elif not name:
        derived = target.name
        if not derived:
            errors.append("cannot derive a project name for this directory; pass a name")
        else:
            name_errors = validate_project_name(derived)
            if name_errors:
                errors.append(
                    f"cannot derive a valid project name from directory '{target}': "
                    + "; ".join(name_errors)
                )
            else:
                name = derived

    if target.exists() and not target.is_dir():
        errors.append(f"target path exists and is not a directory: {target}")
    elif target.is_dir() and not options.force:
        try:
            entries = list(target.iterdir())
        except OSError as exc:
            errors.append(f"cannot inspect target directory '{target}': {exc}")
        else:
            if entries:
                preview = ", ".join(sorted(e.name for e in entries)[:5])
                if len(entries) > 5:
                    preview += ", ..."
                errors.append(
                    f"directory '{_display_directory(target)}' is not empty "
                    f"({preview}); pass --force to overwrite generated files"
                )

    if errors:
        raise ValidationError(errors)
    assert isinstance(name, str)
    return target, name


def resolve_project(options: InitOptions) -> ResolvedProject:
    """Validate every option and produce a :class:`ResolvedProject`."""
    template = normalize_template(options.template)
    target, name = resolve_target(options)

    errors: list[str] = []
    errors.extend(validate_settings(options.settings))

    if options.model_name is not None:
        model_name = options.model_name.strip()
        errors.extend(validate_model_name(model_name))
    else:
        model_name = derive_model_name(name)

    try:
        dataset = validate_dataset_path(options.dataset or DEFAULT_DATASET)
    except ValidationError as exc:
        errors.extend(exc.errors)
        dataset = DEFAULT_DATASET

    checkpoint_raw = options.checkpoint
    if checkpoint_raw is None:
        checkpoint_raw = f"{DEFAULT_CHECKPOINT_DIR}/{name}.ckpt"
    try:
        checkpoint = validate_dataset_path(checkpoint_raw, "checkpoint path")
    except ValidationError as exc:
        errors.extend(exc.errors)
        checkpoint = f"{DEFAULT_CHECKPOINT_DIR}/{name}.ckpt"

    try:
        description = validate_description(options.description, template)
    except ValidationError as exc:
        errors.extend(exc.errors)
        description = TEMPLATES[template].default_description

    if errors:
        raise ValidationError(errors)

    include_train = bool(options.include_train) and TEMPLATES[template].supports_train

    return ResolvedProject(
        name=name,
        model_name=model_name,
        template=template,
        directory=target,
        display_directory=_display_directory(target),
        description=description,
        dataset=dataset,
        checkpoint=checkpoint,
        include_train=include_train,
        git=bool(options.git),
        force=bool(options.force),
        dry_run=bool(options.dry_run),
        settings=options.settings,
    )
