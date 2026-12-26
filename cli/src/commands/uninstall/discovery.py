"""Discovery and planning for the QWAN uninstaller.

Combines the install manifest (when present) with known QWAN install, config,
state, cache, completion, and shell-profile locations to produce an explicit,
reviewable :class:`~commands.uninstall.models.UninstallPlan`.
"""

from __future__ import annotations

import glob
import os
from dataclasses import dataclass, field
from typing import Iterable, Mapping, Sequence

from . import manifest as manifest_mod
from . import shell_snippets
from .models import (
    KIND_DIRECTORY,
    KIND_FILE,
    KIND_SHELL_RC,
    KIND_SYMLINK,
    Action,
    PreservedItem,
    UninstallPlan,
)
from .safety import (
    SHELL_RC_BASENAMES,
    dedupe_paths,
    is_protected_artifact,
    is_protected_dir_name,
    is_safe_dedicated_dir,
    is_safe_prefix,
    is_shell_rc_path,
    is_strictly_within,
    is_within,
    lstat_size,
    norm,
    path_size,
)

KNOWN_BIN_NAMES = ("qwan", "qwan-compile", "qwan-run", "qwan-uninstall")
KNOWN_PREFIX_FILES = (
    ("bin/qwan", "bin"),
    ("bin/qwan-compile", "bin"),
    ("bin/qwan-run", "bin"),
    ("bin/qwan-uninstall", "bin"),
    ("lib/libqwan.a", "lib"),
    ("lib/pkgconfig/qwan.pc", "lib"),
)
KNOWN_PREFIX_DIRS = (
    ("share/qwan", "share"),
    ("lib/qwan", "lib"),
    ("lib/qwan-cli", "lib"),
    ("include/qbin", "include"),
    ("lib/cmake/qwan", "lib"),
    ("share/doc/qwan", "share"),
)
SYSTEM_SAFE_PARENTS = (
    "/etc/profile.d",
    "/etc/bash_completion.d",
    "/etc/fish/conf.d",
    "/usr/share",
    "/usr/lib",
    "/opt",
)
CATEGORY_ORDER = {
    "bin": 0,
    "lib": 1,
    "include": 2,
    "package": 3,
    "share": 4,
    "data": 5,
    "completion": 6,
    "shell": 7,
    "state": 8,
    "cache": 9,
    "config": 10,
    "manifest": 11,
    "other": 12,
}


class UninstallError(Exception):
    """Fatal, user-facing planning error (bad explicit arguments)."""


@dataclass
class Environment:
    home: str
    cwd: str
    repo_root: str | None
    env: Mapping[str, str]
    config_home: str
    data_home: str
    state_home: str
    cache_home: str
    config_dir: str
    state_dirs: list[str] = field(default_factory=list)
    cache_dirs: list[str] = field(default_factory=list)
    data_dirs: list[str] = field(default_factory=list)
    prefixes: list[str] = field(default_factory=list)
    completion_files: list[str] = field(default_factory=list)
    rc_files: list[str] = field(default_factory=list)
    extra_roots: list[str] = field(default_factory=list)


def _looks_like_repo(path: str) -> bool:
    return (
        os.path.isfile(os.path.join(path, "VERSION"))
        and os.path.isfile(os.path.join(path, "Makefile"))
        and os.path.isdir(os.path.join(path, "cli", "src"))
    )


def detect_repo_root() -> str | None:
    module_path = os.path.abspath(__file__)
    current = os.path.dirname(module_path)
    for _ in range(8):
        if _looks_like_repo(current):
            return norm(current)
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    try:
        cwd = norm(os.getcwd())
    except OSError:
        return None
    if _looks_like_repo(cwd):
        return cwd
    return None


def _resolve_home(env: Mapping[str, str]) -> str:
    home = env.get("HOME", "").strip()
    if home:
        return norm(home)
    return norm(os.path.expanduser("~"))


def _xdg_base(env: Mapping[str, str], var: str, home: str, fallback_rel: str) -> str:
    value = env.get(var, "").strip()
    if value and os.path.isabs(value):
        return norm(value)
    return norm(os.path.join(home, fallback_rel))


def _env_dir(env: Mapping[str, str], key: str, default: str) -> str:
    value = env.get(key, "").strip()
    if value:
        if os.path.isabs(value):
            return norm(value)
        return norm(os.path.join(default, value))
    return norm(default)


def _split_prefix_env(value: str) -> list[str]:
    if not value:
        return []
    # PATH-style list; also tolerate comma-separated prefixes.
    pieces: list[str] = []
    for part in value.replace(",", os.pathsep).split(os.pathsep):
        part = part.strip()
        if part:
            pieces.append(part)
    return pieces


