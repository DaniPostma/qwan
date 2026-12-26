"""Safety predicates and path helpers for the QWAN uninstaller.

The uninstaller is intentionally conservative: it only removes files that are
inside a recognised QWAN product location (or an explicitly supplied prefix /
manifest location), and it refuses to touch user model, dataset, project, or
workspace artifacts even when a manifest lists them.
"""

from __future__ import annotations

import os
import stat
from typing import Iterable, Iterator

try:  # POSIX is the supported platform; keep import safe on other systems.
    import pwd
except ImportError:  # pragma: no cover - non-POSIX
    pwd = None  # type: ignore[assignment]

PROTECTED_DIR_NAMES = frozenset(
    {
        ".git",
        "models",
        "dataset",
        "datasets",
        "projects",
        "workspace",
        "drafts",
        "checkpoints",
        "user_data",
    }
)

PROTECTED_SUFFIXES = (
    ".qbin",
    ".qbin.part",
    ".qstate",
    ".qstate.weights",
    ".qms",
    ".gguf",
    ".safetensors",
    ".pt",
    ".pth",
    ".onnx",
    ".ckpt",
    ".weights",
)

# Shell rc basenames that must never be wholesale deleted; only managed marker
# blocks inside them may be removed.
SHELL_RC_BASENAMES = frozenset(
    {
        ".bashrc",
        ".bash_profile",
        ".bash_login",
        ".bash_aliases",
        ".profile",
        ".zshrc",
        ".zprofile",
        ".zshenv",
        "config.fish",
    }
)


def norm(path: str) -> str:
    """Absolute, lexically normalised path without a trailing slash."""

    if not path:
        return path
    expanded = os.path.expanduser(os.path.expandvars(path))
    return os.path.normpath(os.path.abspath(expanded))


def real(path: str) -> str:
    """Resolve symlinks in *path* when possible, otherwise normalise it."""

    try:
        return os.path.realpath(path)
    except OSError:
        return norm(path)


def is_within(child: str, root: str) -> bool:
    """True when *child* is *root* or lives underneath it (symlink-aware)."""

    child_n = norm(child)
    root_n = norm(root)
    if child_n == root_n:
        return True
    return child_n.startswith(root_n.rstrip(os.sep) + os.sep)


def is_strictly_within(child: str, root: str) -> bool:
    return norm(child) != norm(root) and is_within(child, root)


def is_protected_dir_name(name: str) -> bool:
    return name in PROTECTED_DIR_NAMES


def is_protected_file(path: str) -> bool:
    name = os.path.basename(path)
    lower = name.lower()
    # qbin artifacts may be named ``model.qbin`` or ``model.qbin.tmp``.
    if ".qbin" in lower:
        return True
    if lower.endswith(PROTECTED_SUFFIXES):
        return True
    if lower == "chat history" or lower == "the-vault.md":
        return True
    return False


def is_protected_artifact(path: str) -> bool:
    """Return True for user model/dataset/project artifacts at *path*."""

    if is_protected_file(path):
        return True
    parts = norm(path).split(os.sep)
    return any(part in PROTECTED_DIR_NAMES for part in parts if part)


def is_shell_rc_path(path: str) -> bool:
    return os.path.basename(path) in SHELL_RC_BASENAMES


def is_safe_dedicated_dir(path: str, home: str, cwd: str, repo_root: str | None) -> bool:
    """Reject directories that are clearly too broad to recursively remove."""

    p = norm(path)
    if not p or p == os.sep:
        return False
    if p == norm(home) or p == norm(cwd):
        return False
    if repo_root and (p == norm(repo_root) or is_within(repo_root, p)):
        return False
    return True


