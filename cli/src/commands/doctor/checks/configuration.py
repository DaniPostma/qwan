"""Configuration files, permissions, and environment variable checks."""

from __future__ import annotations

import os
import platform
from typing import Any

from ..config import (
    ENV_SPECS,
    parse_bool,
    unknown_config_keys,
    validate_env_value,
)
from ..models import CheckContext, CheckResult, Severity
from ..paths import safe_stat, split_path_list
from .common import format_mode, make_result, manual_fix, safe_fix


def check_config_files(ctx: CheckContext) -> CheckResult:
    state = ctx.config
    details: list[str] = []
    fixes = []
    warnings: list[str] = []
    failures: list[str] = []

    explicit_files = [f for f in state.files if f.scope == "explicit"]
    for info in state.files:
        if not info.exists:
            if info.scope == "explicit":
                failures.append(f"explicit config file does not exist: {info.path}")
                fixes.append(
                    manual_fix(
                        "fix-explicit-config-missing",
                        "Create or correct explicit config path",
                        f"QWAN_CONFIG/--config points at {info.path}, which does not exist. "
                        "Create the file or unset the variable.",
                        command=f"unset QWAN_CONFIG",
                    )
                )
            continue
        mode_text = format_mode(info.mode)
        details.append(
            f"{info.scope:8s} {info.path} (mode {mode_text}, {info.size} bytes)"
        )
        if info.parse_error:
            failures.append(f"{info.path}: {info.parse_error}")
            fixes.append(
                manual_fix(
                    f"fix-config-parse-{_slug(info.path)}",
                    "Fix malformed config file",
                    f"Could not parse {info.path}: {info.parse_error}",
                )
            )
            continue
        unknown = unknown_config_keys(info.data)
        if unknown:
            warnings.append(f"{info.path}: unknown keys: {', '.join(unknown)}")
    if state.conflicts:
        warnings.append(
            "conflicting keys across config files: " + "; ".join(state.conflicts[:3])
        )
        details.extend(f"conflict: {c}" for c in state.conflicts)
    if state.env_overrides:
        details.append(
            "environment overrides: "
            + ", ".join(f"{k}<-{v}" for k, v in sorted(state.env_overrides.items()))
        )
    if state.parser_backend == "unavailable" and any(f.exists for f in state.files):
        warnings.append("TOML parser unavailable; existing config files were not parsed")

    existing = [f for f in state.files if f.exists]
    details.insert(
        0,
        f"effective precedence: {' > '.join(state.precedence) if state.precedence else 'defaults only'}",
    )
    details.append(f"user config path: {state.user_config_path}")

    if failures:
        return make_result(
            Severity.FAIL,
            failures[0],
            details=details + failures[1:],
            data={"config": state.to_dict()},
            fixes=fixes,
        )
    if warnings:
        return make_result(
            Severity.WARN,
            warnings[0],
            details=details + warnings,
            data={"config": state.to_dict()},
            fixes=fixes,
        )
    if not existing:
        fixes.append(
            safe_fix(
                "fix-create-user-config",
                "Create user config file",
                f"Create a commented default config at {state.user_config_path}.",
                {
                    "type": "write_file",
                    "path": state.user_config_path,
                    "content": DEFAULT_CONFIG_TOML,
                    "overwrite": False,
                },
            )
        )
        return make_result(
            Severity.PASS,
            "No config files present; defaults are in effect",
            details=details,
            data={"config": state.to_dict()},
            fixes=fixes,
        )
    return make_result(
        Severity.PASS,
        f"Loaded {len(existing)} config file(s) cleanly",
        details=details,
        data={"config": state.to_dict()},
        fixes=fixes,
    )


