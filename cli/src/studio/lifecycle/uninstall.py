"""Safe, manifest-driven uninstall for Studio lifecycle assets.

Removes global commands/shims, shell completions, QWAN PATH blocks, and
installed studio assets.  User configuration and data are preserved by default
(and always when ``--keep-config`` / ``--keep-data`` are passed).  Project
files, model directories, and arbitrary paths outside managed QWAN roots are
never scheduled for removal.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import stat
from typing import Any, Iterable, Mapping, Optional, Sequence, TextIO

from .manifest import discover_manifests
from .models import (
    Action,
    ActionKind,
    ActionStatus,
    EXIT_CANCELLED,
    EXIT_CONFLICT,
    EXIT_NOT_FOUND,
    EXIT_OK,
    EXIT_PERMISSION,
    EXIT_USAGE,
    Leftover,
    LifecycleError,
    PreservedItem,
    Status,
    UninstallPlan,
    UninstallResult,
)
from .paths import (
    bin_dir,
    cache_dir,
    completion_candidates,
    config_dir,
    data_dir,
    home_dir,
    is_directory,
    is_file,
    is_symlink,
    is_within,
    logs_dir,
    norm,
    path_exists,
    path_size,
    protected_path,
    qwan_home,
    shell_rc_candidates,
    state_dir,
    studio_asset_dirs,
    toolchain_root,
)


KNOWN_COMMANDS = (
    "qwan",
    "qwan-studio",
    "qwan-studio-shell",
    "qwan-tui",
    "qwan-compile",
    "qwan-run",
    "qwan-train",
)
_MARKER_PAIRS = (
    ("# >>> qwan initialize >>>", "# <<< qwan initialize <<<"),
    ("# >>> qwan >>>", "# <<< qwan <<<"),
)


def _marker_pattern(pair: tuple[str, str]) -> re.Pattern[str]:
    return re.compile(
        re.escape(pair[0]) + r".*?" + re.escape(pair[1]) + r"[^\n]*(?:\n|$)",
        re.DOTALL,
    )


def strip_qwan_blocks(
    text: str,
    *,
    start: Optional[str] = None,
    end: Optional[str] = None,
) -> tuple[str, int]:
    """Remove only QWAN marker-delimited blocks, preserving all other text."""

    updated = text
    removed = 0
    pairs: list[tuple[str, str]] = []
    if start and end:
        pairs.append((start, end))
    for pair in _MARKER_PAIRS:
        if pair not in pairs:
            pairs.append(pair)
    for pair in pairs:
        pattern = _marker_pattern(pair)
        updated, count = pattern.subn("", updated)
        removed += count
    if removed:
        # Collapse an excessive run of blank lines introduced by removal.
        updated = re.sub(r"\n{3,}", "\n\n", updated)
    return updated, removed


def _atomic_write_text(path: Path, text: str) -> None:
    import tempfile

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _add_action(
    plan: UninstallPlan,
    path: str | os.PathLike[str],
    *,
    kind: str,
    category: str,
    reason: str,
    source: str,
    recursive: bool = False,
    allowed_roots: Sequence[str] = (),
    details: Optional[Mapping[str, Any]] = None,
) -> None:
    target = norm(path)
    if not target:
        return
    if any(existing.path == target for existing in plan.actions):
        return
    if protected_path(target):
        plan.preserved.append(PreservedItem(target, category, "protected system/home/project path"))
        return
    if allowed_roots and not any(is_within(target, root) for root in allowed_roots if root):
        plan.warnings.append(f"refused path outside managed roots: {target}")
        return
    if not path_exists(target):
        return
    size = path_size(target) if kind in {ActionKind.DIRECTORY, ActionKind.SYMLINK} or recursive else path_size(target)
    plan.actions.append(
        Action(
            path=target,
            kind=kind,
            category=category,
            reason=reason,
            sources=[source],
            size_bytes=size,
            recursive=recursive,
            details=dict(details or {}),
        )
    )


def _is_under_any(path: str, roots: Sequence[str]) -> bool:
    return any(is_within(path, root) for root in roots if root)


def _completion_roots(env: Mapping[str, str]) -> list[str]:
    home = home_dir(env)
    roots = [
        home / ".local" / "share" / "bash-completion",
        home / ".local" / "share" / "fish",
        home / ".local" / "share" / "zsh",
        home / ".zfunc",
        home / ".config" / "fish",
        config_dir(env) / "completions",
        Path("/usr/local/share/zsh/site-functions"),
    ]
    values = [norm(root) for root in roots]
    # Include existing completion candidate parents.
    for candidate in completion_candidates(env):
        values.append(norm(candidate.parent))
    return list(dict.fromkeys(values))


def build_uninstall_plan(
    options: "UninstallOptions",
    *,
    env: Optional[Mapping[str, str]] = None,
) -> UninstallPlan:
    env_map = os.environ if env is None else env
    home = home_dir(env_map)
    bdir = norm(bin_dir(env_map))
    ddir = norm(data_dir(env_map))
    cdir = norm(config_dir(env_map))
    sdir = norm(state_dir(env_map))
    cache = norm(cache_dir(env_map))
    qhome = norm(qwan_home(env_map))
    logs = norm(logs_dir(env_map))
    tc = norm(toolchain_root(env_map))

    manifests, warnings = discover_manifests(env_map, extra=options.manifests)
    plan = UninstallPlan(
        home=str(home),
        bin_dir=bdir,
        data_dir=ddir,
        config_dir=cdir,
        state_dir=sdir,
        cache_dir=cache,
        keep_config=bool(options.keep_config),
        keep_data=bool(options.keep_data),
        dry_run=bool(options.dry_run),
        force=bool(options.force),
        warnings=list(warnings),
        manifests=[manifest.path for manifest in manifests],
    )
    if not manifests:
        plan.warnings.append("no install manifest found; using known QWAN locations only")

    managed_roots: list[str] = [bdir, ddir, cdir, sdir, cache, qhome, tc, logs]
    managed_roots.extend(_completion_roots(env_map))
    for manifest in manifests:
        for value in (manifest.bin_dir, manifest.data_dir, manifest.config_dir, manifest.state_dir, manifest.cache_dir):
            if value:
                managed_roots.append(norm(value))
    managed_roots = list(dict.fromkeys(root for root in managed_roots if root))

    def add(
        path: str | os.PathLike[str],
        *,
        kind: str,
        category: str,
        reason: str,
        source: str,
        recursive: bool = False,
        roots: Optional[Sequence[str]] = None,
        details: Optional[Mapping[str, Any]] = None,
    ) -> None:
        _add_action(
            plan,
            path,
            kind=kind,
            category=category,
            reason=reason,
            source=source,
            recursive=recursive,
            allowed_roots=roots if roots is not None else managed_roots,
            details=details,
        )

    # 1. Manifest-declared files and trees.
    for manifest in manifests:
        manifest_roots = [
            root
            for root in (
                manifest.bin_dir,
                manifest.data_dir,
                manifest.config_dir,
                manifest.state_dir,
                manifest.cache_dir,
                bdir,
                ddir,
                cdir,
                sdir,
                cache,
                qhome,
            )
            if root
        ]
        for item in manifest.files:
            target = norm(item.path)
            category = item.category
            if category == "studio" or "studio" in target.replace("\\", "/"):
                if plan.keep_data:
                    plan.preserved.append(PreservedItem(target, "studio-asset", "kept by --keep-data"))
                    continue
                add(target, kind=ActionKind.FILE, category="studio", reason="manifest studio asset", source=manifest.path, roots=manifest_roots)
            elif category == "config" or is_within(target, cdir):
                if plan.keep_config:
                    plan.preserved.append(PreservedItem(target, "config", "kept by --keep-config"))
                    continue
                add(target, kind=ActionKind.FILE, category="config", reason="manifest config", source=manifest.path, roots=manifest_roots)
            elif category == "completion" or "complet" in target.lower():
                kind = ActionKind.SYMLINK if is_symlink(target) else ActionKind.FILE
                add(target, kind=kind, category="completion", reason="manifest completion", source=manifest.path, roots=managed_roots)
            elif is_within(target, norm(manifest.bin_dir or bdir)):
                kind = ActionKind.SYMLINK if is_symlink(target) else ActionKind.FILE
                add(target, kind=kind, category="command", reason="manifest command/shim", source=manifest.path, roots=manifest_roots)
            elif is_within(target, qhome) or is_within(target, ddir) or is_within(target, sdir):
                if plan.keep_data:
                    plan.preserved.append(PreservedItem(target, "data", "kept by --keep-data"))
                    continue
                add(target, kind=ActionKind.FILE, category="data", reason="manifest file", source=manifest.path, roots=manifest_roots)
            else:
                if plan.keep_data:
                    plan.preserved.append(PreservedItem(target, category or "other", "kept by --keep-data"))
                    continue
                add(target, kind=ActionKind.FILE, category=category or "other", reason="manifest file", source=manifest.path, roots=manifest_roots)
        for tree in manifest.trees:
            target = norm(tree)
            if "studio" in target.lower():
                if plan.keep_data:
                    plan.preserved.append(PreservedItem(target, "studio-asset", "kept by --keep-data"))
                    continue
                add(target, kind=ActionKind.DIRECTORY, category="studio", reason="manifest studio asset tree", source=manifest.path, recursive=True, roots=manifest_roots)
            elif plan.keep_data:
                plan.preserved.append(PreservedItem(target, "data", "kept by --keep-data"))
            else:
                add(target, kind=ActionKind.DIRECTORY, category="data", reason="manifest payload tree", source=manifest.path, recursive=True, roots=manifest_roots)
        if plan.keep_config:
            for path in manifest.config_files:
                plan.preserved.append(PreservedItem(norm(path), "config", "kept by --keep-config"))
        else:
            for path in manifest.config_files:
                add(path, kind=ActionKind.FILE, category="config", reason="manifest config file", source=manifest.path, roots=manifest_roots)
        if plan.keep_data:
            plan.preserved.append(PreservedItem(manifest.path, "manifest", "kept by --keep-data"))
        else:
            add(manifest.path, kind=ActionKind.FILE, category="manifest", reason="install manifest", source="discovery", roots=manifest_roots)
        for rc in manifest.shell_blocks or [{"path": p} for p in manifest.rc_files]:
            rc_path = norm(str(rc.get("path", "")))
            if not rc_path or not os.path.isfile(rc_path):
                continue
            add(
                rc_path,
                kind=ActionKind.SHELL_RC,
                category="shell",
                reason="managed QWAN PATH block",
                source=manifest.path,
                roots=[norm(home), norm(cdir), norm(home / ".config")],
                details={
                    "start": str(rc.get("start") or "# >>> qwan initialize >>>"),
                    "end": str(rc.get("end") or "# <<< qwan initialize <<<"),
                },
            )

    # 2. Known global commands/shim in the managed bin directory.
    for name in options.commands or KNOWN_COMMANDS:
        candidate = os.path.join(bdir, name)
        if not path_exists(candidate):
            continue
        add(
            candidate,
            kind=ActionKind.SYMLINK if is_symlink(candidate) else ActionKind.FILE,
            category="command",
            reason="global QWAN command or shim",
            source="known-location",
            roots=[bdir, norm(home / ".local" / "bin")],
        )

    # 3. Completion files and other known completion locations.
    for candidate in completion_candidates(env_map):
        if not candidate.exists() and not candidate.is_symlink():
            continue
        if "qwan" not in candidate.name.lower() and "qwan" not in str(candidate).lower():
            continue
        # Only remove completion locations that look QWAN-owned.
        add(
            candidate,
            kind=ActionKind.SYMLINK if is_symlink(candidate) else ActionKind.FILE,
            category="completion",
            reason="QWAN shell completion",
            source="known-location",
            roots=_completion_roots(env_map),
        )

    # 4. Managed shell rc marker blocks (even without a manifest).
    for rc in shell_rc_candidates(env_map):
        if not os.path.isfile(rc):
            continue
        try:
            text = rc.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if any(pair[0] in text for pair in _MARKER_PAIRS):
            add(
                rc,
                kind=ActionKind.SHELL_RC,
                category="shell",
                reason="QWAN marker block in shell rc",
                source="known-location",
                roots=[norm(home), norm(home / ".config"), cdir],
            )

    # 5. Studio assets.
    if not plan.keep_data:
        for directory, label in studio_asset_dirs(env_map):
            if directory.exists() or directory.is_symlink():
                add(
                    directory,
                    kind=ActionKind.DIRECTORY,
                    category="studio",
                    reason=label,
                    source="known-location",
                    recursive=True,
                    roots=[ddir, qhome, norm(data_dir(env_map))],
                )

    # 6. Config files/directories when config purging is requested.
    if not plan.keep_config:
        for path in (
            config_dir(env_map) / "config.toml",
            config_dir(env_map) / "config.json",
            config_dir(env_map) / "studio" / "settings.toml",
            config_dir(env_map) / "studio" / "onboarding.json",
        ):
            if path.exists() or path.is_symlink():
                add(path, kind=ActionKind.FILE, category="config", reason="QWAN user config", source="known-location", roots=[cdir])
        for directory in (
            config_dir(env_map) / "studio",
            config_dir(env_map) / "completions",
        ):
            if directory.exists() and not directory.is_symlink():
                add(directory, kind=ActionKind.DIRECTORY, category="config", reason="QWAN config directory", source="known-location", recursive=True, roots=[cdir])
        # Config root itself only when it is exclusively QWAN-owned and empty-able.
        if config_dir(env_map).is_dir():
            add(config_dir(env_map), kind=ActionKind.DIRECTORY, category="config", reason="QWAN config directory (purge)", source="known-location", recursive=True, roots=[cdir, norm(home / ".config")])

    # 7. Managed data/state/cache/toolchain when data purging is requested.
    if not plan.keep_data:
        for directory, category, reason in (
            (toolchain_root(env_map), "toolchain", "managed toolchain installs"),
            (logs_dir(env_map), "logs", "QWAN logs"),
            (state_dir(env_map) / "studio", "state", "Studio state"),
            (cache_dir(env_map), "cache", "QWAN cache"),
        ):
            if directory.exists() or directory.is_symlink():
                add(
                    directory,
                    kind=ActionKind.SYMLINK if is_symlink(directory) else ActionKind.DIRECTORY,
                    category=category,
                    reason=reason,
                    source="known-location",
                    recursive=True,
                    roots=[ddir, sdir, cache, qhome, tc],
                )
        # Studio command state file in QWAN_HOME, but never models/projects.
        state_file = qwan_home(env_map) / "studio-state.json"
        if state_file.is_file() or state_file.is_symlink():
            add(state_file, kind=ActionKind.FILE, category="state", reason="Studio recent-state file", source="known-location", roots=[qhome])
        toolchain_state = Path(tc) / "state.json"
        if toolchain_state.is_file():
            add(toolchain_state, kind=ActionKind.FILE, category="toolchain", reason="toolchain state", source="known-location", roots=[tc])
        if data_dir(env_map).is_dir():
            add(data_dir(env_map), kind=ActionKind.DIRECTORY, category="data", reason="QWAN data directory (purge)", source="known-location", recursive=True, roots=[ddir, norm(home / ".local" / "share")])
    else:
        for directory, label in studio_asset_dirs(env_map):
            if directory.exists():
                plan.preserved.append(PreservedItem(str(directory), "studio-asset", "kept by --keep-data"))
        for directory, label in ((toolchain_root(env_map), "toolchain"), (cache_dir(env_map), "cache"), (state_dir(env_map), "state")):
            if directory.exists():
                plan.preserved.append(PreservedItem(str(directory), label, "kept by --keep-data"))

    # Explicitly preserve model/project paths even if a manifest tried to list them.
    preserved_paths = [norm(qhome) + os.sep + "models"]
    for action in list(plan.actions):
        if any(is_within(action.path, prefix) for prefix in preserved_paths):
            plan.actions.remove(action)
            plan.preserved.append(PreservedItem(action.path, "model", "model data is never removed"))
    if plan.keep_config:
        for path in (config_dir(env_map) / "config.toml", config_dir(env_map) / "config.json"):
            if path.exists():
                plan.preserved.append(PreservedItem(str(path), "config", "kept by --keep-config"))

    # Never allow actions on structurally protected paths.
    safe_actions: list[Action] = []
    for action in plan.actions:
        if protected_path(action.path):
            plan.warnings.append(f"skipped protected path: {action.path}")
            continue
        if not _is_under_any(action.path, managed_roots) and not _is_under_any(action.path, [norm(home)]):
            plan.warnings.append(f"skipped path outside managed roots: {action.path}")
            continue
        safe_actions.append(action)
    plan.actions = safe_actions
    return plan


def _remove_tree(path: Path) -> None:
    if path.is_symlink() or not path.is_dir():
        path.unlink()
        return
    for child in list(path.iterdir()):
        if child.is_symlink() or not child.is_dir():
            child.unlink()
        else:
            _remove_tree(child)
    path.rmdir()


def _scan_leftover_size(path: Path) -> tuple[str, int]:
    try:
        if path.is_symlink():
            return "symlink", 0
        if path.is_dir():
            return "directory", path_size(path)
        return "file", int(os.lstat(path).st_size)
    except OSError:
        return "file", 0


def compute_leftovers(
    plan: UninstallPlan,
    *,
    dry_run: bool,
    env: Optional[Mapping[str, str]] = None,
    result: Optional[UninstallResult] = None,
) -> list[Leftover]:
    """Scan recognised QWAN locations for paths remaining after uninstall.

    For dry runs, paths that are scheduled for removal are excluded so the
    report describes what would actually remain (kept config, skipped or
    failed removals, marker blocks, and preserved entries).
    """

    source = os.environ if env is None else env
    leftovers: dict[str, Leftover] = {}

    def add(item: Leftover) -> None:
        key = norm(item.path)
        if not key:
            return
        existing = leftovers.get(key)
        if existing is None:
            leftovers[key] = item
        elif item.size_bytes > existing.size_bytes:
            existing.size_bytes = item.size_bytes

    actions_by_path = {norm(action.path): action for action in plan.actions}
    planned_dirs: list[str] = []
    planned_paths: set[str] = set()
    for action in plan.actions:
        status = str(action.status or "").lower()
        if dry_run:
            if status.startswith("planned"):
                if action.kind == ActionKind.DIRECTORY:
                    planned_dirs.append(norm(action.path))
                else:
                    planned_paths.add(norm(action.path))
        elif status == ActionStatus.REMOVED.value:
            planned_paths.add(norm(action.path))

    def covered(path: str) -> bool:
        normalized = norm(path)
        if normalized in planned_paths:
            return True
        for directory in planned_dirs:
            if normalized == directory or is_within(normalized, directory):
                return True
        return False

    def add_path(path_str: str, category: str, reason: str = "") -> None:
        if not path_str:
            return
        path = Path(path_str)
        if not path_exists(path):
            return
        normalized = norm(str(path))
        if covered(normalized):
            return
        action = actions_by_path.get(normalized)
        if action is not None and str(action.status).lower() in {ActionStatus.FAILED.value, ActionStatus.SKIPPED.value}:
            if action.error and action.error != "already absent":
                reason = action.error
        kind, size = _scan_leftover_size(path)
        add(
            Leftover(
                path=normalized,
                category=category,
                kind=kind,
                size_bytes=size,
                reason=reason or "present after uninstall",
            )
        )

    # Global command shims.
    command_dir = Path(plan.bin_dir or bin_dir(source))
    for command in KNOWN_COMMANDS:
        add_path(str(command_dir / command), "bin")

    # Install manifests discovered/planned by the uninstaller.
    for manifest in plan.manifests:
        add_path(str(manifest), "manifest", "install manifest remains")

    # Managed data/toolchain/studio asset roots.
    for root_value in (
        plan.data_dir,
        str(qwan_home(source)),
        str(toolchain_root(source)),
        *[str(path) for path in studio_asset_dirs(source)],
        str(logs_dir(source)),
    ):
        if not root_value:
            continue
        add_path(root_value, "data")

    # Config/state/cache directories (kept or partially removed).
    if plan.keep_config and plan.config_dir:
        config_path = Path(plan.config_dir)
        if path_exists(config_path) and not covered(str(config_path)):
            kind, size = _scan_leftover_size(config_path)
            add(
                Leftover(
                    path=norm(str(config_path)),
                    category="config",
                    kind=kind,
                    size_bytes=size,
                    reason="config kept by --keep-config (use --purge-config to remove)",
                )
            )
    else:
        add_path(plan.config_dir, "config")
    if plan.keep_data:
        for root_value in (plan.data_dir, plan.state_dir, plan.cache_dir):
            if root_value and path_exists(root_value) and not covered(root_value):
                kind, size = _scan_leftover_size(Path(root_value))
                add(
                    Leftover(
                        path=norm(root_value),
                        category="state" if root_value != plan.data_dir else "data",
                        kind=kind,
                        size_bytes=size,
                        reason="data kept by --keep-data",
                    )
                )
    else:
        add_path(plan.state_dir, "state")
        add_path(plan.cache_dir, "cache")

    # Completion files.
    for candidate in completion_candidates(source):
        add_path(str(candidate), "completion")

    # Shell rc marker blocks.
    for rc_path_str in shell_rc_candidates(source):
        rc_path = Path(rc_path_str)
        if not rc_path.is_file() or covered(str(rc_path)):
            continue
        if any(str(rc_path) == str(action.path) and str(action.status).lower() == ActionStatus.REMOVED.value for action in plan.actions):
            continue
        try:
            text = rc_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        marker_present = any(pair[0] in text or pair[1] in text for pair in _MARKER_PAIRS)
        if marker_present:
            add(
                Leftover(
                    path=norm(str(rc_path)),
                    category="shell",
                    kind="file",
                    size_bytes=0,
                    reason="QWAN PATH marker block remains",
                )
            )

    # Preserved and kept entries that still exist.
    preserved_paths: list[tuple[str, str, str]] = []
    for item in plan.preserved:
        preserved_paths.append((item.path, item.category, item.reason))
    if result is not None:
        for entry in result.kept:
            if isinstance(entry, Mapping):
                preserved_paths.append(
                    (
                        str(entry.get("path", "") or ""),
                        str(entry.get("category", "other") or "other"),
                        str(entry.get("reason", "preserved") or "preserved"),
                    )
                )
    for path_str, category, reason in preserved_paths:
        if not path_str:
            continue
        path = Path(path_str)
        if not path_exists(path):
            continue
        normalized = norm(str(path))
        if normalized in leftovers:
            continue
        # Avoid duplicating a child already covered by a leftover directory.
        if any(existing != normalized and is_within(normalized, existing) for existing in leftovers):
            continue
        kind, size = _scan_leftover_size(path)
        add(
            Leftover(
                path=normalized,
                category=category,
                kind=kind,
                size_bytes=size,
                reason=reason,
            )
        )

    return sorted(leftovers.values(), key=lambda item: (item.category, item.path))


def execute_uninstall_plan(
    plan: UninstallPlan,
    *,
    dry_run: Optional[bool] = None,
    force: Optional[bool] = None,
    env: Optional[Mapping[str, str]] = None,
) -> UninstallResult:
    """Apply a plan (or simulate it) and return a structured result."""

    simulate = plan.dry_run if dry_run is None else bool(dry_run)
    use_force = plan.force if force is None else bool(force)
    result = UninstallResult(status=Status.OK, dry_run=simulate)
    result.kept = [item.to_dict() for item in plan.preserved]
    result.warnings = list(plan.warnings)

    for action in plan.actions:
        path = Path(action.path)
        existed_before = path_exists(path)
        before_size = path_size(path) if existed_before else 0
        if not existed_before:
            action.status = ActionStatus.SKIPPED.value
            action.error = "already absent"
            # Omit already-absent paths from removed list except dry-run plan.
            if simulate:
                result.removed.append(action)
            continue
        if projected_protected := protected_path(path):
            action.status = ActionStatus.SKIPPED.value
            action.error = "protected path"
            result.warnings.append(f"refused protected path: {action.path}")
            action.details["projected_protected"] = projected_protected
            result.kept.append({"path": action.path, "category": action.category, "reason": "protected path"})
            continue
        if simulate:
            action.status = ActionStatus.PLANNED.value
            action.size_bytes = before_size
            action.bytes_freed = before_size
            result.removed.append(action)
            result.bytes_freed += before_size
            continue
        try:
            if action.kind == ActionKind.SHELL_RC:
                text = path.read_text(encoding="utf-8", errors="replace")
                updated, removed = strip_qwan_blocks(
                    text,
                    start=str(action.details.get("start") or "") or None,
                    end=str(action.details.get("end") or "") or None,
                )
                if removed <= 0:
                    action.status = ActionStatus.SKIPPED.value
                    action.error = "no QWAN marker block found"
                    result.warnings.append(f"no QWAN marker block found in {action.path}")
                    continue
                _atomic_write_text(path, updated)
                action.bytes_freed = max(0, len(text.encode("utf-8")) - len(updated.encode("utf-8")))
                if action.details.get("remove_if_empty") and not updated.strip():
                    try:
                        path.unlink()
                    except OSError:
                        pass
            elif action.kind == ActionKind.SYMLINK or is_symlink(path):
                target = os.readlink(path) if path.is_symlink() else ""
                path.unlink()
                action.bytes_freed = before_size
                action.details["symlink_target"] = target
            elif action.kind == ActionKind.DIRECTORY or action.recursive:
                if path.is_dir() and not path.is_symlink():
                    _remove_tree(path)
                    action.bytes_freed = before_size
                else:
                    path.unlink()
                    action.bytes_freed = before_size
            else:
                path.unlink()
                action.bytes_freed = before_size
            action.status = ActionStatus.REMOVED.value
            result.removed.append(action)
            result.bytes_freed += action.bytes_freed
        except OSError as exc:
            action.status = ActionStatus.FAILED.value
            action.error = f"{type(exc).__name__}: {exc}"
            result.errors.append(f"{action.path}: {action.error}")
            result.removed.append(action)
        except Exception as exc:
            action.status = ActionStatus.FAILED.value
            action.error = f"{type(exc).__name__}: {exc}"
            result.errors.append(f"{action.path}: {action.error}")
            result.removed.append(action)

    if result.errors:
        result.status = Status.FAIL
    result.leftovers = compute_leftovers(plan, dry_run=simulate, env=env, result=result)
    result.leftover_bytes = sum(item.size_bytes for item in result.leftovers)
    result.package_hint = (
        "The Python package is not removed by this command. "
        "Uninstall qwan-cli with your Python installer (for example: pip uninstall qwan-cli)."
    )
    return result


@dataclass
class UninstallOptions:
    dry_run: bool = False
    yes: bool = False
    no_input: bool = False
    force: bool = False
    keep_config: bool = True
    keep_data: bool = False
    manifests: list[str] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    report_path: Optional[str] = None
    env: Optional[Mapping[str, str]] = None


def confirm_uninstall(
    plan: UninstallPlan,
    *,
    yes: bool = False,
    stdin: Optional[TextIO] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    interactive_ok: bool = True,
) -> bool:
    """Require explicit confirmation for destructive operations."""

    import sys

    out = stdout or sys.stdout
    err = stderr or sys.stderr
    if plan.dry_run or yes:
        return True
    if not interactive_ok:
        raise LifecycleError(
            "confirmation required: pass --yes to uninstall non-interactively",
            code="E_CONFIRMATION_REQUIRED",
            exit_code=EXIT_USAGE,
            hints=["re-run with --yes, or use --dry-run to preview"],
        )
    source = stdin or sys.stdin
    is_tty = bool(getattr(source, "isatty", lambda: False)()) and bool(getattr(out, "isatty", lambda: False)())
    if not is_tty:
        raise LifecycleError(
            "confirmation required in non-interactive session: pass --yes",
            code="E_CONFIRMATION_REQUIRED",
            exit_code=EXIT_USAGE,
            hints=["re-run with --yes, or use --dry-run to preview"],
        )
    err.write("The following QWAN files will be removed:\n")
    for action in plan.actions:
        err.write(f"  {action.category:10s} {action.path}\n")
    err.write("Project files, models, and configuration are preserved according to options.\n")
    err.write("Proceed? [y/N] ")
    err.flush()
    try:
        answer = source.readline()
    except KeyboardInterrupt:
        err.write("\nAborted.\n")
        return False
    return answer.strip().lower() in {"y", "yes"}


def uninstall(
    options: Optional[UninstallOptions] = None,
    *,
    stdin: Optional[TextIO] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
) -> tuple[UninstallPlan, UninstallResult]:
    """Build, confirm (when needed), and execute an uninstall plan."""

    opts = options or UninstallOptions()
    env = os.environ if opts.env is None else opts.env
    plan = build_uninstall_plan(opts, env=env)
    if not plan.actions:
        result = UninstallResult(
            status=Status.OK,
            dry_run=opts.dry_run,
            kept=[item.to_dict() for item in plan.preserved],
            warnings=list(plan.warnings),
            package_hint="Nothing to remove. The Python package is not removed by this command.",
        )
        return plan, result
    if not confirm_uninstall(
        plan,
        yes=bool(opts.yes or opts.force),
        stdin=stdin,
        stdout=stdout,
        stderr=stderr,
        interactive_ok=not opts.no_input,
    ):
        raise LifecycleError(
            "uninstall cancelled",
            code="E_CANCELLED",
            exit_code=EXIT_CANCELLED,
        )
    # For shell rc actions, mark removal if the manifest declared the rc file
    # was created by the installer and becomes empty after stripping.
    result = execute_uninstall_plan(plan, dry_run=opts.dry_run, force=opts.force, env=env)
    return plan, result


__all__ = [
    "KNOWN_COMMANDS",
    "UninstallOptions",
    "build_uninstall_plan",
    "compute_leftovers",
    "confirm_uninstall",
    "execute_uninstall_plan",
    "strip_qwan_blocks",
    "uninstall",
]