def completion_candidates(home: str, config_home: str, data_home: str, prefixes: Sequence[str]) -> list[str]:
    candidates = [
        os.path.join(data_home, "bash-completion", "completions", "qwan"),
        os.path.join(data_home, "bash_completion.d", "qwan"),
        os.path.join(home, ".bash_completion.d", "qwan"),
        os.path.join(home, ".local", "share", "bash-completion", "completions", "qwan"),
        os.path.join(home, ".zsh", "completions", "_qwan"),
        os.path.join(home, ".zfunc", "_qwan"),
        os.path.join(data_home, "zsh", "site-functions", "_qwan"),
        os.path.join(home, ".local", "share", "zsh", "site-functions", "_qwan"),
        os.path.join(config_home, "fish", "completions", "qwan.fish"),
        os.path.join(home, ".config", "fish", "completions", "qwan.fish"),
        os.path.join(data_home, "fish", "vendor_completions.d", "qwan.fish"),
    ]
    for prefix in prefixes:
        base = norm(prefix)
        candidates.extend(
            [
                os.path.join(base, "share", "bash-completion", "completions", "qwan"),
                os.path.join(base, "share", "zsh", "site-functions", "_qwan"),
                os.path.join(base, "share", "fish", "vendor_completions.d", "qwan.fish"),
            ]
        )
    return dedupe_paths(candidates)


def shell_rc_candidates(home: str, config_home: str) -> list[str]:
    candidates = [
        os.path.join(home, ".bashrc"),
        os.path.join(home, ".bash_profile"),
        os.path.join(home, ".bash_login"),
        os.path.join(home, ".bash_aliases"),
        os.path.join(home, ".profile"),
        os.path.join(home, ".zshrc"),
        os.path.join(home, ".zprofile"),
        os.path.join(home, ".zshenv"),
        os.path.join(config_home, "fish", "config.fish"),
        os.path.join(home, ".config", "fish", "config.fish"),
    ]
    return dedupe_paths(candidates)


def fish_dropin_candidates(home: str, config_home: str) -> list[str]:
    return dedupe_paths(
        [
            os.path.join(config_home, "fish", "conf.d", "qwan.fish"),
            os.path.join(home, ".config", "fish", "conf.d", "qwan.fish"),
        ]
    )


def build_environment(
    env: Mapping[str, str] | None = None,
    extra_prefixes: Sequence[str] = (),
) -> Environment:
    env_map = dict(os.environ if env is None else env)
    home = _resolve_home(env_map)
    cwd = norm(os.getcwd())
    repo_root = detect_repo_root()
    config_home = _xdg_base(env_map, "XDG_CONFIG_HOME", home, ".config")
    data_home = _xdg_base(env_map, "XDG_DATA_HOME", home, ".local/share")
    state_home = _xdg_base(env_map, "XDG_STATE_HOME", home, ".local/state")
    cache_home = _xdg_base(env_map, "XDG_CACHE_HOME", home, ".cache")

    config_dir = _env_dir(env_map, "QWAN_CONFIG_DIR", os.path.join(config_home, "qwan"))

    state_dirs = dedupe_paths(
        [
            _env_dir(env_map, "QWAN_STATE_DIR", os.path.join(state_home, "qwan")),
            os.path.join(home, ".local", "state", "qwan"),
        ]
    )
    cache_dirs = dedupe_paths(
        [
            _env_dir(env_map, "QWAN_CACHE_DIR", os.path.join(cache_home, "qwan")),
            os.path.join(home, ".cache", "qwan"),
        ]
    )
    data_dirs = dedupe_paths(
        [
            _env_dir(env_map, "QWAN_DATA_DIR", os.path.join(data_home, "qwan")),
            os.path.join(home, ".local", "share", "qwan"),
        ]
    )

    explicit: list[str] = []
    for prefix in extra_prefixes:
        explicit.append(norm(prefix))
    for prefix in _split_prefix_env(env_map.get("QWAN_PREFIX", "")):
        explicit.append(norm(prefix))
    # Default user prefix first, then system prefix candidates.
    explicit.extend([os.path.join(home, ".local"), "/usr/local"])
    prefixes = dedupe_paths(explicit)

    return Environment(
        home=home,
        cwd=cwd,
        repo_root=repo_root,
        env=env_map,
        config_home=config_home,
        data_home=data_home,
        state_home=state_home,
        cache_home=cache_home,
        config_dir=config_dir,
        state_dirs=state_dirs,
        cache_dirs=cache_dirs,
        data_dirs=data_dirs,
        prefixes=prefixes,
        completion_files=completion_candidates(home, config_home, data_home, prefixes),
        rc_files=shell_rc_candidates(home, config_home),
    )


def _is_system_custom_allowed(path: str) -> bool:
    p = norm(path)
    base = os.path.basename(p).lower()
    if "qwan" not in base:
        return False
    return any(is_within(p, parent) for parent in SYSTEM_SAFE_PARENTS)


PRODUCT_PREFIX_DIRS = (
    "share/qwan",
    "lib/qwan",
    "lib/qwan-cli",
    "include/qbin",
    "lib/cmake/qwan",
    "share/doc/qwan",
)


