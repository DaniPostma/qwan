"""Native binary and model directory checks."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any, Optional

from ..models import CheckContext, CheckResult, Severity
from ..paths import (
    find_executable,
    human_bytes,
    is_executable_file,
    split_path_list,
    unique_paths,
)
from .common import make_result, manual_fix, safe_fix

REQUIRED_BINARIES = ("qwan-compile", "qwan-run")
OPTIONAL_BINARIES = ("qwan-train",)
ALL_BINARIES = REQUIRED_BINARIES + OPTIONAL_BINARIES


def binary_search_dirs(ctx: CheckContext) -> list[tuple[str, str]]:
    """Return ordered ``(directory, source)`` candidates for native binaries.

    Resolution precedence: QWAN_BIN_DIR, PATH, repo build dir, repo root,
    install prefixes, then user-local bin directories.
    """

    dirs: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(path: str, source: str) -> None:
        if not path:
            return
        expanded = os.path.abspath(os.path.expanduser(path))
        key = os.path.normcase(expanded)
        if key in seen:
            return
        seen.add(key)
        dirs.append((expanded, source))

    for entry in split_path_list(ctx.env.get("QWAN_BIN_DIR")):
        add(entry, "QWAN_BIN_DIR")
    for entry in split_path_list(ctx.env.get("PATH", "")):
        add(entry, "PATH")
    prefix = _config_path_value(ctx.config.effective, ("bin", "prefix"))
    if isinstance(prefix, str) and prefix:
        add(os.path.join(os.path.expanduser(prefix), "bin"), "config:bin.prefix")
    for entry in _config_path_list(ctx.config.effective, ("bin", "dir"), ("bin", "dirs")):
        add(entry, "config:bin.dir")
    if ctx.repo_root:
        add(os.path.join(ctx.repo_root, "build"), "repo:build")
        add(os.path.join(ctx.repo_root, "bin"), "repo:bin")
        add(ctx.repo_root, "repo:root")
        add(os.path.join(ctx.repo_root, "cli", "bin"), "repo:cli-bin")
    home = ctx.env.get("HOME") or os.path.expanduser("~")
    add(os.path.join(home, ".local", "bin"), "user-local")
    add("/usr/local/bin", "system")
    add("/opt/qwan/bin", "system")
    add("/usr/bin", "system")
    return dirs


def locate_binary(name: str, ctx: CheckContext) -> list[dict[str, str]]:
    """Return all executable occurrences of *name* in precedence order."""

    candidates: list[dict[str, str]] = []
    seen_real: set[str] = set()
    for directory, source in binary_search_dirs(ctx):
        for candidate_name in (name, name + ".exe") if os.name == "nt" else (name,):
            path = os.path.join(directory, candidate_name)
            if not os.path.exists(path):
                continue
            real = os.path.realpath(path)
            if real in seen_real:
                continue
            seen_real.add(real)
            candidates.append(
                {
                    "path": path,
                    "realpath": real,
                    "source": source,
                    "executable": is_executable_file(path),
                }
            )
    return candidates


def _binary_kind(path: str) -> str:
    try:
        with open(path, "rb") as handle:
            head = handle.read(4)
    except OSError:
        return "unreadable"
    if head == b"\x7fELF":
        return "elf"
    if head[:2] == b"MZ":
        return "pe"
    if head[:2] == b"#!":
        return "script"
    return "unknown"


def _probe_version(path: str, ctx: CheckContext) -> Optional[str]:
    if not is_executable_file(path):
        return None
    timeout = max(0.2, float(ctx.options.timeout or 3.0))
    try:
        proc = subprocess.run(
            [path, "--version"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=dict(ctx.env),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    output = ((proc.stdout or "") + " " + (proc.stderr or "")).strip().splitlines()
    if not output:
        return None
    first = output[0].strip()
    return first[:160] if first else None


def _check_one_binary(name: str, required: bool, ctx: CheckContext) -> tuple[Severity, str, list[str], dict[str, Any], list]:
    found = locate_binary(name, ctx)
    fixes = []
    if not found:
        severity = Severity.FAIL if required else Severity.WARN
        summary = (
            f"{name} not found on PATH, QWAN_BIN_DIR, or repository build directory"
        )
        details = [f"searched sources: {', '.join(sorted({src for _d, src in binary_search_dirs(ctx)}))}"]
        command = "make compiler run" if ctx.repo_root else "see docs/DEPENDENCY.md"
        fixes.append(
            manual_fix(
                f"fix-binary-{name}",
                f"Build or install {name}",
                f"Build {name} with the repository Makefile/CMake, or install QWAN "
                f"and ensure {name} is on PATH or in QWAN_BIN_DIR.",
                command=command,
            )
        )
        return severity, summary, details, {"name": name, "required": required, "found": []}, fixes

    chosen = found[0]
    severity = Severity.PASS
    details = []
    for idx, item in enumerate(found):
        marker = "selected" if idx == 0 else "shadowed"
        details.append(
            f"{marker}: {item['path']} (source={item['source']}, "
            f"executable={item['executable']})"
        )
    path = chosen["path"]
    size = 0
    try:
        size = os.path.getsize(path)
    except OSError:
        pass
    kind = _binary_kind(path)
    version = _probe_version(path, ctx)
    data: dict[str, Any] = {
        "name": name,
        "required": required,
        "selected": chosen,
        "found": found,
        "size": size,
        "kind": kind,
        "version": version,
    }

    if not chosen["executable"]:
        severity = Severity.WARN
        fixes.append(
            manual_fix(
                f"fix-binary-permission-{name}",
                f"Make {name} executable",
                f"Add the executable bit to {path}.",
                command=f"chmod +x {path}",
            )
        )
        return (
            severity,
            f"{name} found at {path} but is not executable",
            details,
            data,
            fixes,
        )
    if size == 0:
        severity = Severity.WARN
        fixes.append(
            manual_fix(
                f"fix-binary-empty-{name}",
                f"Rebuild empty {name}",
                f"{path} is zero bytes; rebuild or reinstall it.",
            )
        )
        return severity, f"{name} at {path} is empty", details, data, fixes
    if kind == "unknown":
        details.append(f"warning: {path} is not a recognized ELF/PE/script executable")
    details.append(
        f"size={human_bytes(size)} kind={kind} version={version or 'unknown'}"
    )
    return (
        severity,
        f"{name} available at {path}" + (f" ({version})" if version else ""),
        details,
        data,
        fixes,
    )


def check_native_binaries(ctx: CheckContext) -> CheckResult:
    sub_results: list[tuple[Severity, str, list[str], dict[str, Any], list]] = []
    all_details: list[str] = []
    binaries: dict[str, Any] = {}
    fixes = []
    for name in ALL_BINARIES:
        required = name in REQUIRED_BINARIES
        sev, summary, details, data, local_fixes = _check_one_binary(name, required, ctx)
        sub_results.append((sev, summary, details, data, local_fixes))
        binaries[name] = data
        all_details.append(f"{name}: [{sev.value}] {summary}")
        all_details.extend(f"  {line}" for line in details)
        fixes.extend(local_fixes)

    # Legacy helper presence is informational only.
    legacy = locate_binary("qwan-engine-bridge", ctx)
    if legacy:
        all_details.append(
            f"note: legacy helper found at {legacy[0]['path']} (not used by v2 CLI)"
        )

    severity = Severity.most_severe(sev for sev, *_ in sub_results)
    missing = [name for name in ALL_BINARIES if not binaries[name].get("found")]
    if severity is Severity.PASS:
        summary = "Native binaries found: " + ", ".join(ALL_BINARIES)
    elif severity is Severity.FAIL:
        summary = "Missing required native binary: " + ", ".join(
            name for name in REQUIRED_BINARIES if name in missing
        )
    elif severity is Severity.WARN:
        summary = "Native binaries present with warnings" + (
            f"; missing optional: {', '.join(missing)}" if missing else ""
        )
    else:
        summary = "No native binaries discovered"
    return make_result(
        severity,
        summary,
        details=all_details,
        data={"binaries": binaries},
        fixes=fixes,
    )


def model_search_dirs(ctx: CheckContext) -> list[tuple[str, str]]:
    dirs: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(path: str, source: str, force: bool = False) -> None:
        if not path:
            return
        expanded = os.path.abspath(os.path.expanduser(path))
        key = os.path.normcase(expanded)
        if key in seen:
            return
        seen.add(key)
        dirs.append((expanded, source))

    for entry in ctx.options.model_dirs:
        add(entry, "cli:--model-dir")
    for entry in split_path_list(ctx.env.get("QWAN_MODEL_DIR")):
        add(entry, "QWAN_MODEL_DIR")
    for entry in _config_path_list(ctx.config.effective, ("model", "dir"), ("model", "dirs")):
        add(entry, "config:model.dir")
    for entry in _config_path_list(ctx.config.effective, ("paths", "models")):
        add(entry, "config:paths.models")
    if ctx.repo_root:
        add(os.path.join(ctx.repo_root, "models"), "repo:models")
    home = ctx.env.get("HOME") or os.path.expanduser("~")
    add(os.path.join(home, ".qwan", "models"), "user:.qwan/models")
    xdg_data = ctx.env.get("XDG_DATA_HOME")
    if xdg_data:
        add(os.path.join(os.path.expanduser(xdg_data), "qwan", "models"), "xdg:models")
    add(os.path.join(home, ".local", "share", "qwan", "models"), "user:share/models")
    return dirs


def _scan_dir(path: str, max_entries: int = 4000) -> dict[str, Any]:
    stats: dict[str, Any] = {
        "path": path,
        "readable": os.access(path, os.R_OK),
        "entries": 0,
        "files": 0,
        "qbin_files": 0,
        "bytes": 0,
        "truncated": False,
    }
    if not stats["readable"]:
        return stats
    stack = [path]
    root_depth = path.rstrip(os.sep).count(os.sep)
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    stats["entries"] += 1
                    if stats["entries"] > max_entries:
                        stats["truncated"] = True
                        stack.clear()
                        break
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            depth = entry.path.rstrip(os.sep).count(os.sep) - root_depth
                            if depth < 4:
                                stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=True):
                            stats["files"] += 1
                            name = entry.name.lower()
                            if name.endswith(".qbin"):
                                stats["qbin_files"] += 1
                            stats["bytes"] += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return stats


def check_model_dirs(ctx: CheckContext) -> CheckResult:
    candidates = model_search_dirs(ctx)
    details: list[str] = []
    fixes = []
    scanned: list[dict[str, Any]] = []
    existing = 0
    populated = 0
    unreadable = 0
    for path, source in candidates:
        if not os.path.isdir(path):
            details.append(f"missing  {path} (source={source})")
            continue
        existing += 1
        info = _scan_dir(path)
        info["source"] = source
        scanned.append(info)
        if info["readable"]:
            details.append(
                f"present  {path} (source={source}, files={info['files']}, "
                f"qbin={info['qbin_files']}, size={human_bytes(info['bytes'])}"
                + (", truncated scan" if info["truncated"] else "")
                + ")"
            )
            if info["files"] > 0:
                populated += 1
        else:
            unreadable += 1
            details.append(f"present  {path} (source={source}, NOT READABLE)")

    if existing == 0 or populated == 0:
        # Offer safe mkdir for conventional defaults.
        for path, source in candidates:
            if source in {"repo:models", "user:.qwan/models"} and not os.path.exists(path):
                fixes.append(
                    safe_fix(
                        f"fix-mkdir-models-{_slug(path)}",
                        "Create model directory",
                        f"Create conventional model directory {path}.",
                        {"type": "mkdir", "path": path},
                    )
                )
        if existing == 0:
            return make_result(
                Severity.WARN,
                "No model directories exist",
                details=details
                + ["Set QWAN_MODEL_DIR or place local model files under ./models"],
                data={"candidates": [{"path": p, "source": s} for p, s in candidates], "scanned": scanned},
                fixes=fixes,
            )
        return make_result(
            Severity.WARN,
            f"{existing} model directory(ies) exist but contain no model files",
            details=details
            + ["Populate ./models or set QWAN_MODEL_DIR to a directory containing .qbin models"],
            data={"candidates": [{"path": p, "source": s} for p, s in candidates], "scanned": scanned},
            fixes=fixes,
        )
    if unreadable:
        return make_result(
            Severity.WARN,
            f"{unreadable} model directory(ies) are not readable",
            details=details,
            data={"scanned": scanned},
            fixes=fixes,
        )
    total_qbin = sum(item["qbin_files"] for item in scanned)
    total_bytes = sum(item["bytes"] for item in scanned)
    return make_result(
        Severity.PASS,
        f"{populated} populated model directory(ies), {total_qbin} qbin file(s), {human_bytes(total_bytes)}",
        details=details,
        data={"candidates": [{"path": p, "source": s} for p, s in candidates], "scanned": scanned},
        fixes=fixes,
    )


def _config_path_value(effective: dict[str, Any], dotted: tuple[str, ...]) -> Any:
    node: Any = effective
    for key in dotted:
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def _config_path_list(effective: dict[str, Any], *dotted_keys: tuple[str, ...]) -> list[str]:
    out: list[str] = []
    for dotted in dotted_keys:
        value = _config_path_value(effective, dotted)
        if isinstance(value, str) and value:
            out.append(value)
        elif isinstance(value, (list, tuple)):
            out.extend(str(v) for v in value if v)
    return out


def _slug(path: str) -> str:
    cleaned = "".join(ch if ch.isalnum() else "-" for ch in path)
    return cleaned.strip("-")[-64:] or "path"