def is_safe_prefix(prefix: str, home: str, cwd: str, repo_root: str | None) -> bool:
    """Validate an install prefix before trusting manifest paths under it."""

    p = norm(prefix)
    if not p or p == os.sep:
        return False
    if p == norm(home) or p == norm(cwd):
        return False
    # Never allow a prefix that contains the home directory or the repo/cwd.
    if is_within(home, p) or is_within(cwd, p):
        return False
    if repo_root and is_within(repo_root, p):
        return False
    # A prefix should not be a protected user directory.
    parts = p.split(os.sep)
    if any(part in PROTECTED_DIR_NAMES for part in parts if part):
        return False
    # Inside the user's home, only accept conventional QWAN install prefixes
    # (``~/.local`` and below, or a directory whose name identifies QWAN) so a
    # manifest cannot turn an arbitrary project directory into an install root.
    home_n = norm(home)
    local_prefix = norm(os.path.join(home_n, ".local"))
    if is_within(p, home_n):
        if p == local_prefix or is_within(p, local_prefix):
            return True
        leaf = os.path.basename(p).lower()
        if "qwan" in leaf:
            return True
        return False
    return True


def lstat_size(path: str) -> int:
    try:
        st = os.lstat(path)
    except OSError:
        return 0
    if stat.S_ISDIR(st.st_mode):
        return 0
    return int(st.st_size)


def path_size(path: str) -> int:
    """Recursive size in bytes without following symlinks."""

    try:
        st = os.lstat(path)
    except OSError:
        return 0
    if stat.S_ISLNK(st.st_mode):
        return int(st.st_size)
    if not stat.S_ISDIR(st.st_mode):
        return int(st.st_size)
    total = 0
    for root, dirs, files in os.walk(path, followlinks=False):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                continue
        for name in dirs:
            child = os.path.join(root, name)
            try:
                child_st = os.lstat(child)
            except OSError:
                continue
            if stat.S_ISLNK(child_st.st_mode):
                total += int(child_st.st_size)
    return total


def iter_tree(path: str) -> Iterator[str]:
    """Yield paths under *path* (inclusive) without following symlinks."""

    try:
        st = os.lstat(path)
    except OSError:
        return
    yield path
    if not stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode):
        return
    for root, dirs, files in os.walk(path, followlinks=False):
        # os.walk puts symlinked directories in `dirs`; report them as entries
        # and do not descend into them.
        real_dirs: list[str] = []
        for name in dirs:
            child = os.path.join(root, name)
            try:
                child_st = os.lstat(child)
            except OSError:
                continue
            yield child
            if not stat.S_ISLNK(child_st.st_mode):
                real_dirs.append(name)
        dirs[:] = real_dirs
        for name in files:
            yield os.path.join(root, name)


def find_protected_in_tree(path: str, limit: int = 50000) -> list[str]:
    """List protected artifacts inside *path* for warnings/leftover reporting."""

    found: list[str] = []
    count = 0
    try:
        st = os.lstat(path)
    except OSError:
        return found
    if not stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode):
        return [path] if is_protected_artifact(path) else []
    if is_protected_dir_name(os.path.basename(norm(path))):
        return [path]
    for root, dirs, files in os.walk(path, followlinks=False):
        # Prune protected directories and record them as a single item.
        kept_dirs: list[str] = []
        for name in dirs:
            count += 1
            child = os.path.join(root, name)
            if is_protected_dir_name(name):
                found.append(child)
                continue
            kept_dirs.append(name)
        dirs[:] = kept_dirs
        for name in files:
            count += 1
            child = os.path.join(root, name)
            if is_protected_file(child):
                found.append(child)
        if count >= limit:
            break
    return found


def human_size(num_bytes: int) -> str:
    """Format a byte count using binary units, e.g. ``12.3 KiB``."""

    value = float(max(0, int(num_bytes)))
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    for unit in units:
        if value < 1024.0 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{int(num_bytes)} B"


def uid_home_from_passwd() -> str | None:
    if pwd is None:
        return None
    try:
        return pwd.getpwuid(os.getuid()).pw_dir
    except (KeyError, OSError):
        return None


def dedupe_paths(paths: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for raw in paths:
        p = norm(raw)
        if p and p not in seen:
            seen.add(p)
            result.append(p)
    return result