def _is_known_product_path(path: str, env_obj: Environment) -> bool:
    """True for paths that are unambiguously part of a QWAN installation."""

    p = norm(path)
    for root in (
        env_obj.config_dir,
        *env_obj.state_dirs,
        *env_obj.cache_dirs,
        *env_obj.data_dirs,
        *env_obj.extra_roots,
    ):
        if root and is_within(p, root):
            return True
    for prefix in env_obj.prefixes:
        base = norm(prefix)
        for rel in PRODUCT_PREFIX_DIRS:
            if is_within(p, os.path.join(base, rel)):
                return True
        try:
            relative = os.path.relpath(p, base)
        except ValueError:
            relative = ""
        parts = relative.split(os.sep)
        if (
            len(parts) >= 4
            and parts[0] in {"lib", "lib64"}
            and parts[1].startswith("python")
            and parts[2] == "site-packages"
            and (parts[3] == "qwan_cli" or parts[3].startswith("qwan_cli-"))
        ):
            return True
    if "qwan" in os.path.basename(p).lower():
        return True
    return False


def _is_allowed_manifest_path(path: str, env_obj: Environment) -> bool:
    p = norm(path)
    if p == os.sep or p in {env_obj.home, env_obj.cwd}:
        return False
    if env_obj.repo_root and is_within(p, env_obj.repo_root):
        return False
    if is_protected_artifact(p):
        return False
    if _is_known_product_path(p, env_obj):
        return True
    for prefix in env_obj.prefixes:
        if is_within(p, prefix):
            if "qwan" in os.path.basename(norm(prefix)).lower():
                return True
    if _is_system_custom_allowed(p):
        return True
    return False


def infer_category(path: str, env_obj: Environment, manifest_category: str = "other") -> str:
    if manifest_category and manifest_category != "other":
        return manifest_category
    p = norm(path)
    if is_within(p, env_obj.config_dir):
        return "config"
    for cache_dir in env_obj.cache_dirs:
        if is_within(p, cache_dir):
            return "cache"
    for state_dir in env_obj.state_dirs:
        if is_within(p, state_dir):
            return "state"
    for data_dir in env_obj.data_dirs:
        if is_within(p, data_dir):
            return "data"
    base = os.path.basename(p)
    parts = p.split(os.sep)
    if (
        "completions" in parts
        or "bash-completion" in parts
        or "site-functions" in parts
        or "vendor_completions.d" in parts
        or base in {"_qwan"}
    ):
        return "completion"
    if "conf.d" in parts and base == "qwan.fish":
        return "shell"
    if "/bin/" in p or os.path.basename(p).startswith("qwan"):
        if os.path.basename(p) in KNOWN_BIN_NAMES:
            return "bin"
    if "/include/qbin" in p:
        return "include"
    if "/site-packages/" in p:
        return "package"
    if "/share/" in p:
        return "share"
    if "/lib" in p or p.endswith(".pc"):
        return "lib"
    return manifest_category or "other"


def _sort_action_key(action: Action) -> tuple[int, str]:
    return (CATEGORY_ORDER.get(action.category, 99), action.path)


def _merge_sources(action: Action, sources: Iterable[str]) -> None:
    for source in sources:
        if source and source not in action.sources:
            action.sources.append(source)


def _merge_action(actions: dict[str, Action], new_action: Action) -> None:
    existing = actions.get(new_action.path)
    if existing is None:
        actions[new_action.path] = new_action
        return
    _merge_sources(existing, new_action.sources)
    if new_action.kind == KIND_DIRECTORY or new_action.recursive:
        was_directory = existing.kind == KIND_DIRECTORY
        if not was_directory:
            # Upgrade a stray file action to a directory action using the
            # directory action's ownership rules (never inherit a file's
            # unconstrained ownership).
            existing.kind = KIND_DIRECTORY
            existing.recursive = True
            existing.owned_paths = new_action.owned_paths
            existing.details.update(new_action.details)
        else:
            existing.recursive = True
            existing_dedicated = (
                existing.owned_paths is None or bool(existing.details.get("dedicated"))
            )
            new_dedicated = (
                new_action.owned_paths is None or bool(new_action.details.get("dedicated"))
            )
            if existing_dedicated or new_dedicated:
                existing.owned_paths = None
                existing.details["dedicated"] = True
            elif existing.owned_paths is not None and new_action.owned_paths is not None:
                existing.owned_paths = existing.owned_paths & new_action.owned_paths
    elif existing.kind == KIND_SHELL_RC or new_action.kind == KIND_SHELL_RC:
        existing.kind = KIND_SHELL_RC
        existing.recursive = False
        existing.owned_paths = None
    if CATEGORY_ORDER.get(new_action.category, 99) > CATEGORY_ORDER.get(existing.category, 99):
        existing.category = new_action.category
    if new_action.reason and new_action.reason not in existing.reason:
        existing.reason = f"{existing.reason}; {new_action.reason}"
    if new_action.details:
        existing.details.update(new_action.details)
    if existing.kind == KIND_DIRECTORY and existing.owned_paths is None:
        existing.details["dedicated"] = True


