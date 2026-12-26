"""Configuration discovery, precedence, and environment introspection."""

from __future__ import annotations

import os
from typing import Any, Mapping, Optional

from .models import ConfigFileInfo, ConfigState
from .paths import split_path_list

try:  # Python 3.11+
    import tomllib as _toml  # type: ignore[import-not-found]
    _PARSER = "tomllib"
except Exception:  # pragma: no cover - Python 3.10 fallback
    try:
        import tomli as _toml  # type: ignore[import-not-found,no-redef]
        _PARSER = "tomli"
    except Exception:
        _toml = None  # type: ignore[assignment]
        _PARSER = "unavailable"


KNOWN_CONFIG_KEYS = {
    "general",
    "model",
    "bin",
    "doctor",
    "train",
    "runtime",
    "ui",
    "theme",
    "paths",
    "server",
}
KNOWN_DOCTOR_KEYS = {
    "network",
    "deep_qbin",
    "strict",
    "timeout",
    "report_dir",
    "plain",
}
KNOWN_MODEL_KEYS = {"dir", "dirs", "default", "quant", "device"}
KNOWN_BIN_KEYS = {"dir", "dirs", "prefix", "compile", "run", "train"}
KNOWN_UI_KEYS = {"theme", "unicode", "color", "truecolor", "animations"}
KNOWN_GENERAL_KEYS = {"log_level", "threads", "offline", "home", "telemetry"}
KNOWN_TRAIN_KEYS = {"threads", "checkpoint_dir", "seed"}
KNOWN_RUNTIME_KEYS = {"threads", "device", "max_tokens", "temperature"}
KNOWN_PATHS_KEYS = {"models", "compiled", "workspace", "data"}
KNOWN_SERVER_KEYS = {"host", "port"}

# Environment variables understood by the CLI and doctor.  Each entry is
# (name, description, validator-kind).
ENV_SPECS: dict[str, tuple[str, str]] = {
    "QWAN_HOME": ("CLI state/workspace root directory", "path"),
    "QWAN_CONFIG": ("Explicit configuration file path", "path"),
    "QWAN_MODEL_DIR": ("Model search directory (os.pathsep separated)", "pathlist"),
    "QWAN_BIN_DIR": ("Additional native binary directory", "pathlist"),
    "QWAN_THREADS": ("Worker thread count", "positive_int"),
    "QWAN_LOG_LEVEL": ("Log level: debug|info|warn|error", "log_level"),
    "QWAN_QUANT": ("Quantization: fp32|int8|int4", "quant"),
    "QWAN_DEVICE": ("Compute device label", "device"),
    "QWAN_OFFLINE": ("Disable optional network features", "bool"),
    "QWAN_NO_COLOR": ("Disable colored output", "bool"),
    "QWAN_THEME": ("UI theme name", "string"),
    "QWAN_REPORT_DIR": ("Directory for exported doctor reports", "path"),
    "QWAN_DOCTOR_NETWORK": ("Opt in to doctor network checks", "bool"),
    "QWAN_DOCTOR_TIMEOUT": ("Subprocess probe timeout in seconds", "positive_float"),
    "QWAN_STRICT": ("Treat warnings as errors", "bool"),
}

COLOR_ENV_NAMES = ("NO_COLOR", "FORCE_COLOR", "CLICOLOR", "CLICOLOR_FORCE", "TERM", "COLORTERM")
VALID_LOG_LEVELS = {"debug", "info", "warn", "warning", "error", "critical"}
VALID_QUANTS = {"fp32", "f16", "int8", "int4"}
TRUE_VALUES = {"1", "true", "yes", "on", "y"}
FALSE_VALUES = {"0", "false", "no", "off", "n"}


def parse_bool(raw: str) -> Optional[bool]:
    text = str(raw).strip().lower()
    if text in TRUE_VALUES:
        return True
    if text in FALSE_VALUES:
        return False
    return None


def user_config_dir(env: Mapping[str, str], home: Optional[str] = None) -> str:
    xdg = env.get("XDG_CONFIG_HOME")
    if xdg:
        return os.path.join(os.path.abspath(os.path.expanduser(xdg)), "qwan")
    base = home or env.get("HOME") or os.path.expanduser("~")
    if os.name == "nt":
        appdata = env.get("APPDATA") or os.path.join(base, "AppData", "Roaming")
        return os.path.join(appdata, "qwan")
    return os.path.join(base, ".config", "qwan")


def user_state_dir(env: Mapping[str, str], home: Optional[str] = None) -> str:
    xdg = env.get("XDG_STATE_HOME") or env.get("XDG_DATA_HOME")
    if env.get("QWAN_HOME"):
        return os.path.abspath(os.path.expanduser(env["QWAN_HOME"]))
    if xdg:
        return os.path.join(os.path.abspath(os.path.expanduser(xdg)), "qwan")
    base = home or env.get("HOME") or os.path.expanduser("~")
    return os.path.join(base, ".qwan")


