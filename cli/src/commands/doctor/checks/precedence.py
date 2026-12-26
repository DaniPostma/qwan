"""Precedence-conflict checks for binaries, configuration, and environment."""

from __future__ import annotations

import os
from typing import Any

from ..models import CheckContext, CheckResult, Severity
from ..paths import find_executable
from .common import make_result
from .native import REQUIRED_BINARIES, locate_binary


def check_binary_precedence(ctx: CheckContext) -> CheckResult:
    details: list[str] = []
    warnings: list[str] = []
    multiples: dict[str, list[dict[str, str]]] = {}
    for name in ("qwan", "qwan-compile", "qwan-run", "qwan-train"):
        if name == "qwan":
            found_path = find_executable("qwan", ctx.env.get("PATH", ""))
            found = (
                [{"path": found_path, "realpath": os.path.realpath(found_path), "source": "PATH", "executable": True}]
                if found_path
                else []
            )
        else:
            found = locate_binary(name, ctx)
        if len(found) > 1:
            multiples[name] = found
            chosen = found[0]
            details.append(
                f"{name}: {len(found)} copies; effective={chosen['path']} "
                f"({chosen['source']}); resolution order QWAN_BIN_DIR > PATH > config > repo > system"
            )
            for item in found[1:]:
                details.append(f"  shadowed {item['path']} ({item['source']})")
            warnings.append(
                f"{name} resolves to {chosen['path']} but {len(found) - 1} shadowed copy(ies) exist"
            )
        elif len(found) == 1:
            details.append(f"{name}: {found[0]['path']} ({found[0]['source']})")

    # Detect a PATH qwan script pointing outside the repo build tree.
    qwan_script = find_executable("qwan", ctx.env.get("PATH", ""))
    if qwan_script and ctx.repo_root:
        repo_build = os.path.abspath(os.path.join(ctx.repo_root, "build"))
        repo_cli = os.path.abspath(os.path.join(ctx.repo_root, "cli"))
        if not (
            os.path.realpath(qwan_script).startswith(os.path.realpath(repo_build))
            or os.path.realpath(qwan_script).startswith(os.path.realpath(repo_cli))
        ):
            details.append(
                f"note: PATH qwan ({qwan_script}) is outside repo build/cli "
                f"({ctx.repo_root}); installed copy wins over source tree"
            )

    data: dict[str, Any] = {
        "resolution_order": [
            "QWAN_BIN_DIR",
            "PATH",
            "config:bin.prefix",
            "config:bin.dir",
            "repo:build",
            "repo:bin",
            "repo:root",
            "repo:cli-bin",
            "user-local",
            "system",
        ],
        "multiples": multiples,
        "required": list(REQUIRED_BINARIES),
    }
    if warnings:
        return make_result(
            Severity.WARN,
            warnings[0],
            details=details + warnings,
            data=data,
        )
    if not any("(" in line for line in details):
        return make_result(
            Severity.SKIP,
            "No qwan binaries available to compare precedence",
            details=details,
            data=data,
            skipped_reason="no binaries found",
        )
    return make_result(
        Severity.PASS,
        "No shadowed qwan binaries detected",
        details=details,
        data=data,
    )


def check_config_precedence(ctx: CheckContext) -> CheckResult:
    state = ctx.config
    details: list[str] = []
    warnings: list[str] = []
    order_high_to_low = [f"{f.scope}:{f.path}" for f in state.files]
    details.append(
        "config precedence (highest first): " + (" > ".join(order_high_to_low) if order_high_to_low else "defaults")
    )
    details.append("rule: explicit/env QWAN_CONFIG > cwd project files > repo files > user config")
    if state.conflicts:
        warnings.append(
            f"{len(state.conflicts)} key(s) defined differently across config files"
        )
        details.extend(f"conflict: {c}" for c in state.conflicts)
    if state.env_overrides:
        shadowed: list[str] = []
        effective = state.effective
        for dotted, raw in sorted(state.env_overrides.items()):
            origin = state.origins.get(dotted)
            if origin and origin != "env":
                shadowed.append(f"{dotted} (file {os.path.basename(origin)} shadowed by env={raw!r})")
        if shadowed:
            warnings.append(f"{len(shadowed)} config key(s) overridden by environment")
            details.extend(f"override: {line}" for line in shadowed)
        details.append(
            "env overrides: "
            + ", ".join(f"{k}={v!r}" for k, v in sorted(state.env_overrides.items()))
        )
    if state.parser_backend == "unavailable" and any(f.exists for f in state.files):
        warnings.append("config files present but no TOML parser is available")
    data = {
        "precedence": order_high_to_low,
        "conflicts": list(state.conflicts),
        "env_overrides": dict(state.env_overrides),
        "origins": dict(state.origins),
        "parser_backend": state.parser_backend,
    }
    if warnings:
        return make_result(Severity.WARN, warnings[0], details=details, data=data)
    return make_result(
        Severity.PASS,
        "No configuration precedence conflicts",
        details=details,
        data=data,
    )


def check_env_precedence(ctx: CheckContext) -> CheckResult:
    env = ctx.env
    details: list[str] = []
    warnings: list[str] = []
    no_color = env.get("NO_COLOR")
    force_color = env.get("FORCE_COLOR")
    term = env.get("TERM", "")
    if no_color is not None and force_color is not None and force_color not in {"", "0"}:
        warnings.append("NO_COLOR overrides FORCE_COLOR")
        details.append(f"NO_COLOR={no_color!r} vs FORCE_COLOR={force_color!r}")
    if term.lower() == "dumb" and force_color not in {None, "", "0"}:
        warnings.append("TERM=dumb conflicts with FORCE_COLOR")
    if env.get("QWAN_OFFLINE") and (ctx.options.network or ctx.env_flag("QWAN_DOCTOR_NETWORK")):
        warnings.append("QWAN_OFFLINE conflicts with requested network checks (network checks limited to loopback)")
    explicit_config = env.get("QWAN_CONFIG")
    if explicit_config:
        path = os.path.abspath(os.path.expanduser(explicit_config))
        if not os.path.exists(path):
            warnings.append(f"QWAN_CONFIG missing: {path}")
        else:
            details.append(f"QWAN_CONFIG overrides other config files: {path}")
    if env.get("QWAN_HOME"):
        details.append(f"QWAN_HOME set: {os.path.expanduser(env['QWAN_HOME'])}")
    if env.get("QWAN_MODEL_DIR"):
        details.append(f"QWAN_MODEL_DIR set: {env['QWAN_MODEL_DIR']}")
    if env.get("QWAN_BIN_DIR"):
        details.append(f"QWAN_BIN_DIR set: {env['QWAN_BIN_DIR']}")
    if env.get("QWAN_THREADS") and env.get("OMP_NUM_THREADS"):
        details.append(
            f"QWAN_THREADS={env['QWAN_THREADS']} takes precedence over OMP_NUM_THREADS={env['OMP_NUM_THREADS']}"
        )
    data = {
        "no_color": no_color,
        "force_color": force_color,
        "term": term,
        "offline": bool(env.get("QWAN_OFFLINE")),
        "network_requested": bool(ctx.options.network or ctx.env_flag("QWAN_DOCTOR_NETWORK")),
        "explicit_config": explicit_config,
    }
    if warnings:
        return make_result(Severity.WARN, warnings[0], details=details + warnings, data=data)
    return make_result(
        Severity.PASS,
        "No conflicting environment overrides",
        details=details or ["no precedence-relevant environment variables set"],
        data=data,
    )