def _compute_removable_bytes(
    path: str,
    *,
    owned_paths: set[str] | None,
    is_dir: bool,
) -> tuple[int, list[str]]:
    """Return (removable size, protected paths inside a directory)."""

    if not os.path.lexists(path):
        return 0, []
    protected: list[str] = []
    if not is_dir:
        if is_protected_artifact(path):
            return 0, [path]
        return lstat_size(path), []

    if is_protected_artifact(path) and os.path.basename(norm(path)) not in {
        "qwan",
        "qwan-cli",
        "qbin",
    }:
        return 0, [path]

    total = 0
    for root, dirs, files in os.walk(path, followlinks=False):
        kept_dirs: list[str] = []
        for name in dirs:
            child = os.path.join(root, name)
            if is_protected_dir_name(name):
                protected.append(child)
                continue
            try:
                if os.path.islink(child):
                    # Symlinked directories are unlinked, not descended into.
                    if owned_paths is None or norm(child) in owned_paths:
                        total += lstat_size(child)
                    else:
                        protected.append(child)
                    continue
            except OSError:
                continue
            kept_dirs.append(name)
        dirs[:] = kept_dirs
        for name in files:
            child = os.path.join(root, name)
            if is_protected_artifact(child):
                protected.append(child)
                continue
            if owned_paths is not None and norm(child) not in owned_paths:
                protected.append(child)
                continue
            total += lstat_size(child)
    return total, protected


