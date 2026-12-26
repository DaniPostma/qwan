"""Install health, PATH, disk space, and optional network checks."""

from __future__ import annotations

import importlib.metadata
import os
import shutil
import socket
import tempfile
from typing import Any, Optional
from urllib.parse import urlparse

from ..models import CheckContext, CheckResult, Severity
from ..paths import (
    find_executable,
    human_bytes,
    safe_stat,
    split_path_list,
)
from .common import make_result, manual_fix, safe_fix
from .native import model_search_dirs

FAIL_DISK_BYTES = 512 * 1024 * 1024
WARN_DISK_BYTES = 2 * 1024 * 1024 * 1024


def check_install_health(ctx: CheckContext) -> CheckResult:
    details: list[str] = []
    problems: list[tuple[Severity, str]] = []
    fixes = []
    data: dict[str, Any] = {"repo_root": ctx.repo_root, "repo_checks": {}, "installed": {}}

    repo = ctx.repo_root
    if repo:
        checks = {
            "cli/src": (os.path.isdir(os.path.join(repo, "cli", "src")), Severity.FAIL, "CLI source root"),
            "cli/pyproject.toml": (os.path.isfile(os.path.join(repo, "cli", "pyproject.toml")), Severity.WARN, "CLI packaging metadata"),
            "include/qbin": (os.path.isdir(os.path.join(repo, "include", "qbin")), Severity.WARN, "qbin public headers"),
            "qwan.pc": (os.path.isfile(os.path.join(repo, "qwan.pc.in")) or os.path.isfile(os.path.join(repo, "qwan.pc")), Severity.WARN, "pkg-config template"),
            "build/libqwan.a": (os.path.isfile(os.path.join(repo, "build", "libqwan.a")), Severity.WARN, "native runtime library"),
            "studio": (os.path.isdir(os.path.join(repo, "studio")), Severity.WARN, "local studio assets"),
        }
        for name, (present, severity, description) in checks.items():
            data["repo_checks"][name] = present
            details.append(f"{'ok  ' if present else 'miss'} {name} ({description})")
            if not present:
                problems.append((severity, f"{name} missing ({description})"))
                if name == "cli/pyproject.toml":
                    fixes.append(
                        manual_fix(
                            "fix-install-pyproject",
                            "Install CLI package metadata",
                            "cli/pyproject.toml is missing; reinstall or restore the CLI packaging files.",
                            command=f"cd {repo}/cli && python -m pip install -e .",
                        )
                    )
                elif name == "build/libqwan.a":
                    fixes.append(
                        manual_fix(
                            "fix-install-libqwan",
                            "Build libqwan",
                            "build/libqwan.a is missing; build the native library.",
                            command=f"cd {repo} && make -j",
                        )
                    )
    else:
        details.append("repository layout not found from current directory")

    # Installed CLI distribution metadata.
    installed_version = None
    for dist_name in ("qwan-cli", "qwan"):
        try:
            installed_version = importlib.metadata.version(dist_name)
            break
        except Exception:
            continue
    data["installed"]["distribution_version"] = installed_version
    if installed_version:
        details.append(f"installed distribution version: {installed_version}")
    else:
        details.append("no installed qwan-cli distribution metadata found")

    qwan_script = find_executable("qwan", ctx.env.get("PATH", ""))
    data["installed"]["qwan_script"] = qwan_script
    if qwan_script:
        details.append(f"qwan entry point: {qwan_script}")
    else:
        details.append("qwan console script not on PATH")
        problems.append((Severity.WARN, "qwan console script not found on PATH"))
        fixes.append(
            manual_fix(
                "fix-install-entrypoint",
                "Install the qwan console script",
                "Install the CLI in editable/standard mode so the `qwan` entry point is on PATH.",
                command="python -m pip install -e cli",
            )
        )

    if not repo and not installed_version:
        problems.append((Severity.FAIL, "no repository layout or installed qwan distribution detected"))
    elif not repo and installed_version:
        details.append("running from an installed distribution (source layout absent)")

    # Check that sibling CLI packages are importable when running from source.
    if repo:
        cli_src = os.path.join(repo, "cli", "src")
        for rel in ("commands", "design", "shell", "platform"):
            present = os.path.isdir(os.path.join(cli_src, rel))
            data["repo_checks"][f"cli/src/{rel}"] = present
            if not present:
                details.append(f"note: cli/src/{rel} not present yet")

    data["qwan_script"] = qwan_script
    data["installed_version"] = installed_version
    if problems:
        severity = max((sev for sev, _ in problems), key=lambda s: s.rank)
        summary = next(msg for sev, msg in problems if sev is severity)
        return make_result(
            severity,
            summary,
            details=details + [msg for _sev, msg in problems],
            data=data,
            fixes=fixes,
        )
    return make_result(
        Severity.PASS,
        "Installation layout is healthy",
        details=details,
        data=data,
        fixes=fixes,
    )