def candidate_config_files(
    cwd: str,
    env: Mapping[str, str],
    repo_root: Optional[str],
    override: Optional[str] = None,
) -> list[tuple[str, str, str]]:
    """Return candidate config files in precedence order (highest first).

    Each entry is ``(path, scope, source)``.
    """

    candidates: list[tuple[str, str, str]] = []
    explicit = override or env.get("QWAN_CONFIG")
    if explicit:
        candidates.append((os.path.abspath(os.path.expanduser(explicit)), "explicit", "env/env-arg"))

    seen: set[str] = set()

    def add(path: str, scope: str, source: str) -> None:
        norm = os.path.normcase(os.path.abspath(os.path.expanduser(path)))
        if norm in seen:
            return
        seen.add(norm)
        candidates.append((os.path.abspath(os.path.expanduser(path)), scope, source))

    project_names = (
        "qwan.toml",
        os.path.join(".qwan", "config.toml"),
        "qwan.config.toml",
    )
    for name in project_names:
        add(os.path.join(cwd, name), "project", "cwd")
    if repo_root and os.path.abspath(repo_root) != os.path.abspath(cwd):
        for name in project_names:
            add(os.path.join(repo_root, name), "repo", "repo-root")
    cfg_dir = user_config_dir(env)
    add(os.path.join(cfg_dir, "config.toml"), "user", "xdg")
    add(os.path.join(cfg_dir, "qwan.toml"), "user", "xdg")
    return candidates


def load_toml(path: str) -> tuple[dict[str, Any], Optional[str]]:
    if _toml is None:
        return {}, "no TOML parser available (Python 3.11+ tomllib or tomli required)"
    try:
        with open(path, "rb") as handle:
            data = _toml.load(handle)
        if not isinstance(data, dict):
            return {}, "TOML root must be a table"
        return data, None
    except Exception as exc:  # noqa: BLE001 - parse errors are reported, not raised
        return {}, f"{type(exc).__name__}: {exc}"


def inspect_config_file(path: str, scope: str, source: str) -> ConfigFileInfo:
    info = ConfigFileInfo(path=path, scope=scope, exists=os.path.exists(path), source=source)
    if not info.exists:
        return info
    try:
        st = os.stat(path)
        info.mode = st.st_mode
        info.owner_uid = st.st_uid
        info.size = st.st_size
        info.readable = os.access(path, os.R_OK)
        info.writable = os.access(path, os.W_OK)
    except OSError as exc:
        info.parse_error = f"stat failed: {exc}"
        return info
    if info.readable:
        data, error = load_toml(path)
        info.data = data
        info.parse_error = error
    else:
        info.parse_error = "file is not readable"
    return info


def discover_config(
    cwd: str,
    env: Mapping[str, str],
    repo_root: Optional[str],
    override: Optional[str] = None,
) -> ConfigState:
    state = ConfigState(
        parser_backend=_PARSER,
        user_home=env.get("HOME") or os.path.expanduser("~"),
        user_config_dir=user_config_dir(env),
        user_config_path=os.path.join(user_config_dir(env), "config.toml"),
    )
    candidates = candidate_config_files(cwd, env, repo_root, override=override)
    state.search_dirs = [os.path.dirname(p) for p, _s, _src in candidates]
    infos = [inspect_config_file(path, scope, source) for path, scope, source in candidates]
    state.files = infos

    # Lower precedence files are applied first so higher precedence wins.
    existing = [info for info in infos if info.exists and info.readable and not info.parse_error]
    state.precedence = [info.path for info in infos if info.exists]
    key_values: dict[str, list[tuple[str, Any, str]]] = {}
    for info in reversed(existing):
        merge_mapping(
            state.effective,
            info.data,
            origin=info.path,
            origins=state.origins,
            prefix="",
        )
        for key, value in flatten_mapping(info.data):
            key_values.setdefault(key, []).append((info.path, value, info.scope))

    # Environment overrides take highest precedence for known settings.
    overrides = env_overrides(env)
    state.env_overrides = overrides
    for key, raw in overrides.items():
        set_dotted(state.effective, key, raw)
        state.origins[key] = "env"

    # Detect conflicting definitions across config files.
    for key, entries in sorted(key_values.items()):
        values = {_stable_repr(value) for _path, value, _scope in entries}
        if len(entries) > 1 and len(values) > 1:
            paths = ", ".join(f"{os.path.basename(p)}={_stable_repr(v)}" for p, v, _s in entries)
            state.conflicts.append(f"{key}: {paths}")
    return state


def merge_mapping(
    target: dict[str, Any],
    source: Mapping[str, Any],
    *,
    origin: str,
    origins: dict[str, str],
    prefix: str,
) -> None:
    for key, value in source.items():
        dotted = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, Mapping):
            node = target.get(key)
            if not isinstance(node, dict):
                node = {}
                target[key] = node
            merge_mapping(node, value, origin=origin, origins=origins, prefix=dotted)
        else:
            target[key] = value
            origins[dotted] = origin