def build_plan(
    *,
    env: Mapping[str, str] | None = None,
    extra_prefixes: Sequence[str] = (),
    extra_manifests: Sequence[str] = (),
    extra_rc_files: Sequence[str] = (),
    keep_config: bool = True,
    force: bool = False,
) -> tuple[UninstallPlan, list[str]]:
    """Build a complete uninstall plan.

    Returns ``(plan, errors)``. Hard errors (e.g. an explicitly requested
    manifest is missing) are returned in ``errors``; soft issues are recorded
    in ``plan.warnings``.
    """

    env_obj = build_environment(env, extra_prefixes)
    errors: list[str] = []
    warnings: list[str] = []
    extra_rc_files = [norm(path) for path in extra_rc_files]

    for raw in extra_prefixes:
        p = norm(raw)
        if not is_safe_prefix(p, env_obj.home, env_obj.cwd, env_obj.repo_root):
            errors.append(f"refusing unsafe install prefix: {p}")
    env_prefixes = _split_prefix_env(env_obj.env.get("QWAN_PREFIX", ""))
    for raw in env_prefixes:
        p = norm(raw)
        if not is_safe_prefix(p, env_obj.home, env_obj.cwd, env_obj.repo_root):
            warnings.append(f"ignoring unsafe QWAN_PREFIX: {p}")

    # --- manifests -----------------------------------------------------
    candidates = manifest_mod.candidate_manifest_paths(
        env_obj.prefixes,
        env_obj.config_dir,
        env_obj.state_dirs,
        env_obj.data_dirs,
        dict(env_obj.env),
    )
    default_prefix = os.path.join(env_obj.home, ".local")
    manifests, manifest_errors, manifest_warnings = manifest_mod.discover_manifests(
        extra_manifests,
        candidates,
        default_prefix,
        fallback_prefix=default_prefix,
    )
    errors.extend(manifest_errors)
    warnings.extend(manifest_warnings)

    valid_manifests: list[manifest_mod.ParsedManifest] = []
    for parsed in manifests:
        if not is_safe_prefix(parsed.info.prefix, env_obj.home, env_obj.cwd, env_obj.repo_root):
            warnings.append(
                f"ignoring manifest {parsed.info.path}: unsafe prefix {parsed.info.prefix!r}"
            )
            parsed.info.warnings.append("prefix rejected by safety policy")
            continue
        valid_manifests.append(parsed)

    # Include manifest-declared prefixes in the search space.
    all_prefixes = list(env_obj.prefixes)
    for parsed in valid_manifests:
        if parsed.info.prefix not in all_prefixes:
            all_prefixes.append(parsed.info.prefix)
    env_obj.prefixes = dedupe_paths(all_prefixes)
    env_obj.completion_files = completion_candidates(
        env_obj.home, env_obj.config_home, env_obj.data_home, env_obj.prefixes
    )

    # Validate dedicated dirs from env; fall back to safe defaults if unsafe.
    for attr in ("config_dir",):
        value = getattr(env_obj, attr)
        if not is_safe_dedicated_dir(value, env_obj.home, env_obj.cwd, env_obj.repo_root):
            errors.append(f"refusing unsafe config directory: {value}")

    def valid_safe_dirs(dirs: list[str], label: str) -> list[str]:
        result: list[str] = []
        for directory in dirs:
            if is_safe_dedicated_dir(directory, env_obj.home, env_obj.cwd, env_obj.repo_root):
                result.append(directory)
            else:
                warnings.append(f"ignoring unsafe {label} directory: {directory}")
        return result

    env_obj.state_dirs = valid_safe_dirs(env_obj.state_dirs, "state")
    env_obj.cache_dirs = valid_safe_dirs(env_obj.cache_dirs, "cache")
    env_obj.data_dirs = valid_safe_dirs(env_obj.data_dirs, "data")

    # Collect manifest entries first so directory ownership sets can reference
    # every manifest-declared path.
    manifest_file_entries: list[manifest_mod.ManifestEntry] = []
    manifest_dir_entries: list[tuple[manifest_mod.ParsedManifest, manifest_mod.ManifestEntry]] = []
    manifest_dedicated: list[tuple[manifest_mod.ParsedManifest, manifest_mod.DedicatedDirEntry]] = []
    shell_custom_pairs: dict[str, list[tuple[str, str]]] = {}
    shell_dropins: list[tuple[str, str]] = []  # (path, source)

    for parsed in valid_manifests:
        for entry in parsed.files:
            if entry.kind == "directory":
                manifest_dir_entries.append((parsed, entry))
            else:
                manifest_file_entries.append(entry)
        for entry in parsed.directories:
            manifest_dir_entries.append((parsed, entry))
        for dedicated in parsed.dedicated_dirs:
            manifest_dedicated.append((parsed, dedicated))
        for block in parsed.shell_blocks:
            rc_path = block.path
            source = f"manifest:{parsed.info.path}"
            if not (is_shell_rc_path(rc_path) or rc_path in env_obj.rc_files or rc_path in extra_rc_files or _is_system_custom_allowed(rc_path)):
                warnings.append(f"semantics: manifest shell block path refused by safety policy: {rc_path}")
                continue
            if os.path.basename(rc_path) == "qwan.fish" and "conf.d" in rc_path:
                shell_dropins.append((rc_path, source))
            else:
                if rc_path not in env_obj.rc_files:
                    env_obj.rc_files.append(rc_path)
                shell_custom_pairs.setdefault(rc_path, []).append(
                    (block.start_marker, block.end_marker)
                )

    manifest_all_paths: set[str] = {norm(entry.path) for entry in manifest_file_entries}
    for _, entry in manifest_dir_entries:
        manifest_all_paths.add(norm(entry.path))
    for _, dedicated in manifest_dedicated:
        manifest_all_paths.add(norm(dedicated.path))

    actions: dict[str, Action] = {}
    preserved: list[PreservedItem] = []

    def add_preserved(path: str, category: str, reason: str, source: str = "") -> None:
        p = norm(path)
        for item in preserved:
            if item.path == p and item.reason == reason:
                return
        size = path_size(p)
        preserved.append(PreservedItem(path=p, category=category, reason=reason, size_bytes=size, source=source))

    def is_dedicated_target(path: str) -> bool:
        for root in [*env_obj.state_dirs, *env_obj.cache_dirs, *env_obj.data_dirs, env_obj.config_dir]:
            if norm(path) == root or is_within(path, root):
                return True
        for prefix in env_obj.prefixes:
            rel = os.path.relpath(norm(path), prefix)
            first = rel.split(os.sep)[0] if rel and not rel.startswith("..") else ""
            if first in {"share", "lib", "lib64"} and (
                is_within(norm(path), os.path.join(prefix, "share", "qwan"))
                or is_within(norm(path), os.path.join(prefix, "lib", "qwan"))
                or is_within(norm(path), os.path.join(prefix, "lib", "qwan-cli"))
            ):
                return True
        return False

    # --- manifest dedicated dirs --------------------------------------
    for parsed, dedicated in manifest_dedicated:
        path = norm(dedicated.path)
        category = dedicated.category
        if category == "config":
            if keep_config:
                if os.path.lexists(path):
                    add_preserved(path, "config", "kept by default (--keep-config)", f"manifest:{parsed.info.path}")
                continue
            if path != env_obj.config_dir and not is_safe_dedicated_dir(path, env_obj.home, env_obj.cwd, env_obj.repo_root):
                warnings.append(f"manifest config_dir refused by safety policy: {path}")
                continue
            if not path:
                continue
            if path not in env_obj.extra_roots:
                env_obj.extra_roots.append(path)
            _merge_action(
                actions,
                Action(
                    path=path,
                    kind=KIND_DIRECTORY,
                    category="config",
                    reason="install manifest config directory (--purge-config)",
                    sources=[f"manifest:{parsed.info.path}"],
                    recursive=True,
                    owned_paths=None,
                    details={"dedicated": True},
                ),
            )
            continue
        if path not in env_obj.state_dirs and path not in env_obj.cache_dirs and path not in env_obj.data_dirs:
            # Manifest may record a relocated state/cache/data directory. Only
            # trust it when it looks QWAN-specific and is safe to remove.
            base = os.path.basename(path).lower()
            if "qwan" not in base or not is_safe_dedicated_dir(path, env_obj.home, env_obj.cwd, env_obj.repo_root):
                warnings.append(f"manifest {category}_dir refused by safety policy: {path}")
                continue
            if category == "state":
                env_obj.state_dirs.append(path)
            elif category == "cache":
                env_obj.cache_dirs.append(path)
            elif category == "data":
                env_obj.data_dirs.append(path)
        if os.path.lexists(path):
            _merge_action(
                actions,
                Action(
                    path=path,
                    kind=KIND_DIRECTORY,
                    category=category if category in {"state", "cache", "data"} else "share",
                    reason=f"install manifest {category} directory",
                    sources=[f"manifest:{parsed.info.path}"],
                    recursive=True,
                    owned_paths=None,
                    details={"dedicated": True},
                ),
            )

    # --- manifest files -----------------------------------------------
    for entry in manifest_file_entries:
        path = norm(entry.path)
        source = "manifest"
        # Identify the owning manifest source for reporting.
        for parsed in valid_manifests:
            if any(norm(e.path) == path for e in parsed.files):
                source = f"manifest:{parsed.info.path}"
                break
        category = infer_category(path, env_obj, entry.category)
        if is_shell_rc_path(path):
            warnings.append(f"manifest lists shell rc file as a whole file; only marker blocks are removed: {path}")
            continue
        if keep_config and (category == "config" or is_within(path, env_obj.config_dir)):
            if os.path.lexists(path) and not is_within(path, env_obj.config_dir):
                add_preserved(path, "config", "kept by default (--keep-config)", source)
            continue
        if is_protected_artifact(path):
            if os.path.lexists(path):
                add_preserved(path, category, "protected user/model artifact (never deleted)", source)
                warnings.append(f"protected user/model artifact listed in manifest was preserved: {path}")
            continue
        if not _is_allowed_manifest_path(path, env_obj):
            if os.path.lexists(path):
                add_preserved(path, category, "path outside recognised QWAN install locations", source)
                warnings.append(f"manifest path refused by safety policy: {path}")
            continue
        kind = KIND_SYMLINK if entry.kind == "symlink" else KIND_FILE
        if entry.kind == "directory":
            continue  # handled via directory entries only
        _merge_action(
            actions,
            Action(
                path=path,
                kind=kind,
                category=category,
                reason="install manifest file",
                sources=[source],
                recursive=False,
                owned_paths=None,
            ),
        )

    # --- manifest directories -----------------------------------------
    for parsed, entry in manifest_dir_entries:
        path = norm(entry.path)
        source = f"manifest:{parsed.info.path}"
        category = infer_category(path, env_obj, entry.category)
        if category == "config" and keep_config:
            if os.path.lexists(path):
                add_preserved(path, "config", "kept by default (--keep-config)", source)
            continue
        if is_protected_artifact(path):
            if os.path.lexists(path):
                add_preserved(path, category, "protected user/model directory (never deleted)", source)
                warnings.append(f"protected directory listed in manifest was preserved: {path}")
            continue
        if not _is_allowed_manifest_path(path, env_obj):
            if os.path.lexists(path):
                add_preserved(path, category, "path outside recognised QWAN install locations", source)
                warnings.append(f"manifest directory refused by safety policy: {path}")
            continue
        if is_dedicated_target(path):
            owned: set[str] | None = None
        elif force and "qwan" in os.path.basename(path).lower() and is_safe_dedicated_dir(
            path, env_obj.home, env_obj.cwd, env_obj.repo_root
        ):
            owned = None
        else:
            owned = {p for p in manifest_all_paths if is_within(p, path)}
            # Include the directory path itself for clarity.
            owned.add(path)
        _merge_action(
            actions,
            Action(
                path=path,
                kind=KIND_DIRECTORY,
                category=category,
                reason="install manifest directory",
                sources=[source],
                recursive=True,
                owned_paths=owned,
                details={"dedicated": owned is None},
            ),
        )

    # --- known install artifacts --------------------------------------
    def add_known_file(path: str, category: str, reason: str, source: str = "known") -> None:
        p = norm(path)
        if not os.path.lexists(p):
            return
        if is_protected_artifact(p):
            add_preserved(p, category, "protected user/model artifact (never deleted)", source)
            warnings.append(f"protected artifact at known location was preserved: {p}")
            return
        kind = KIND_SYMLINK if os.path.islink(p) else KIND_FILE
        _merge_action(
            actions,
            Action(
                path=p,
                kind=kind,
                category=category,
                reason=reason,
                sources=[source],
                recursive=False,
                owned_paths=None,
            ),
        )

    def add_known_dir(path: str, category: str, reason: str, source: str = "known") -> None:
        p = norm(path)
        if not os.path.isdir(p) or os.path.islink(p):
            return
        if not is_safe_dedicated_dir(p, env_obj.home, env_obj.cwd, env_obj.repo_root):
            warnings.append(f"refusing unsafe known directory: {p}")
            return
        _merge_action(
            actions,
            Action(
                path=p,
                kind=KIND_DIRECTORY,
                category=category,
                reason=reason,
                sources=[source],
                recursive=True,
                owned_paths=None,
                details={"dedicated": True},
            ),
        )

    for prefix in env_obj.prefixes:
        base = norm(prefix)
        for rel, category in KNOWN_PREFIX_FILES:
            add_known_file(os.path.join(base, rel), category, "known install location")
        for rel, category in KNOWN_PREFIX_DIRS:
            add_known_dir(os.path.join(base, rel), category, "known install directory")
        for pattern in (
            os.path.join(base, "lib", "python*", "site-packages", "qwan_cli"),
            os.path.join(base, "lib", "python*", "site-packages", "qwan_cli-*.dist-info"),
            os.path.join(base, "lib", "python*", "site-packages", "qwan_cli-*.egg-info"),
        ):
            for match in sorted(glob.glob(pattern)):
                add_known_dir(match, "package", "known Python package location")
        for match in sorted(glob.glob(os.path.join(base, "share", "man", "man1", "qwan*.1"))):
            add_known_file(match, "share", "known man page")

    for directory in env_obj.state_dirs:
        add_known_dir(directory, "state", "QWAN state directory")
    for directory in env_obj.cache_dirs:
        add_known_dir(directory, "cache", "QWAN cache directory")
    for directory in env_obj.data_dirs:
        add_known_dir(directory, "data", "QWAN data directory")

    if not keep_config:
        add_known_dir(env_obj.config_dir, "config", "QWAN config directory (--purge-config)")
    elif os.path.lexists(env_obj.config_dir):
        add_preserved(env_obj.config_dir, "config", "kept by default (--keep-config)", "known")

    for path in env_obj.completion_files:
        add_known_file(path, "completion", "known shell completion file")

    # Drop-in snippet files installed outside the rc marker convention.
    for path in fish_dropin_candidates(env_obj.home, env_obj.config_home):
        if os.path.isfile(path):
            add_known_file(path, "shell", "fish shell drop-in snippet")
    for path, source in shell_dropins:
        if os.path.isfile(path):
            add_known_file(path, "shell", "manifest fish drop-in snippet", source)

    # --- shell rc marker blocks ---------------------------------------
    rc_to_scan = list(env_obj.rc_files)
    for path in extra_rc_files:
        p = norm(path)
        if p not in rc_to_scan:
            rc_to_scan.append(p)
    for path in shell_custom_pairs:
        if path not in rc_to_scan:
            rc_to_scan.append(path)

    for rc_path in rc_to_scan:
        if not os.path.isfile(rc_path):
            if rc_path in extra_rc_files:
                warnings.append(f"shell rc file not found: {rc_path}")
            continue
        # Never operate on arbitrary non-rc paths unless explicitly supplied or
        # matching a known QWAN shell filename.
        if not (
            is_shell_rc_path(rc_path)
            or rc_path in extra_rc_files
            or os.path.basename(rc_path) in SHELL_RC_BASENAMES
            or _is_system_custom_allowed(rc_path)
        ):
            warnings.append(f"shell rc path refused by safety policy: {rc_path}")
            continue
        try:
            text = shell_snippets.read_text_for_edit(rc_path)
        except OSError as exc:
            warnings.append(f"cannot read shell rc {rc_path}: {exc}")
            continue
        custom_pairs = shell_custom_pairs.get(rc_path, ())
        blocks, unbalanced = shell_snippets.find_qwan_blocks(text, custom_pairs)
        for item in unbalanced:
            warnings.append(
                f"unbalanced QWAN marker at {rc_path}:{item['line']} left untouched"
            )
        if unbalanced:
            add_preserved(
                rc_path,
                "shell",
                f"unbalanced QWAN shell marker left untouched ({len(unbalanced)} line(s))",
                "known",
            )
        if blocks:
            _merge_action(
                actions,
                Action(
                    path=norm(rc_path),
                    kind=KIND_SHELL_RC,
                    category="shell",
                    reason="remove QWAN PATH/snippet marker block",
                    sources=["known"],
                    recursive=False,
                    owned_paths=None,
                    details={
                        "custom_markers": [list(pair) for pair in custom_pairs],
                        "blocks": blocks,
                        "block_count": len(blocks),
                    },
                ),
            )

    # --- prune redundant actions --------------------------------------
    directory_actions = [
        action
        for action in actions.values()
        if action.kind == KIND_DIRECTORY and action.recursive
    ]
    to_remove: list[str] = []
    for path, action in actions.items():
        if action.kind == KIND_DIRECTORY:
            continue
        for directory in directory_actions:
            if directory.path == path:
                continue
            if is_strictly_within(path, directory.path):
                covered = directory.owned_paths is None or path in directory.owned_paths
                if covered:
                    to_remove.append(path)
                    break
    for path in to_remove:
        actions.pop(path, None)

    # If a manifest directory ended up with an empty owned set, removal would
    # not touch anything; fall back to a dedicated directory only when it is a
    # known product location, otherwise keep it as an owned tree.
    for action in actions.values():
        if action.kind == KIND_DIRECTORY and action.owned_paths is not None:
            action.owned_paths.add(action.path)

    # --- sizes, protected artifacts, warnings -------------------------
    final_actions: list[Action] = []
    for action in actions.values():
        if action.kind == KIND_SHELL_RC:
            action.size_bytes = 0
            action.owned_paths = None
            final_actions.append(action)
            continue
        if action.kind == KIND_DIRECTORY:
            is_dir = os.path.isdir(action.path) and not os.path.islink(action.path)
            size, protected = _compute_removable_bytes(
                action.path,
                owned_paths=action.owned_paths,
                is_dir=is_dir,
            )
            action.size_bytes = size
            if protected:
                limited = protected[:200]
                action.details["protected_paths"] = limited
                if len(protected) > len(limited):
                    action.details["protected_truncated"] = len(protected) - len(limited)
                for protected_path in limited:
                    add_preserved_for_dir = PreservedItem(
                        path=protected_path,
                        category="protected",
                        reason="protected user/model artifact or unlisted file (will be preserved)",
                        size_bytes=path_size(protected_path),
                        source="safety",
                    )
                    preserved.append(add_preserved_for_dir)
                warnings.append(
                    f"{action.path}: preserving {len(protected)} protected/unowned item(s)"
                )
        else:
            if action.kind == KIND_SYMLINK or os.path.islink(action.path):
                action.kind = KIND_SYMLINK
            action.size_bytes = lstat_size(action.path) if os.path.lexists(action.path) else 0
            action.owned_paths = None
        final_actions.append(action)

    # Resolve preserved sizes and dedupe.
    dedup_preserved: dict[tuple[str, str], PreservedItem] = {}
    for item in preserved:
        if item.size_bytes == 0 and os.path.lexists(item.path):
            item.size_bytes = path_size(item.path)
        dedup_preserved[(item.path, item.reason)] = item

    final_actions.sort(key=_sort_action_key)

    if not valid_manifests:
        warnings.append(
            "no QWAN install manifest found; using known install locations only"
        )

    scan_targets: list[dict[str, str]] = []
    seen_scan: set[tuple[str, str]] = set()

    def add_scan_target(path: str, kind: str, category: str) -> None:
        p = norm(path)
        key = (p, kind)
        if not p or key in seen_scan:
            return
        seen_scan.add(key)
        scan_targets.append({"path": p, "kind": kind, "category": category})

    for prefix in env_obj.prefixes:
        base = norm(prefix)
        for rel, category in KNOWN_PREFIX_FILES:
            add_scan_target(os.path.join(base, rel), "file", category)
        for rel, category in KNOWN_PREFIX_DIRS:
            add_scan_target(os.path.join(base, rel), "directory", category)
        for pattern in (
            os.path.join(base, "lib", "python*", "site-packages", "qwan_cli"),
            os.path.join(base, "lib", "python*", "site-packages", "qwan_cli-*.dist-info"),
            os.path.join(base, "lib", "python*", "site-packages", "qwan_cli-*.egg-info"),
            os.path.join(base, "share", "man", "man1", "qwan*.1"),
        ):
            for match in sorted(glob.glob(pattern)):
                add_scan_target(
                    match,
                    "directory" if os.path.isdir(match) else "file",
                    "package" if "site-packages" in match else "share",
                )
    for directory in env_obj.state_dirs:
        add_scan_target(directory, "directory", "state")
    for directory in env_obj.cache_dirs:
        add_scan_target(directory, "directory", "cache")
    for directory in env_obj.data_dirs:
        add_scan_target(directory, "directory", "data")
    add_scan_target(env_obj.config_dir, "directory", "config")
    for path in env_obj.completion_files:
        add_scan_target(path, "file", "completion")
    for path in env_obj.rc_files:
        add_scan_target(path, "shell_rc", "shell")
    for path in fish_dropin_candidates(env_obj.home, env_obj.config_home):
        add_scan_target(path, "file", "shell")
    for path, _source in shell_dropins:
        add_scan_target(path, "file", "shell")
    for parsed in manifests:
        add_scan_target(parsed.info.path, "manifest", "manifest")
    for entry in manifest_file_entries:
        add_scan_target(entry.path, "file", entry.category or "other")

    plan = UninstallPlan(
        home=env_obj.home,
        repo_root=env_obj.repo_root,
        cwd=env_obj.cwd,
        prefixes=list(env_obj.prefixes),
        config_dir=env_obj.config_dir,
        state_dirs=list(env_obj.state_dirs),
        cache_dirs=list(env_obj.cache_dirs),
        data_dirs=list(env_obj.data_dirs),
        manifest_sources=[parsed.info for parsed in manifests],
        manifests_found=bool(valid_manifests),
        actions=final_actions,
        preserved=list(dedup_preserved.values()),
        warnings=dedupe_messages(warnings),
        notes=[
            f"config directory: {env_obj.config_dir} "
            + ("(kept; use --purge-config to remove)" if keep_config else "(will be purged)"),
            "model/user artifacts (*.qbin, *.qstate.weights, models/, datasets/, workspace/, ...) are never deleted",
        ],
        scan_targets=scan_targets,
        keep_config=keep_config,
        force=force,
    )
    return plan, dedupe_messages(errors)


def dedupe_messages(messages: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for message in messages:
        if not message:
            continue
        if message not in seen:
            seen.add(message)
            result.append(message)
    return result