def check_config_permissions(ctx: CheckContext) -> CheckResult:
    state = ctx.config
    details: list[str] = []
    problems: list[tuple[Severity, str]] = []
    fixes = []
    checked = 0
    for info in state.files:
        if not info.exists:
            continue
        checked += 1
        if not info.readable:
            problems.append((Severity.FAIL, f"{info.path}: not readable"))
            details.append(f"{info.path}: mode {format_mode(info.mode)} NOT READABLE")
        else:
            details.append(f"{info.path}: mode {format_mode(info.mode)} readable")
        if info.mode is None:
            continue
        if info.world_writable:
            problems.append((Severity.FAIL, f"{info.path}: world-writable (mode {format_mode(info.mode)})"))
            fixes.append(
                safe_fix(
                    f"fix-permissions-{_slug(info.path)}",
                    "Tighten config permissions",
                    f"Remove group/other write bits from {info.path}.",
                    {"type": "chmod", "path": info.path, "mode": (info.mode & 0o7777) & ~0o022},
                )
            )
        elif info.group_writable and info.scope != "project":
            problems.append(
                (Severity.WARN, f"{info.path}: group-writable (mode {format_mode(info.mode)})")
            )
            fixes.append(
                safe_fix(
                    f"fix-permissions-{_slug(info.path)}",
                    "Tighten config permissions",
                    f"Remove group write bit from {info.path}.",
                    {"type": "chmod", "path": info.path, "mode": (info.mode & 0o7777) & ~0o022},
                )
            )
        if info.scope == "user" and not info.writable:
            problems.append((Severity.WARN, f"{info.path}: user config is not writable"))
            fixes.append(
                manual_fix(
                    f"fix-config-not-writable-{_slug(info.path)}",
                    "Make user config writable",
                    f"Fix ownership/permissions so {info.path} is writable by the current user.",
                    command=f"chmod u+w {info.path}",
                )
            )

    # Check directory permissions along the config path (user dir specifically).
    cfg_dir = state.user_config_dir
    if cfg_dir and os.path.isdir(cfg_dir):
        st = safe_stat(cfg_dir)
        if st is not None:
            mode = st.st_mode & 0o7777
            details.append(f"user config dir {cfg_dir}: mode {format_mode(mode)}")
            if mode & 0o002:
                problems.append((Severity.WARN, f"config dir {cfg_dir} is world-writable"))
            if not os.access(cfg_dir, os.W_OK):
                problems.append((Severity.WARN, f"config dir {cfg_dir} is not writable"))
    elif cfg_dir:
        details.append(f"user config dir {cfg_dir}: not present")

    if checked == 0:
        return make_result(
            Severity.SKIP,
            "No config files to permission-check",
            details=details,
            data={"checked": 0, "user_config_dir": cfg_dir},
            skipped_reason="no config files exist",
        )
    if problems:
        severity = max((sev for sev, _ in problems), key=lambda s: s.rank)
        summary = next(msg for sev, msg in problems if sev is severity)
        return make_result(
            severity,
            summary,
            details=details + [msg for _sev, msg in problems],
            data={"checked": checked},
            fixes=fixes,
        )
    return make_result(
        Severity.PASS,
        f"Permissions look safe for {checked} config file(s)",
        details=details,
        data={"checked": checked},
        fixes=fixes,
    )


