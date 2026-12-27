"""Full-stack diagnostics for ``qwan-studio doctor``.

Checks are grouped to mirror the installer, runtime, studio, configuration,
completions, PATH, models, and index layers.  Each check is defensive: an
unexpected exception becomes a failed check rather than a crash.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import time
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from .manifest import discover_manifests, parse_manifest_file, sha256_file
from .models import (
    CheckResult,
    HealthReport,
    Status,
    utc_now,
)
from .paths import (
    bin_dir,
    cache_dir,
    completion_candidates,
    config_dir,
    config_file_candidates,
    data_dir,
    env_bool,
    home_dir,
    is_executable,
    is_file,
    is_within,
    logs_dir,
    model_dirs,
    norm,
    path_exists,
    path_size,
    qwan_home,
    shell_rc_candidates,
    state_dir,
    studio_asset_dirs,
    studio_asset_roots_for_check,
    studio_onboarding_marker_path,
    studio_onboarding_state_path,
    studio_settings_path,
    studio_shell_state_path,
    studio_command_state_path,
    toolchain_root,
    writable,
)
from .report import export_report
from .rollback import RollbackManager, file_lock
from .version import Version, channel_allows_version, detect_local_version, detect_platform, normalize_channel


GROUP_ORDER: tuple[str, ...] = (
    "installer",
    "runtime",
    "studio",
    "config",
    "completions",
    "path",
    "models",
    "indexes",
)


@dataclass
class DoctorContext:
    env: Mapping[str, str]
    workspace: str
    verbose: bool = False
    manifest_paths: list[str] = field(default_factory=list)
    extra_paths: list[str] = field(default_factory=list)

    @property
    def workspace_path(self) -> Path:
        return Path(self.workspace).expanduser()


@dataclass
class DoctorCheck:
    id: str
    group: str
    title: str
    fn: Callable[[DoctorContext], Any]
    order: int = 100
    tags: tuple[str, ...] = ()


class DoctorRegistry:
    """Small registry matching the commands.doctor extension pattern."""

    def __init__(self) -> None:
        self._checks: dict[str, DoctorCheck] = {}

    def register(
        self,
        check_id: str,
        fn: Callable[[DoctorContext], Any],
        *,
        group: str,
        title: str = "",
        order: int = 100,
        tags: Sequence[str] = (),
        replace: bool = False,
    ) -> DoctorCheck:
        if check_id in self._checks and not replace:
            raise ValueError(f"doctor check already registered: {check_id!r}")
        check = DoctorCheck(
            id=check_id,
            group=group,
            title=title or check_id.replace(".", " ").title(),
            fn=fn,
            order=order,
            tags=tuple(tags),
        )
        self._checks[check_id] = check
        return check

    def unregister(self, check_id: str) -> bool:
        return self._checks.pop(check_id, None) is not None

    def get(self, check_id: str) -> Optional[DoctorCheck]:
        return self._checks.get(check_id)

    def list(self, group: Optional[str] = None) -> list[DoctorCheck]:
        values = list(self._checks.values())
        if group:
            values = [item for item in values if item.group == group]
        return sorted(values, key=lambda item: (GROUP_ORDER.index(item.group) if item.group in GROUP_ORDER else 99, item.order, item.id))

    def ids(self) -> list[str]:
        return [item.id for item in self.list()]


_DEFAULT_REGISTRY: Optional[DoctorRegistry] = None


def get_registry() -> DoctorRegistry:
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is None:
        _DEFAULT_REGISTRY = build_registry()
    return _DEFAULT_REGISTRY


def reset_registry() -> None:
    global _DEFAULT_REGISTRY
    _DEFAULT_REGISTRY = None


def register_check(
    check_id: str,
    fn: Callable[[DoctorContext], Any],
    *,
    group: str,
    title: str = "",
    order: int = 100,
    tags: Sequence[str] = (),
    registry: Optional[DoctorRegistry] = None,
    replace: bool = False,
) -> DoctorCheck:
    return (registry or get_registry()).register(
        check_id, fn, group=group, title=title, order=order, tags=tags, replace=replace
    )


def check(
    check_id: str,
    *,
    group: str,
    title: str = "",
    order: int = 100,
    tags: Sequence[str] = (),
):
    def decorator(fn: Callable[[DoctorContext], Any]) -> Callable[[DoctorContext], Any]:
        register_check(check_id, fn, group=group, title=title, order=order, tags=tags)
        return fn

    return decorator


def _result(
    check_id: str,
    group: str,
    title: str,
    status: Status,
    summary: str,
    *,
    hints: Sequence[str] = (),
    details: Sequence[str] = (),
    data: Optional[Mapping[str, Any]] = None,
    fixable: bool = False,
) -> CheckResult:
    return CheckResult(
        id=check_id,
        group=group,
        title=title,
        status=status,
        summary=summary,
        hints=list(hints),
        details=list(details),
        data=dict(data or {}),
        fixable=fixable,
    )


def _parse_json_file(path: Path) -> tuple[Any, Optional[str]]:
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except FileNotFoundError:
        return None, "missing"
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return None, f"{type(exc).__name__}: {exc}"


def _parse_toml_file(path: Path) -> tuple[Any, Optional[str]]:
    raw: str
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, "missing"
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"{type(exc).__name__}: {exc}"
    try:
        import tomllib  # type: ignore

        return tomllib.loads(raw), None
    except ImportError:
        try:
            import tomli  # type: ignore

            return tomli.loads(raw), None
        except Exception:
            pass
    except Exception as exc:
        return None, f"invalid TOML: {exc}"
    # Defensive fallback parser: validate table headers and key=value lines.
    for number, line in enumerate(raw.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            continue
        if "=" not in stripped:
            return None, f"invalid TOML at line {number}: expected key = value"
    return {}, None


def _manifest_for_context(ctx: DoctorContext):
    manifests, warnings = discover_manifests(ctx.env, extra=ctx.manifest_paths)
    return manifests, warnings


def check_installer_manifest(ctx: DoctorContext) -> CheckResult:
    manifests, warnings = _manifest_for_context(ctx)
    if not manifests:
        return _result(
            "installer.manifest",
            "installer",
            "Install manifest",
            Status.WARN if not warnings else Status.FAIL,
            "no install manifest found" if not warnings else "install manifests could not be parsed",
            hints=[
                "install QWAN with scripts/install/install.sh or set QWAN_INSTALL_MANIFEST",
                "source checkouts can run without an install manifest",
            ],
            details=warnings,
            data={"manifests": [], "warnings": warnings},
        )
    issues: list[str] = list(warnings)
    details: list[str] = []
    versions: list[str] = []
    for manifest in manifests:
        details.append(f"{manifest.path} ({manifest.format}, version={manifest.version or 'unknown'})")
        if manifest.version:
            versions.append(manifest.version)
        if not manifest.files and not manifest.trees:
            issues.append(f"{manifest.path}: no managed files or trees recorded")
        if manifest.warnings:
            issues.extend(f"{manifest.path}: {item}" for item in manifest.warnings)
        for field_name, value in (
            ("bin_dir", manifest.bin_dir),
            ("data_dir", manifest.data_dir),
            ("config_dir", manifest.config_dir),
        ):
            if value and not os.path.isabs(value):
                issues.append(f"{manifest.path}: {field_name} is not absolute ({value})")
    status = Status.FAIL if issues else Status.OK
    summary = (
        f"{len(manifests)} manifest(s), version {', '.join(sorted(set(versions))) or 'unknown'}"
        if not issues
        else f"{len(manifests)} manifest(s) with {len(issues)} issue(s)"
    )
    return _result(
        "installer.manifest",
        "installer",
        "Install manifest",
        status,
        summary,
        hints=["re-run scripts/install/install.sh to regenerate the manifest"] if issues else (),
        details=details + issues,
        data={
            "manifests": [manifest.path for manifest in manifests],
            "versions": versions,
            "issues": issues,
        },
    )


def check_installer_layout(ctx: DoctorContext) -> CheckResult:
    manifests, warnings = _manifest_for_context(ctx)
    if not manifests:
        return _result(
            "installer.layout",
            "installer",
            "Installed payload",
            Status.SKIP,
            "no install manifest to validate",
            data={"missing": [], "present": 0},
        )
    missing: list[str] = []
    present = 0
    details: list[str] = []
    for manifest in manifests:
        for item in manifest.files:
            if item.kind == "symlink":
                exists = os.path.lexists(item.path)
            else:
                exists = os.path.isfile(item.path)
            if exists:
                present += 1
            else:
                missing.append(item.path)
        for tree in manifest.trees:
            if os.path.isdir(tree):
                present += 1
            else:
                missing.append(tree)
    if missing:
        status = Status.FAIL
        summary = f"{len(missing)} managed path(s) missing"
        hints = ["reinstall or repair the QWAN installation with scripts/install/install.sh"]
    else:
        status = Status.OK
        summary = f"{present} managed path(s) present"
        hints = []
    details.extend(f"missing: {path}" for path in missing[:20])
    if warnings:
        details.extend(warnings)
    return _result(
        "installer.layout",
        "installer",
        "Installed payload",
        status,
        summary,
        hints=hints,
        details=details,
        data={"missing": missing, "present": present, "warnings": warnings},
    )


def check_installer_command(ctx: DoctorContext) -> CheckResult:
    bdir = bin_dir(ctx.env)
    candidates = [bdir / "qwan", bdir / "qwan-studio", bdir / "qwan-studio-shell"]
    found = [str(path) for path in candidates if is_file(path)]
    executable = [str(path) for path in candidates if is_executable(path)]
    if not found:
        return _result(
            "installer.command",
            "installer",
            "Global command",
            Status.WARN,
            f"no qwan command in {bdir}",
            hints=[f"add {bdir} to PATH or run scripts/install/install.sh"],
            data={"bin_dir": str(bdir), "found": [], "executable": []},
        )
    not_exec = [path for path in found if path not in executable]
    status = Status.FAIL if not_exec else Status.OK
    summary = f"{len(executable)} executable, {len(not_exec)} non-executable"
    return _result(
        "installer.command",
        "installer",
        "Global command",
        status,
        summary,
        hints=["chmod +x the listed command or reinstall"] if not_exec else (),
        details=[f"missing executable bit: {path}" for path in not_exec],
        data={"bin_dir": str(bdir), "found": found, "executable": executable},
    )


def check_runtime_executables(ctx: DoctorContext) -> CheckResult:
    bdir = bin_dir(ctx.env)
    root = RollbackManager(env=ctx.env)
    current_bin = root.current_link / "bin"
    names = ("qwan-compile", "qwan-run", "qwan-train")
    found: dict[str, str] = {}
    missing: list[str] = []
    for name in names:
        for base in (bdir, current_bin, root.current_link):
            candidate = base / name
            if is_executable(candidate):
                found[name] = str(candidate)
                break
        else:
            missing.append(name)
    if missing:
        status = Status.WARN if len(found) >= 1 else Status.FAIL
        summary = f"missing runtime tool(s): {', '.join(missing)}"
        hints = [
            "run qwan-studio update --from <bundle> or qwan install --component runtime",
            "native tools are optional for source-only studio workflows",
        ]
    else:
        status = Status.OK
        summary = "qwan-compile, qwan-run, qwan-train found"
        hints = []
    return _result(
        "runtime.executables",
        "runtime",
        "Runtime executables",
        status,
        summary,
        hints=hints,
        details=[f"{name}: {path}" for name, path in sorted(found.items())],
        data={"found": found, "missing": missing},
    )


def check_runtime_toolchain(ctx: DoctorContext) -> CheckResult:
    manager = RollbackManager(env=ctx.env)
    state = manager.load_state()
    if not state.current_id:
        return _result(
            "runtime.toolchain",
            "runtime",
            "Managed toolchain",
            Status.WARN,
            "no managed toolchain install is active",
            hints=["install a local toolchain bundle with qwan-studio update --from DIR"],
            data=manager.path_info(),
        )
    target = manager.version_dir(state.current_id)
    current_ok = target.is_dir()
    pointer_ok = os.path.islink(manager.current_link) or manager.current_pointer.is_file()
    issues: list[str] = []
    if not current_ok:
        issues.append(f"current id {state.current_id!r} has no version directory")
    if not pointer_ok:
        issues.append("current pointer is missing")
    if state.previous_id:
        previous_dir = manager.version_dir(state.previous_id)
        if not previous_dir.is_dir():
            issues.append(f"rollback target {state.previous_id!r} is missing")
    status = Status.FAIL if issues else Status.OK
    summary = (
        f"active {state.current_id} ({state.current_version or 'unknown version'})"
        if not issues
        else f"{len(issues)} toolchain issue(s)"
    )
    return _result(
        "runtime.toolchain",
        "runtime",
        "Managed toolchain",
        status,
        summary,
        hints=["run qwan-studio update --rollback to switch to the previous install"] if issues else (),
        details=issues,
        data=manager.path_info(),
    )


def check_runtime_python(ctx: DoctorContext) -> CheckResult:
    current = sys.version_info
    ok = current >= (3, 10)
    details = [f"python {current.major}.{current.minor}.{current.micro}"]
    rich_ok = False
    textual_ok = False
    try:
        import rich  # noqa: F401

        rich_ok = True
    except Exception:
        pass
    try:
        import textual  # noqa: F401

        textual_ok = True
    except Exception:
        pass
    details.append(f"rich={'yes' if rich_ok else 'no'}, textual={'yes' if textual_ok else 'no'} (optional)")
    return _result(
        "runtime.python",
        "runtime",
        "Python runtime",
        Status.OK if ok else Status.FAIL,
        f"Python {current.major}.{current.minor}.{current.micro}",
        hints=["install Python 3.10 or newer"] if not ok else (),
        details=details,
        data={"ok": ok, "rich": rich_ok, "textual": textual_ok},
    )


def check_studio_assets(ctx: DoctorContext) -> CheckResult:
    candidates: list[tuple[str, str]] = []
    for path, label in studio_asset_roots_for_check(ctx.env):
        if path.is_dir():
            files = ["index.html", "studio/index.html", "bundle.js", "assets"]
            present = [name for name in files if (path / name).exists()]
            if present:
                candidates.append((str(path), label))
            elif any(path.iterdir()):
                candidates.append((str(path), label))
    if candidates:
        return _result(
            "studio.assets",
            "studio",
            "Studio assets",
            Status.OK,
            f"{len(candidates)} studio asset location(s) found",
            details=[f"{path} ({label})" for path, label in candidates],
            data={"assets": [{"path": path, "label": label} for path, label in candidates]},
        )
    return _result(
        "studio.assets",
        "studio",
        "Studio assets",
        Status.WARN,
        "no studio assets found",
        hints=["reinstall studio assets or run from a repository checkout"],
        data={"assets": []},
    )


def check_studio_state(ctx: DoctorContext) -> CheckResult:
    checks: list[tuple[str, Path, str]] = [
        ("shell", studio_shell_state_path(ctx.env), "json"),
        ("command", studio_command_state_path(ctx.env), "json"),
    ]
    found: list[str] = []
    problems: list[str] = []
    for label, path, kind in checks:
        if not path.is_file():
            continue
        found.append(str(path))
        data, error = _parse_json_file(path)
        if error:
            problems.append(f"{label} state {path}: {error}")
        elif not isinstance(data, Mapping):
            problems.append(f"{label} state {path}: root is not an object")
    if not found:
        return _result(
            "studio.state",
            "studio",
            "Studio state",
            Status.OK,
            "no studio state written yet",
            data={"paths": [], "problems": []},
        )
    status = Status.FAIL if problems else Status.OK
    return _result(
        "studio.state",
        "studio",
        "Studio state",
        status,
        f"{len(found)} state file(s), {len(problems)} invalid" if problems else f"{len(found)} state file(s) valid",
        hints=["move the corrupt state file aside; studio recreates defaults"] if problems else (),
        details=problems,
        data={"paths": found, "problems": problems},
    )


def check_studio_settings(ctx: DoctorContext) -> CheckResult:
    candidates = [
        (studio_settings_path(ctx.env), "studio settings"),
        (config_dir(ctx.env) / "config.toml", "user config"),
        (config_dir(ctx.env) / "config.json", "user config json"),
    ]
    found: list[str] = []
    problems: list[str] = []
    for path, label in candidates:
        if not path.is_file():
            continue
        found.append(str(path))
        if path.suffix.lower() == ".json":
            data, error = _parse_json_file(path)
        else:
            data, error = _parse_toml_file(path)
        if error:
            problems.append(f"{label} {path}: {error}")
        elif not isinstance(data, Mapping):
            problems.append(f"{label} {path}: root is not a table/object")
    if not found:
        return _result(
            "studio.settings",
            "studio",
            "Studio settings",
            Status.OK,
            "no settings overrides (defaults active)",
            data={"paths": [], "problems": []},
        )
    status = Status.FAIL if problems else Status.OK
    return _result(
        "studio.settings",
        "studio",
        "Studio settings",
        status,
        f"{len(found)} settings file(s), {len(problems)} invalid" if problems else f"{len(found)} settings file(s) valid",
        hints=["fix the TOML/JSON syntax or remove the invalid settings file"] if problems else (),
        details=problems,
        data={"paths": found, "problems": problems},
    )


def check_studio_onboarding(ctx: DoctorContext) -> CheckResult:
    state_path = studio_onboarding_state_path(ctx.env)
    marker_path = studio_onboarding_marker_path(ctx.env)
    found = [str(p) for p in (state_path, marker_path) if p.is_file()]
    problems: list[str] = []
    if state_path.is_file():
        data, error = _parse_json_file(state_path)
        if error:
            problems.append(f"onboarding state {state_path}: {error}")
        elif not isinstance(data, Mapping):
            problems.append(f"onboarding state {state_path}: root is not an object")
    status = Status.FAIL if problems else Status.OK
    summary = (
        "onboarding complete marker present"
        if marker_path.is_file() and not problems
        else ("onboarding state valid" if found and not problems else ("onboarding not configured yet" if not found else "onboarding state invalid"))
    )
    return _result(
        "studio.onboarding",
        "studio",
        "Onboarding state",
        status,
        summary,
        hints=["delete the corrupt onboarding state to restart setup"] if problems else (),
        details=problems,
        data={"state": str(state_path), "marker": str(marker_path), "found": found, "problems": problems},
    )


def check_config_files(ctx: DoctorContext) -> CheckResult:
    candidates = config_file_candidates(ctx.env)
    found: list[str] = []
    problems: list[str] = []
    for path in candidates:
        if not path.is_file():
            continue
        found.append(str(path))
        if path.suffix.lower() == ".json":
            data, error = _parse_json_file(path)
        else:
            data, error = _parse_toml_file(path)
        if error:
            problems.append(f"{path}: {error}")
        elif not isinstance(data, Mapping):
            problems.append(f"{path}: root is not a mapping")
    if not found:
        return _result(
            "config.files",
            "config",
            "Configuration files",
            Status.OK,
            "no user config files (defaults active)",
            data={"paths": [], "problems": []},
        )
    status = Status.FAIL if problems else Status.OK
    return _result(
        "config.files",
        "config",
        "Configuration files",
        status,
        f"{len(found)} config file(s) valid" if not problems else f"{len(problems)} config syntax problem(s)",
        hints=["run qwan config validate or fix the TOML/JSON file"] if problems else (),
        details=[f"config: {path}" for path in found] + problems,
        data={"paths": found, "problems": problems},
    )


def check_config_permissions(ctx: DoctorContext) -> CheckResult:
    roots = [config_dir(ctx.env), state_dir(ctx.env), data_dir(ctx.env), qwan_home(ctx.env)]
    issues: list[str] = []
    checked: list[str] = []
    for root in roots:
        if not root.exists():
            continue
        checked.append(str(root))
        try:
            info = root.stat()
        except OSError as exc:
            issues.append(f"{root}: cannot stat ({exc})")
            continue
        if not writable(root):
            issues.append(f"{root}: not writable")
        if info.st_mode & stat.S_IWOTH:
            issues.append(f"{root}: world-writable permissions ({oct(info.st_mode & 0o777)})")
    for path in (studio_settings_path(ctx.env), config_dir(ctx.env) / "config.toml"):
        if not path.is_file():
            continue
        try:
            mode = path.stat().st_mode & 0o777
        except OSError:
            continue
        if mode & stat.S_IWOTH:
            issues.append(f"{path}: world-writable ({oct(mode)})")
    return _result(
        "config.permissions",
        "config",
        "Config/data permissions",
        Status.WARN if issues else Status.OK,
        f"{len(issues)} permission warning(s)" if issues else f"{len(checked)} directory(ies) writable",
        hints=["ensure QWAN config/data directories are owned by the current user (0700/0600)"],
        details=issues,
        data={"checked": checked, "issues": issues},
    )


def check_config_env(ctx: DoctorContext) -> CheckResult:
    known = sorted(name for name in ctx.env if name.startswith("QWAN_"))
    problems: list[str] = []
    invalid_channels: list[str] = []
    for name, value in sorted(ctx.env.items()):
        if name == "QWAN_UPDATE_CHANNEL" and value.strip():
            try:
                normalize_channel(value)
            except ValueError:
                invalid_channels.append(f"{name}={value!r}")
            continue
        if name in {"QWAN_HOME", "QWAN_DATA_DIR", "QWAN_CONFIG_DIR", "QWAN_BIN_DIR", "QWAN_STATE_DIR", "QWAN_CACHE_DIR", "QWAN_INSTALL_ROOT"}:
            if value and not value.startswith(("~", "/")) and not (os.name == "nt" and ":" in value):
                problems.append(f"{name} is not an absolute path: {value!r}")
    for item in invalid_channels:
        problems.append(f"invalid channel {item}")
    return _result(
        "config.env",
        "config",
        "Environment overrides",
        Status.WARN if problems else Status.OK,
        f"{len(known)} QWAN_* variable(s) set" if not problems else f"{len(problems)} environment issue(s)",
        hints=["unset or correct invalid QWAN_* environment variables"],
        details=problems + [f"env: {name}" for name in known[:30]],
        data={"variables": known, "problems": problems},
    )


def check_completions_files(ctx: DoctorContext) -> CheckResult:
    candidates = completion_candidates(ctx.env)
    found = [str(path) for path in candidates if path.is_file()]
    unreadable = []
    for path in found:
        if not os.access(path, os.R_OK):
            unreadable.append(path)
    if not found:
        return _result(
            "completions.files",
            "completions",
            "Shell completions",
            Status.WARN,
            "no shell completion files installed",
            hints=["run qwan completions install --shell bash|zsh|fish (or copy packaging/completions)"],
            data={"found": [], "candidates": [str(path) for path in candidates]},
        )
    return _result(
        "completions.files",
        "completions",
        "Shell completions",
        Status.WARN if unreadable else Status.OK,
        f"{len(found)} completion file(s) installed" if not unreadable else f"{len(unreadable)} unreadable completion file(s)",
        details=[f"completion: {path}" for path in found] + [f"unreadable: {path}" for path in unreadable],
        data={"found": found, "unreadable": unreadable},
    )


_MARKER_START = re.compile(r"#\s*>>>\s*qwan(?:\s+initialize)?\s*>>>")
_MARKER_END = re.compile(r"#\s*<<<\s*qwan(?:\s+initialize)?\s*<<<")


def check_completions_rc(ctx: DoctorContext) -> CheckResult:
    rc_files = shell_rc_candidates(ctx.env)
    blocks: list[str] = []
    problems: list[str] = []
    for rc in rc_files:
        if not rc.is_file():
            continue
        try:
            text = rc.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            problems.append(f"{rc}: cannot read ({exc})")
            continue
        starts = len(_MARKER_START.findall(text))
        ends = len(_MARKER_END.findall(text))
        if starts or ends:
            if starts != ends:
                problems.append(f"{rc}: unbalanced qwan PATH markers ({starts} start, {ends} end)")
            else:
                blocks.append(str(rc))
    if problems:
        status = Status.WARN
        summary = f"{len(problems)} shell rc marker issue(s)"
    elif blocks:
        status = Status.OK
        summary = f"managed PATH block in {len(blocks)} shell rc file(s)"
    else:
        status = Status.WARN
        summary = "no managed QWAN PATH block found in shell rc files"
    return _result(
        "completions.shell_rc",
        "completions",
        "Shell PATH block",
        status,
        summary,
        hints=["run scripts/install/install.sh or add the QWAN bin directory to PATH manually"],
        details=problems + [f"managed rc block: {path}" for path in blocks],
        data={"rc_files": [str(path) for path in rc_files], "blocks": blocks, "problems": problems},
    )


def check_path_environment(ctx: DoctorContext) -> CheckResult:
    raw_path = ctx.env.get("PATH", "") if ctx.env else os.environ.get("PATH", "")
    entries = [entry for entry in raw_path.split(os.pathsep) if entry]
    bdir = norm(bin_dir(ctx.env))
    normalized = [norm(entry) for entry in entries]
    duplicates = sorted({entry for entry in normalized if normalized.count(entry) > 1})
    in_path = bdir in normalized
    issues: list[str] = []
    if not in_path:
        issues.append(f"{bdir} is not on PATH")
    if duplicates:
        issues.append("duplicate PATH entries: " + ", ".join(duplicates[:5]))
    shadow = None
    for entry in normalized:
        candidate = os.path.join(entry, "qwan")
        if os.path.isfile(candidate):
            if entry != bdir:
                shadow = candidate
            break
    if shadow:
        issues.append(f"qwan resolves to {shadow} before {bdir}/qwan")
    status = Status.WARN if issues else Status.OK
    return _result(
        "path.environment",
        "path",
        "PATH resolution",
        status,
        "PATH resolves qwan correctly" if not issues else f"{len(issues)} PATH issue(s)",
        hints=["prepend the QWAN bin directory to PATH or remove duplicate/shadowing entries"],
        details=issues,
        data={"path": raw_path, "bin_dir": bdir, "in_path": in_path, "duplicates": duplicates, "shadow": shadow},
    )


def check_path_writable(ctx: DoctorContext) -> CheckResult:
    candidates = [
        ("bin", bin_dir(ctx.env)),
        ("data", data_dir(ctx.env)),
        ("config", config_dir(ctx.env)),
        ("state", state_dir(ctx.env)),
        ("cache", cache_dir(ctx.env)),
        ("logs", logs_dir(ctx.env)),
        ("toolchain", toolchain_root(ctx.env)),
    ]
    problems: list[str] = []
    details: list[str] = []
    for label, path in candidates:
        ok = writable(path)
        details.append(f"{label}: {path} ({'writable' if ok else 'not writable'})")
        if not ok:
            problems.append(f"{label} directory is not writable: {path}")
    status = Status.FAIL if problems else Status.OK
    return _result(
        "path.writable",
        "path",
        "Writable directories",
        status,
        "all lifecycle directories writable" if not problems else f"{len(problems)} unwritable directory(ies)",
        hints=["fix ownership/permissions (chmod u+w) on the listed directories"],
        details=details,
        data={"problems": problems, "directories": {label: str(path) for label, path in candidates}},
    )


def _discover_model_files(dirs: Sequence[tuple[Path, str]], limit: int = 100) -> list[tuple[Path, str]]:
    found: list[tuple[Path, str]] = []
    seen: set[str] = set()
    suffixes = {".qbin", ".qms", ".qwa", ".qstate"}
    for directory, label in dirs:
        if not directory.is_dir():
            continue
        try:
            entries = sorted(directory.iterdir(), key=lambda item: item.name)
        except OSError:
            continue
        for entry in entries:
            if len(found) >= limit:
                return found
            if entry.is_symlink() or not entry.is_file():
                continue
            if entry.suffix.lower() not in suffixes:
                continue
            key = norm(entry)
            if key in seen:
                continue
            seen.add(key)
            found.append((entry, label))
    return found


def check_models_dirs(ctx: DoctorContext) -> CheckResult:
    dirs = model_dirs(ctx.env, ctx.workspace)
    existing = [directory for directory, _ in dirs if directory.is_dir()]
    files = _discover_model_files(dirs)
    if not existing:
        return _result(
            "models.directories",
            "models",
            "Model directories",
            Status.WARN,
            "no model directories exist yet",
            hints=["create ~/.qwan/models or a models/ directory in the project"],
            data={"directories": [{"path": str(path), "label": label, "exists": path.is_dir()} for path, label in dirs]},
        )
    return _result(
        "models.directories",
        "models",
        "Model directories",
        Status.OK,
        f"{len(existing)} model directory(ies), {len(files)} model artifact(s)",
        data={
            "directories": [{"path": str(path), "label": label, "exists": path.is_dir()} for path, label in dirs],
            "artifact_count": len(files),
        },
    )


def check_models_artifacts(ctx: DoctorContext) -> CheckResult:
    dirs = model_dirs(ctx.env, ctx.workspace)
    files = _discover_model_files(dirs, limit=50)
    empty: list[str] = []
    unreadable: list[str] = []
    details: list[str] = []
    for path, _label in files:
        try:
            size = path.stat().st_size
            with open(path, "rb") as handle:
                head = handle.read(8)
        except OSError as exc:
            unreadable.append(f"{path}: {exc}")
            continue
        if size == 0:
            empty.append(str(path))
        if not head:
            unreadable.append(f"{path}: empty header")
        details.append(f"{path} ({size} bytes)")
    if not files:
        return _result(
            "models.artifacts",
            "models",
            "Model artifacts",
            Status.SKIP,
            "no model artifacts discovered",
            data={"count": 0},
        )
    problems = empty + unreadable
    return _result(
        "models.artifacts",
        "models",
        "Model artifacts",
        Status.WARN if problems else Status.OK,
        f"{len(files)} artifact(s), {len(problems)} problem(s)" if problems else f"{len(files)} artifact(s) readable",
        hints=["remove or re-export zero-byte/corrupt model artifacts"],
        details=details[:20] + problems,
        data={"count": len(files), "empty": empty, "unreadable": unreadable},
    )


def check_indexes_files(ctx: DoctorContext) -> CheckResult:
    roots = [ctx.workspace_path, qwan_home(ctx.env), data_dir(ctx.env), cache_dir(ctx.env)]
    names = {"index.json", "indexes.json", "model-index.json", "knowledge-index.json"}
    found: list[str] = []
    problems: list[str] = []
    checked = 0
    for root in roots:
        if not root.is_dir():
            continue
        # Shallow, bounded walk.
        for current, dirnames, filenames in os.walk(root):
            depth = Path(current).relative_to(root).parts
            if len(depth) > 3:
                dirnames[:] = []
                continue
            dirnames[:] = [d for d in dirnames if not d.startswith(".") or d == ".qwan"][:100]
            for filename in filenames:
                checked += 1
                if checked > 3000:
                    break
                lower = filename.lower()
                path = Path(current) / filename
                if lower in names or lower.endswith((".qidx", ".idx")) or (lower == "index.json"):
                    if not path.is_file() or path.is_symlink():
                        continue
                    found.append(str(path))
                    if lower.endswith(".json"):
                        data, error = _parse_json_file(path)
                        if error:
                            problems.append(f"{path}: {error}")
            if checked > 3000:
                break
    if not found:
        return _result(
            "indexes.files",
            "indexes",
            "Model/index files",
            Status.OK,
            "no persistent index files found (optional)",
            data={"found": [], "problems": []},
        )
    status = Status.FAIL if problems else Status.OK
    return _result(
        "indexes.files",
        "indexes",
        "Model/index files",
        status,
        f"{len(found)} index file(s) valid" if not problems else f"{len(problems)} corrupt index file(s)",
        hints=["delete the corrupt index to force a rebuild or re-run qwan models index"],
        details=[f"index: {path}" for path in found[:20]] + problems,
        data={"found": found[:100], "problems": problems},
    )


def check_indexes_studio_db(ctx: DoctorContext) -> CheckResult:
    candidates = [
        ctx.workspace_path / ".qwan" / "studio.db",
        qwan_home(ctx.env) / "studio.db",
        data_dir(ctx.env) / "studio.db",
        state_dir(ctx.env) / "studio.db",
    ]
    found: list[str] = []
    problems: list[str] = []
    for path in candidates:
        if not path.is_file():
            continue
        found.append(str(path))
        try:
            uri = f"file:{path}?mode=ro"
            connection = sqlite3.connect(uri, uri=True, timeout=1.0)
            try:
                row = connection.execute("PRAGMA quick_check").fetchone()
            finally:
                connection.close()
            result = str(row[0]) if row else "unknown"
            if result.lower() != "ok":
                problems.append(f"{path}: sqlite quick_check returned {result}")
        except sqlite3.Error as exc:
            problems.append(f"{path}: {exc}")
    if not found:
        return _result(
            "indexes.studio_db",
            "indexes",
            "Studio index database",
            Status.OK,
            "no studio index database found (optional)",
            data={"databases": [], "problems": []},
        )
    return _result(
        "indexes.studio_db",
        "indexes",
        "Studio index database",
        Status.FAIL if problems else Status.OK,
        f"{len(found)} database(s) healthy" if not problems else f"{len(problems)} database issue(s)",
        hints=["back up and remove the corrupt studio.db; studio rebuilds it"],
        details=problems + [f"database: {path}" for path in found],
        data={"databases": found, "problems": problems},
    )


def check_indexes_cache(ctx: DoctorContext) -> CheckResult:
    root = cache_dir(ctx.env)
    if not root.is_dir():
        return _result(
            "indexes.cache",
            "indexes",
            "Lifecycle cache",
            Status.OK,
            "no cache directory (clean state)",
            data={"path": str(root), "size": 0},
        )
    size = path_size(root)
    return _result(
        "indexes.cache",
        "indexes",
        "Lifecycle cache",
        Status.OK,
        f"cache present at {root} ({size} bytes)",
        hints=["run qwan uninstall --purge-data to remove cache files"],
        data={"path": str(root), "size": size},
    )


def iter_check_entries() -> list[tuple[str, str, str, int, Callable[[DoctorContext], CheckResult]]]:
    """Return the canonical full-stack check table.

    The shared doctor engine in :mod:`commands.doctor` consumes this table to
    register these checks alongside the core CLI checks, so ``qwan doctor``
    and ``qwan-studio doctor`` execute the exact same check implementations.
    """

    return [
        ("installer.manifest", "installer", "Install manifest", 10, check_installer_manifest),
        ("installer.layout", "installer", "Installed payload", 20, check_installer_layout),
        ("installer.command", "installer", "Global command", 30, check_installer_command),
        ("runtime.python", "runtime", "Python runtime", 10, check_runtime_python),
        ("runtime.executables", "runtime", "Runtime executables", 20, check_runtime_executables),
        ("runtime.toolchain", "runtime", "Managed toolchain", 30, check_runtime_toolchain),
        ("studio.assets", "studio", "Studio assets", 10, check_studio_assets),
        ("studio.state", "studio", "Studio state", 20, check_studio_state),
        ("studio.settings", "studio", "Studio settings", 30, check_studio_settings),
        ("studio.onboarding", "studio", "Onboarding state", 40, check_studio_onboarding),
        ("config.files", "config", "Configuration files", 10, check_config_files),
        ("config.permissions", "config", "Config/data permissions", 20, check_config_permissions),
        ("config.env", "config", "Environment overrides", 30, check_config_env),
        ("completions.files", "completions", "Shell completions", 10, check_completions_files),
        ("completions.shell_rc", "completions", "Shell PATH block", 20, check_completions_rc),
        ("path.environment", "path", "PATH resolution", 10, check_path_environment),
        ("path.writable", "path", "Writable directories", 20, check_path_writable),
        ("models.directories", "models", "Model directories", 10, check_models_dirs),
        ("models.artifacts", "models", "Model artifacts", 20, check_models_artifacts),
        ("indexes.files", "indexes", "Model/index files", 10, check_indexes_files),
        ("indexes.studio_db", "indexes", "Studio index database", 20, check_indexes_studio_db),
        ("indexes.cache", "indexes", "Lifecycle cache", 30, check_indexes_cache),
    ]


def build_registry() -> DoctorRegistry:
    """Build the compatibility registry backed by the shared engine."""

    registry = DoctorRegistry()
    try:
        from commands.doctor.registry import get_registry as _shared_registry

        shared = _shared_registry()
    except Exception:
        shared = None
    if shared is not None:
        for spec in shared.specs():
            def _delegate(_ctx: DoctorContext, _spec: Any = spec) -> CheckResult:
                return _result(
                    _spec.id,
                    _category_to_group(_spec.category),
                    _spec.title,
                    Status.OK,
                    _spec.description or "registered in shared doctor engine",
                    data={"delegated": True, "engine": "commands.doctor"},
                )

            registry.register(
                spec.id,
                _delegate,
                group=_category_to_group(spec.category),
                title=spec.title,
                order=int(spec.order),
                tags=tuple(spec.tags),
                replace=True,
            )
        return registry
    for check_id, group, title, order, fn in iter_check_entries():
        registry.register(check_id, fn, group=group, title=title, order=order)
    return registry


_CATEGORY_GROUPS = {
    "configuration": "config",
    "resources": "runtime",
    "dependencies": "runtime",
    "native": "runtime",
    "precedence": "runtime",
    "framework": "runtime",
    "network": "runtime",
    "install": "installer",
    "terminal": "terminal",
    "models": "models",
}


def _category_to_group(category: str) -> str:
    return _CATEGORY_GROUPS.get(category, category)


def _group_to_category(group: str) -> str:
    return {"config": "configuration", "path": "path", "terminal": "terminal"}.get(group, group)


def _central_result_to_lifecycle(item: Any) -> CheckResult:
    status = {"pass": "ok", "warn": "warn", "fail": "fail", "skip": "skip"}.get(
        str(getattr(getattr(item, "severity", ""), "value", "")), "fail"
    )
    hints: list[str] = []
    fixable = False
    fixes: list[dict[str, Any]] = []
    for fix in getattr(item, "fixes", []) or []:
        parts = [str(getattr(fix, "title", "") or "")]
        description = str(getattr(fix, "description", "") or "")
        if description and description not in parts:
            parts.append(description)
        command = getattr(fix, "command", None)
        if command:
            parts.append(f"run: {command}")
        hints.append(": ".join(part for part in parts if part))
        if bool(getattr(fix, "auto_applicable", False)):
            fixable = True
        try:
            fixes.append(fix.to_dict())
        except Exception:
            pass
    data = dict(getattr(item, "data", {}) or {})
    data.setdefault("category", str(getattr(item, "category", "") or ""))
    data.setdefault("severity", str(getattr(getattr(item, "severity", ""), "value", "")))
    data["fixes"] = fixes
    return CheckResult(
        id=str(getattr(item, "check_id", "") or ""),
        group=_category_to_group(str(getattr(item, "category", "general") or "general")),
        title=str(getattr(item, "title", "") or ""),
        status=Status.coerce(status),
        summary=str(getattr(item, "summary", "") or ""),
        hints=hints,
        details=[str(value) for value in (getattr(item, "details", []) or [])],
        data=data,
        fixable=fixable,
        duration_ms=float(getattr(item, "duration_ms", 0.0) or 0.0),
    )


def _expand_shared_tokens(
    specs: Sequence[Any],
    tokens: Sequence[str],
    *,
    label: str,
) -> tuple[set[str], list[str]]:
    known_ids = {spec.id for spec in specs}
    known_groups = {_category_to_group(spec.category) for spec in specs} | set(GROUP_ORDER)
    known_categories = {spec.category for spec in specs}
    selected: set[str] = set()
    warnings: list[str] = []
    for raw in tokens:
        token = str(raw or "").strip()
        if not token:
            continue
        if token in known_ids:
            selected.add(token)
            continue
        prefixed = {spec.id for spec in specs if spec.id.startswith(token + ".")}
        if prefixed:
            selected.update(prefixed)
            continue
        group_token = _category_to_group(token)
        if group_token in known_groups or token in known_categories:
            selected.update(
                spec.id
                for spec in specs
                if _category_to_group(spec.category) == group_token
                or spec.category == token
            )
            continue
        if token == "config":
            selected.update(spec.id for spec in specs if spec.category in {"config", "configuration"})
            continue
        warnings.append(f"unknown {label}: {token}")
    return selected, warnings


def _select_checks(
    registry: DoctorRegistry,
    *,
    include: Optional[Sequence[str]] = None,
    exclude: Optional[Sequence[str]] = None,
    groups: Optional[Sequence[str]] = None,
) -> tuple[list[DoctorCheck], list[str]]:
    all_checks = registry.list()
    known_ids = {item.id for item in all_checks}
    known_groups = set(GROUP_ORDER) | {item.group for item in all_checks}
    warnings: list[str] = []
    selected = all_checks
    if include:
        wanted: set[str] = set()
        for token in include:
            token = token.strip()
            if not token:
                continue
            if token in known_ids:
                wanted.add(token)
            elif any(item.id.startswith(token + ".") for item in all_checks):
                wanted.update(item.id for item in all_checks if item.id.startswith(token + "."))
            elif token in known_groups:
                wanted.update(item.id for item in all_checks if item.group == token)
            else:
                warnings.append(f"unknown check selector: {token}")
        selected = [item for item in all_checks if item.id in wanted]
    if exclude:
        excluded: set[str] = set()
        for token in exclude:
            token = token.strip()
            if token in known_ids:
                excluded.add(token)
            elif any(item.id.startswith(token + ".") for item in all_checks):
                excluded.update(item.id for item in all_checks if item.id.startswith(token + "."))
            elif token in known_groups:
                excluded.update(item.id for item in all_checks if item.group == token)
            else:
                warnings.append(f"unknown excluded check: {token}")
        selected = [item for item in selected if item.id not in excluded]
    if groups:
        wanted_groups = {str(group) for group in groups}
        unknown = wanted_groups - known_groups
        warnings.extend(f"unknown group: {name}" for name in sorted(unknown))
        selected = [item for item in selected if item.group in wanted_groups]
    return selected, warnings


def run_doctor(
    *,
    env: Optional[Mapping[str, str]] = None,
    workspace: Optional[str] = None,
    include: Optional[Sequence[str]] = None,
    exclude: Optional[Sequence[str]] = None,
    groups: Optional[Sequence[str]] = None,
    registry: Optional[DoctorRegistry] = None,
    verbose: bool = False,
    extra_manifest_paths: Optional[Sequence[str]] = None,
) -> HealthReport:
    """Run selected checks through the shared :mod:`commands.doctor` engine."""

    source = os.environ if env is None else env
    workspace_path = str(Path(workspace or os.getcwd()))

    # A caller-supplied compatibility registry still executes check callables
    # directly, preserving extension behaviour for embedders.
    if registry is not None:
        ctx = DoctorContext(
            env=source,
            workspace=workspace_path,
            verbose=verbose,
            manifest_paths=list(extra_manifest_paths or []),
        )
        selected, warnings = _select_checks(
            registry, include=include, exclude=exclude, groups=groups
        )
        results: list[CheckResult] = []
        for item in selected:
            started = time.perf_counter()
            try:
                raw = item.fn(ctx)
                if isinstance(raw, CheckResult):
                    result = raw
                elif isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
                    result = raw[0] if raw else _result(item.id, item.group, item.title, Status.SKIP, "check returned no result")
                else:
                    result = _result(item.id, item.group, item.title, Status.FAIL, "check returned an invalid result")
            except Exception as exc:
                result = _result(
                    item.id,
                    item.group,
                    item.title,
                    Status.FAIL,
                    f"check crashed: {type(exc).__name__}: {exc}",
                    hints=["report this diagnostic with qwan-studio doctor --json"],
                )
            result.id = item.id
            result.group = item.group
            result.title = item.title
            result.duration_ms = (time.perf_counter() - started) * 1000.0
            results.append(result)
        return HealthReport(
            checked_at=utc_now(),
            checks=results,
            filtered_by=list(include or []) + [f"!{value}" for value in (exclude or [])] + list(groups or []),
            metadata={
                "workspace": workspace_path,
                "selector_warnings": warnings,
                "platform": dict(zip(("os", "arch"), detect_platform())),
                "local_version": detect_local_version(source),
            },
        )

    from commands.doctor.models import DoctorOptions, base_context
    from commands.doctor.registry import get_registry as shared_registry
    from commands.doctor.runner import run_doctor as shared_run_doctor

    shared = shared_registry()
    specs = shared.specs()
    warnings: list[str] = []
    selected_ids: Optional[set[str]] = None
    if include:
        selected_ids, include_warnings = _expand_shared_tokens(specs, include, label="check selector")
        warnings.extend(include_warnings)
    if exclude:
        excluded_ids, exclude_warnings = _expand_shared_tokens(specs, exclude, label="excluded check")
        warnings.extend(exclude_warnings)
        if selected_ids is None:
            selected_ids = {spec.id for spec in specs}
        selected_ids -= excluded_ids
    if groups:
        group_wanted, group_warnings = _expand_shared_tokens(specs, groups, label="group")
        warnings.extend(group_warnings)
        if selected_ids is None:
            selected_ids = set(group_wanted)
        else:
            selected_ids &= group_wanted
    if selected_ids is not None:
        if selected_ids:
            include_arg: Optional[Sequence[str]] = sorted(selected_ids)
            exclude_arg: Optional[Sequence[str]] = None
        else:
            include_arg = ["__no_matching_checks__"]
            exclude_arg = None
    else:
        include_arg = None
        exclude_arg = None

    opts = DoctorOptions(verbose=bool(verbose))
    try:
        ctx = base_context(cwd=workspace_path, env=dict(source), options=opts)
    except Exception:
        ctx = None
    central_report = shared_run_doctor(
        options=opts,
        include=include_arg,
        exclude=exclude_arg,
        context=ctx,
    )
    checks = [_central_result_to_lifecycle(item) for item in central_report.results]
    metadata = {
        "workspace": workspace_path,
        "selector_warnings": warnings,
        "platform": dict(zip(("os", "arch"), detect_platform())),
        "local_version": detect_local_version(source),
        "shared_engine": "commands.doctor",
        "shared_report_schema": getattr(central_report, "metadata", {}).get("schema", ""),
    }
    if isinstance(central_report.metadata, Mapping):
        metadata["engine_metadata"] = dict(central_report.metadata)
    return HealthReport(
        checked_at=central_report.started_at or utc_now(),
        checks=checks,
        filtered_by=list(include or []) + [f"!{value}" for value in (exclude or [])] + list(groups or []),
        metadata=metadata,
    )


def export_health_report(
    report: HealthReport,
    path: str | os.PathLike[str],
    *,
    fmt: Optional[str] = None,
) -> Path:
    """Export a health report in text, markdown, or JSON."""

    return export_report(report, path, fmt=fmt)


__all__ = [
    "DoctorCheck",
    "DoctorContext",
    "DoctorRegistry",
    "GROUP_ORDER",
    "build_registry",
    "check",
    "export_health_report",
    "get_registry",
    "register_check",
    "reset_registry",
    "run_doctor",
]