def check_path_environment(ctx: CheckContext) -> CheckResult:
    raw_path = ctx.env.get("PATH")
    details: list[str] = []
    warnings: list[str] = []
    failures: list[str] = []
    fixes = []
    if raw_path is None:
        return make_result(
            Severity.FAIL,
            "PATH environment variable is not set",
            details=["PATH is required to locate qwan and native binaries"],
            data={"path": None},
            fixes=[
                manual_fix(
                    "fix-path-unset",
                    "Set PATH",
                    "Export a PATH including your Python environment and QWAN binary directory.",
                    command='export PATH="$HOME/.local/bin:$PATH"',
                )
            ],
        )
    if raw_path == "":
        return make_result(
            Severity.FAIL,
            "PATH is empty",
            details=["PATH contains no directories"],
            data={"path": raw_path},
            fixes=[
                manual_fix(
                    "fix-path-empty",
                    "Set PATH",
                    "Export a PATH including your Python environment and QWAN binary directory.",
                    command='export PATH="$HOME/.local/bin:$PATH"',
                )
            ],
        )

    entries = raw_path.split(os.pathsep)
    nonempty = [e for e in entries if e]
    empty_count = len(entries) - len(nonempty)
    if empty_count:
        warnings.append(f"PATH contains {empty_count} empty segment(s) (implicit current directory)")
    if len(nonempty) != len(set(os.path.normcase(os.path.abspath(os.path.expanduser(e))) for e in nonempty)):
        warnings.append("PATH contains duplicate directories")

    missing_dirs: list[str] = []
    non_dirs: list[str] = []
    for entry in nonempty:
        expanded = os.path.expanduser(entry)
        if not os.path.exists(expanded):
            missing_dirs.append(entry)
        elif not os.path.isdir(expanded):
            non_dirs.append(entry)
    if missing_dirs:
        warnings.append(f"{len(missing_dirs)} PATH entr(y/ies) do not exist")
        details.extend(f"missing PATH dir: {d}" for d in missing_dirs[:10])
    if non_dirs:
        warnings.append(f"{len(non_dirs)} PATH entr(y/ies) are not directories")
        details.extend(f"non-directory PATH entry: {d}" for d in non_dirs[:10])

    qwan_bins = {}
    for name in ("qwan", "qwan-compile", "qwan-run", "qwan-train"):
        found = find_executable(name, raw_path)
        qwan_bins[name] = found
        details.append(f"{name}: {found or 'not on PATH'}")
    if not any(qwan_bins.values()):
        warnings.append("no qwan executables found on PATH")
        fixes.append(
            manual_fix(
                "fix-path-add-qwan",
                "Add qwan to PATH",
                "Install the CLI and/or add the native build directory to PATH.",
                command='export PATH="$HOME/.local/bin:$PATH"',
            )
        )
    if warnings:
        return make_result(
            Severity.WARN,
            warnings[0],
            details=details + warnings,
            data={
                "entry_count": len(entries),
                "empty_segments": empty_count,
                "missing_dirs": missing_dirs,
                "non_dirs": non_dirs,
                "binaries": qwan_bins,
            },
            fixes=fixes,
        )
    return make_result(
        Severity.PASS,
        f"PATH is well-formed ({len(nonempty)} directories)",
        details=details,
        data={"entry_count": len(entries), "binaries": qwan_bins},
        fixes=fixes,
    )


def check_disk_space(ctx: CheckContext) -> CheckResult:
    home = ctx.env.get("HOME") or os.path.expanduser("~")
    candidates: list[tuple[str, str]] = [(ctx.cwd, "cwd")]
    if ctx.repo_root:
        candidates.append((ctx.repo_root, "repo"))
    candidates.append((home, "home"))
    candidates.append((tempfile.gettempdir(), "tmp"))
    if ctx.config.user_config_dir:
        parent = os.path.dirname(ctx.config.user_config_dir)
        candidates.append((parent, "config-parent"))
    for path, _source in model_search_dirs(ctx):
        candidates.append((path, "model-dir"))

    seen_devices: set[tuple[int, int]] = set()
    seen_paths: set[str] = set()
    checks: list[dict[str, Any]] = []
    details: list[str] = []
    fixes = []
    worst = Severity.PASS
    worst_summary = ""

    for path, label in candidates:
        if not path or not os.path.isdir(path):
            continue
        norm = os.path.normcase(os.path.abspath(path))
        if norm in seen_paths:
            continue
        seen_paths.add(norm)
        try:
            usage = shutil.disk_usage(path)
            st = os.stat(path)
        except OSError as exc:
            details.append(f"{label} {path}: stat failed: {exc}")
            continue
        dev_key = (st.st_dev,)
        # Check every distinct path for writability but report each mount once.
        mount_key = getattr(st, "st_dev", None)
        writable = os.access(path, os.W_OK)
        entry = {
            "path": path,
            "label": label,
            "total": usage.total,
            "used": usage.used,
            "free": usage.free,
            "percent_free": round(100.0 * usage.free / usage.total, 2) if usage.total else 0.0,
            "writable": writable,
            "device": mount_key,
        }
        checks.append(entry)
        details.append(
            f"{label:13s} {path}: {human_bytes(usage.free)} free of "
            f"{human_bytes(usage.total)} ({entry['percent_free']}%)"
            + ("" if writable else " [NOT WRITABLE]")
        )
        sev = Severity.PASS
        msg = ""
        if usage.free < FAIL_DISK_BYTES:
            sev = Severity.FAIL
            msg = f"critically low disk space at {path}: {human_bytes(usage.free)} free"
        elif usage.free < WARN_DISK_BYTES:
            sev = Severity.WARN
            msg = f"low disk space at {path}: {human_bytes(usage.free)} free"
        elif not writable:
            sev = Severity.WARN
            msg = f"directory not writable: {path}"
        if sev is not Severity.PASS and sev.rank > worst.rank:
            worst = sev
            worst_summary = msg
        if msg and (sev is Severity.FAIL or not writable):
            fixes.append(
                manual_fix(
                    f"fix-disk-{_slug(path)}",
                    "Free disk space or fix permission",
                    msg + ". Remove stale qbin/checkpoint artifacts or choose another directory.",
                )
            )

    if not checks:
        return make_result(
            Severity.SKIP,
            "No existing directories available for disk-space measurement",
            details=details,
            data={"checks": checks},
            skipped_reason="no measurable paths",
        )
    data = {"checks": checks, "thresholds": {"warn": WARN_DISK_BYTES, "fail": FAIL_DISK_BYTES}}
    if worst is Severity.PASS:
        min_free = min(item["free"] for item in checks)
        return make_result(
            Severity.PASS,
            f"Disk space healthy (minimum {human_bytes(min_free)} free)",
            details=details,
            data=data,
            fixes=fixes,
        )
    return make_result(worst, worst_summary, details=details, data=data, fixes=fixes)