def check_env_vars(ctx: CheckContext) -> CheckResult:
    env = ctx.env
    details: list[str] = []
    warnings: list[str] = []
    failures: list[str] = []
    fixes = []
    seen_qwan: list[str] = []

    for name in sorted(env):
        if not name.startswith("QWAN_"):
            continue
        raw = env[name]
        seen_qwan.append(name)
        spec = ENV_SPECS.get(name)
        if spec is None:
            warnings.append(f"{name} is not a recognized QWAN variable")
            details.append(f"unknown {name}={_redact(name, raw)}")
            continue
        description, kind = spec
        valid, message = validate_env_value(name, raw, kind)
        display = _redact(name, raw)
        details.append(f"{name}={display} ({description}) [{message}]")
        if not valid:
            if name == "QWAN_CONFIG" and not os.path.exists(os.path.expanduser(raw)):
                failures.append(f"QWAN_CONFIG points to missing file: {raw}")
            elif kind == "positive_int" or kind == "positive_float" or kind == "log_level" or kind == "quant":
                warnings.append(f"{name}: {message}")
            elif kind == "bool":
                warnings.append(f"{name}: {message}")
            else:
                warnings.append(f"{name}: {message}")
            fixes.append(
                manual_fix(
                    f"fix-env-{name.lower()}",
                    f"Correct {name}",
                    f"{name} has an invalid value: {message}. {description}.",
                    command=f"unset {name}",
                )
            )
        if name == "QWAN_CONFIG" and not os.path.exists(os.path.expanduser(raw)):
            message_cfg = f"QWAN_CONFIG points to missing file: {raw}"
            if message_cfg not in failures:
                failures.append(message_cfg)
            fixes.append(
                manual_fix(
                    "fix-env-qwan-config-missing",
                    "Fix QWAN_CONFIG path",
                    message_cfg + ". Create the file at that path or unset QWAN_CONFIG.",
                    command="unset QWAN_CONFIG",
                )
            )
        if kind in {"path", "pathlist"} and name in {"QWAN_HOME", "QWAN_MODEL_DIR", "QWAN_BIN_DIR"}:
            path_value = os.path.expanduser(raw)
            if not os.path.exists(path_value):
                if name == "QWAN_HOME" and os.path.isdir(os.path.dirname(os.path.abspath(path_value))):
                    fixes.append(
                        safe_fix(
                            "fix-create-qwan-home",
                            "Create QWAN_HOME directory",
                            f"Create the configured QWAN_HOME directory at {path_value}.",
                            {"type": "mkdir", "path": path_value},
                        )
                    )
                warnings.append(f"{name} path does not exist yet: {path_value}")

    # Cross-variable conflicts.
    if "NO_COLOR" in env and "FORCE_COLOR" in env and env.get("FORCE_COLOR") not in {"", "0"}:
        warnings.append("NO_COLOR and FORCE_COLOR are both set; NO_COLOR wins")
    if "TERM" in env and env["TERM"].lower() == "dumb" and parse_bool(env.get("FORCE_COLOR", "")) is True:
        warnings.append("FORCE_COLOR is set while TERM=dumb")
    if ctx.env_flag("QWAN_OFFLINE") and ctx.options.network:
        warnings.append("QWAN_OFFLINE is set but --network was requested; network checks stay local-only")

    if not seen_qwan:
        details.append("no QWAN_* environment variables set; defaults are used")
        return make_result(
            Severity.PASS,
            "No QWAN environment overrides set; defaults apply",
            details=details,
            data={"variables": {}},
        )

    data_vars: dict[str, Any] = {
        name: {"known": name in ENV_SPECS, "value": _redact(name, env[name])}
        for name in seen_qwan
    }
    if failures:
        return make_result(
            Severity.FAIL,
            failures[0],
            details=details + failures[1:],
            data={"variables": data_vars},
            fixes=fixes,
        )
    if warnings:
        return make_result(
            Severity.WARN,
            warnings[0],
            details=details + warnings,
            data={"variables": data_vars},
            fixes=fixes,
        )
    return make_result(
        Severity.PASS,
        f"{len(seen_qwan)} QWAN environment variable(s) validated",
        details=details,
        data={"variables": data_vars},
        fixes=fixes,
    )


def _redact(name: str, raw: str) -> str:
    lowered = name.lower()
    if any(token in lowered for token in ("token", "key", "secret", "password")):
        return "***redacted***"
    if len(raw) > 160:
        return raw[:157] + "..."
    return raw


def _slug(path: str) -> str:
    cleaned = "".join(ch if ch.isalnum() else "-" for ch in path)
    return cleaned.strip("-")[-64:] or "config"


DEFAULT_CONFIG_TOML = """\
# QWAN CLI configuration (generated by `qwan doctor --fix --apply`)
# Precedence: --config / QWAN_CONFIG > project > repo > user > defaults.

[general]
# log_level = "info"
# threads = 4
offline = false

[model]
# dir = "models"
# quant = "fp32"

[doctor]
# network = false
# deep_qbin = false
# strict = false
# timeout = 3.0

[ui]
# theme = "default"
# unicode = true
"""