def set_dotted(target: dict[str, Any], dotted: str, value: Any) -> None:
    parts = dotted.split(".")
    node = target
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[parts[-1]] = value


def flatten_mapping(mapping: Mapping[str, Any], prefix: str = "") -> list[tuple[str, Any]]:
    items: list[tuple[str, Any]] = []
    for key, value in mapping.items():
        dotted = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, Mapping):
            items.extend(flatten_mapping(value, dotted))
        else:
            items.append((dotted, value))
    return items


def env_overrides(env: Mapping[str, str]) -> dict[str, str]:
    """Map QWAN_* environment variables onto dotted config keys."""

    overrides: dict[str, str] = {}
    mapping = {
        "QWAN_HOME": "general.home",
        "QWAN_MODEL_DIR": "model.dir",
        "QWAN_BIN_DIR": "bin.dir",
        "QWAN_THREADS": "general.threads",
        "QWAN_LOG_LEVEL": "general.log_level",
        "QWAN_OFFLINE": "general.offline",
        "QWAN_QUANT": "model.quant",
        "QWAN_DEVICE": "runtime.device",
        "QWAN_THEME": "ui.theme",
        "QWAN_STRICT": "doctor.strict",
        "QWAN_DOCTOR_NETWORK": "doctor.network",
    }
    for var, key in mapping.items():
        if var in env and env[var] != "":
            overrides[key] = env[var]
    if "QWAN_DOCTOR_TIMEOUT" in env and env["QWAN_DOCTOR_TIMEOUT"] != "":
        overrides["doctor.timeout"] = env["QWAN_DOCTOR_TIMEOUT"]
    if "QWAN_REPORT_DIR" in env and env["QWAN_REPORT_DIR"] != "":
        overrides["doctor.report_dir"] = env["QWAN_REPORT_DIR"]
    return overrides


def unknown_config_keys(config: Mapping[str, Any]) -> list[str]:
    unknown: list[str] = []
    section_keys = {
        "general": KNOWN_GENERAL_KEYS,
        "model": KNOWN_MODEL_KEYS,
        "bin": KNOWN_BIN_KEYS,
        "doctor": KNOWN_DOCTOR_KEYS,
        "train": KNOWN_TRAIN_KEYS,
        "runtime": KNOWN_RUNTIME_KEYS,
        "ui": KNOWN_UI_KEYS,
        "theme": {"name", "glyphs", "motion"},
        "paths": KNOWN_PATHS_KEYS,
        "server": KNOWN_SERVER_KEYS,
    }
    for key, value in config.items():
        if key not in KNOWN_CONFIG_KEYS:
            unknown.append(key)
            continue
        if isinstance(value, Mapping) and key in section_keys:
            allowed = section_keys[key]
            for sub in value:
                if sub not in allowed:
                    unknown.append(f"{key}.{sub}")
    return sorted(unknown)


def validate_env_value(name: str, raw: str, kind: str) -> tuple[Optional[bool], str]:
    """Return ``(valid, message)`` for an environment variable value."""

    if raw == "":
        return False, "value is empty"
    if kind == "bool":
        if parse_bool(raw) is None:
            return False, f"expected boolean (1/0,true/false,yes/no), got {raw!r}"
        return True, "ok"
    if kind == "positive_int":
        try:
            value = int(raw, 10)
        except ValueError:
            return False, f"expected positive integer, got {raw!r}"
        if value <= 0:
            return False, f"expected positive integer, got {value}"
        return True, "ok"
    if kind == "positive_float":
        try:
            value = float(raw)
        except ValueError:
            return False, f"expected positive number, got {raw!r}"
        if not (value > 0 and value == value and value != float("inf")):
            return False, f"expected positive finite number, got {raw!r}"
        return True, "ok"
    if kind == "log_level":
        if raw.strip().lower() not in VALID_LOG_LEVELS:
            return False, f"expected one of {sorted(VALID_LOG_LEVELS)}, got {raw!r}"
        return True, "ok"
    if kind == "quant":
        if raw.strip().lower() not in VALID_QUANTS:
            return False, f"expected one of {sorted(VALID_QUANTS)}, got {raw!r}"
        return True, "ok"
    if kind == "path":
        expanded = os.path.expanduser(raw)
        parent = os.path.dirname(os.path.abspath(expanded)) or "."
        if not os.path.exists(expanded) and not os.path.isdir(parent):
            return False, f"path does not exist and parent directory is missing: {raw}"
        return True, "ok"
    if kind == "pathlist":
        parts = split_path_list(raw)
        if not parts:
            return False, "no path entries"
        missing = [p for p in parts if not os.path.exists(os.path.expanduser(p))]
        if missing:
            return False, f"missing path entries: {', '.join(missing)}"
        return True, "ok"
    return True, "ok"


def _stable_repr(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (str, int, float)):
        return repr(value)
    return repr(value)