def check_network_optional(ctx: CheckContext) -> CheckResult:
    enabled = bool(ctx.options.network) or ctx.env_flag("QWAN_DOCTOR_NETWORK")
    if not enabled:
        return make_result(
            Severity.SKIP,
            "Network checks are opt-in and were not run",
            details=[
                "pass --network (or set QWAN_DOCTOR_NETWORK=1) to check loopback only",
                "QWAN never contacts hosted model/inference services",
            ],
            data={"network_enabled": False},
            skipped_reason="network checks disabled (opt-in with --network)",
        )
    details: list[str] = []
    failures: list[str] = []
    warnings: list[str] = []
    checks: dict[str, Any] = {}

    # Loopback name resolution.
    try:
        infos = socket.getaddrinfo("localhost", None)
        checks["localhost_resolves"] = True
        details.append(f"localhost resolves to {len(infos)} address record(s)")
    except OSError as exc:
        checks["localhost_resolves"] = False
        failures.append(f"localhost resolution failed: {exc}")
        details.append(f"localhost resolution failed: {exc}")

    # Local ephemeral TCP bind/connect (no outbound traffic).
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
            server.bind(("127.0.0.1", 0))
            server.listen(1)
            port = server.getsockname()[1]
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
                client.settimeout(max(0.2, min(2.0, float(ctx.options.timeout or 2.0))))
                client.connect(("127.0.0.1", port))
            conn, _addr = server.accept()
            conn.close()
        checks["loopback_tcp"] = True
        details.append(f"loopback TCP bind/connect ok on 127.0.0.1:{port}")
    except OSError as exc:
        checks["loopback_tcp"] = False
        failures.append(f"loopback TCP test failed: {exc}")
        details.append(f"loopback TCP test failed: {exc}")

    # Optional user-specified local endpoint is only probed when it is loopback.
    endpoint = ctx.env.get("QWAN_ENDPOINT") or ctx.env.get("QWAN_SERVER_URL")
    if endpoint:
        parsed = urlparse(endpoint)
        host = (parsed.hostname or "").lower()
        if host in {"localhost", "127.0.0.1", "::1"}:
            details.append(f"local endpoint configured: {endpoint} (not probed beyond syntax)")
            checks["endpoint_loopback"] = True
        else:
            warnings.append(
                f"configured endpoint is not loopback and was not probed: {endpoint}"
            )
            checks["endpoint_loopback"] = False
            details.append(f"endpoint skipped (non-loopback): {endpoint}")
    if ctx.env_flag("QWAN_OFFLINE"):
        details.append("QWAN_OFFLINE is set; only loopback checks were performed")

    data = {"network_enabled": True, "checks": checks, "offline": ctx.env_flag("QWAN_OFFLINE")}
    if failures:
        return make_result(
            Severity.FAIL,
            "; ".join(failures),
            details=details + failures,
            data=data,
            fixes=[
                manual_fix(
                    "fix-network-loopback",
                    "Check local networking stack",
                    "Loopback networking failed; verify the host network stack and firewall rules.",
                )
            ],
        )
    if warnings:
        return make_result(
            Severity.WARN,
            warnings[0],
            details=details + warnings,
            data=data,
        )
    return make_result(
        Severity.PASS,
        "Loopback networking works (optional network check)",
        details=details,
        data=data,
    )


def _slug(path: str) -> str:
    cleaned = "".join(ch if ch.isalnum() else "-" for ch in path)
    return cleaned.strip("-")[-64:] or "path"
