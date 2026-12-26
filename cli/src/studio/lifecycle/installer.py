"""A03 installer integration helpers for lifecycle-aware installs.

These helpers mirror the tab-separated manifest written by
``scripts/install/install.sh`` so the Python lifecycle commands and the shell
installer agree on layout, marker blocks, and installed-file records.  They
only format/read/write manifest data; they never execute the installer or
modify project files.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Sequence

from .manifest import parse_manifest_file
from .models import InstallManifest, ManifestFile
from .paths import (
    bin_dir,
    cache_dir,
    config_dir,
    data_dir,
    home_dir,
    logs_dir,
    norm,
    qwan_home,
    state_dir,
    toolchain_root,
)
from .report import atomic_write_text


MANIFEST_HEADER = "# qwan-install-manifest v2"
MANIFEST_VERSION = "2"
PATH_BLOCK_START = "# >>> qwan initialize >>>"
PATH_BLOCK_END = "# <<< qwan initialize <<<"
SUPPORTED_COMPONENTS = ("all", "compiler", "runtime", "studio", "library")
LIFECYCLE_ROUTE_FLAGS = {
    "doctor": "--doctor",
    "update": "--update",
    "uninstall": "--uninstall",
}


@dataclass
class InstallerLayout:
    """Resolved layout record matching the installer's emitted manifest."""

    os_name: str = ""
    arch: str = ""
    prefix: str = ""
    bin_dir: str = ""
    data_dir: str = ""
    libexec_dir: str = ""
    config_dir: str = ""
    state_dir: str = ""
    cache_dir: str = ""
    logs_dir: str = ""
    qwan_home: str = ""
    toolchain_root: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "os": self.os_name,
            "arch": self.arch,
            "prefix": self.prefix,
            "bin_dir": self.bin_dir,
            "data_dir": self.data_dir,
            "libexec_dir": self.libexec_dir,
            "config_dir": self.config_dir,
            "state_dir": self.state_dir,
            "cache_dir": self.cache_dir,
            "logs_dir": self.logs_dir,
            "qwan_home": self.qwan_home,
            "toolchain_root": self.toolchain_root,
        }


def resolve_installer_layout(
    env: Optional[Mapping[str, str]] = None,
    *,
    os_name: Optional[str] = None,
    arch: Optional[str] = None,
) -> InstallerLayout:
    """Compute installer-compatible paths from the environment."""

    from .version import detect_platform

    source = os.environ if env is None else env
    detected_os, detected_arch = detect_platform()
    ddata = data_dir(source)
    prefix_raw = str(source.get("QWAN_PREFIX", "") or "").strip()
    prefix = norm(prefix_raw) if prefix_raw else norm(ddata.parent)
    return InstallerLayout(
        os_name=os_name or str(source.get("QWAN_OS") or detected_os),
        arch=arch or str(source.get("QWAN_ARCH") or detected_arch),
        prefix=prefix,
        bin_dir=norm(bin_dir(source)),
        data_dir=norm(ddata),
        libexec_dir=norm(ddata / "libexec"),
        config_dir=norm(config_dir(source)),
        state_dir=norm(state_dir(source)),
        cache_dir=norm(cache_dir(source)),
        logs_dir=norm(logs_dir(source)),
        qwan_home=norm(qwan_home(source)),
        toolchain_root=norm(toolchain_root(source)),
    )


def _tab_safe(value: Any) -> str:
    return str(value).replace("\t", " ").replace("\r", "").replace("\n", " ")


def format_tab_manifest(
    manifest: InstallManifest,
    *,
    layout: Optional[InstallerLayout] = None,
) -> str:
    """Format an :class:`InstallManifest` in the shell installer's v2 format."""

    info = layout
    lines = [
        MANIFEST_HEADER,
        f"manifest_version\t{MANIFEST_VERSION}",
        f"installer_version\t{_tab_safe(manifest.installer_version)}",
        f"version\t{_tab_safe(manifest.version)}",
        f"os\t{_tab_safe(manifest.os_name or (info.os_name if info else ''))}",
    ]
    if info is not None:
        lines.append(f"arch\t{_tab_safe(manifest.arch or info.arch)}")
        if info.prefix:
            lines.append(f"prefix\t{_tab_safe(info.prefix)}")
        if info.libexec_dir:
            lines.append(f"libexec_dir\t{_tab_safe(info.libexec_dir)}")
    elif manifest.arch:
        lines.append(f"arch\t{_tab_safe(manifest.arch)}")
    lines.append(f"bin_dir\t{_tab_safe(manifest.bin_dir)}")
    lines.append(f"data_dir\t{_tab_safe(manifest.data_dir)}")
    lines.append(f"config_dir\t{_tab_safe(manifest.config_dir)}")
    if manifest.state_dir:
        lines.append(f"state_dir\t{_tab_safe(manifest.state_dir)}")
    if manifest.cache_dir:
        lines.append(f"cache_dir\t{_tab_safe(manifest.cache_dir)}")
    lines.append(f"created_config_dir\t{'1' if manifest.created_config_dir else '0'}")
    for item in manifest.files:
        key = "tree" if item.kind in {"tree", "dir", "directory"} else "file"
        lines.append(f"{key}\t{_tab_safe(norm(item.path))}")
    for tree in manifest.trees:
        lines.append(f"tree\t{_tab_safe(norm(tree))}")
    for rc in manifest.rc_files:
        lines.append(f"rc\t{_tab_safe(norm(rc))}")
    for rc in manifest.rc_created:
        lines.append(f"rc_created\t{_tab_safe(norm(rc))}")
    for config_file in manifest.config_files:
        lines.append(f"config_file\t{_tab_safe(norm(config_file))}")
    for data_entry in manifest.data_dirs:
        lines.append(f"data_dir_entry\t{_tab_safe(norm(data_entry))}")
    for block in manifest.shell_blocks:
        path = block.get("path")
        if path:
            lines.append(f"rc\t{_tab_safe(norm(path))}")
    return "\n".join(lines) + "\n"


def write_install_manifest(
    path: str | os.PathLike[str],
    manifest: InstallManifest,
    *,
    layout: Optional[InstallerLayout] = None,
) -> Path:
    """Atomically write a v2 tab manifest understood by the installer."""

    text = format_tab_manifest(manifest, layout=layout)
    return atomic_write_text(Path(path).expanduser(), text)


def manifest_from_installed_files(
    *,
    bin_dir_value: str,
    data_dir_value: str,
    config_dir_value: str,
    files: Sequence[str | os.PathLike[str]] = (),
    trees: Sequence[str | os.PathLike[str]] = (),
    rc_files: Sequence[str | os.PathLike[str]] = (),
    config_files: Sequence[str | os.PathLike[str]] = (),
    version: str = "",
    installer_version: str = "",
    created_config_dir: bool = False,
    layout: Optional[InstallerLayout] = None,
) -> InstallManifest:
    """Build a manifest record from installer completion hooks."""

    manifest = InstallManifest(
        path="",
        format="tab",
        version=str(version),
        installer_version=str(installer_version),
        os_name=layout.os_name if layout else "",
        arch=layout.arch if layout else "",
        bin_dir=norm(bin_dir_value),
        data_dir=norm(data_dir_value),
        config_dir=norm(config_dir_value),
        created_config_dir=bool(created_config_dir),
        state_dir=layout.state_dir if layout else "",
        cache_dir=layout.cache_dir if layout else "",
    )
    for raw in files:
        target = norm(raw)
        base = os.path.basename(target)
        if target.startswith(manifest.bin_dir + os.sep) or target == manifest.bin_dir:
            category = "bin"
        elif "complet" in target.lower():
            category = "completion"
        elif "studio" in target.lower() or target.startswith(manifest.data_dir + os.sep + "share"):
            category = "studio"
        elif target.startswith(manifest.config_dir + os.sep) or target == manifest.config_dir:
            category = "config"
        else:
            category = "other"
        kind = "symlink" if os.path.islink(target) else "file"
        manifest.files.append(ManifestFile(target, kind, category))
    for raw in trees:
        manifest.trees.append(norm(raw))
    for raw in rc_files:
        manifest.rc_files.append(norm(raw))
    for raw in config_files:
        manifest.config_files.append(norm(raw))
    return manifest


def manifest_for_env(
    env: Optional[Mapping[str, str]],
    *,
    version: str = "",
    installer_version: str = "",
) -> InstallManifest:
    """Return an empty manifest populated with the current layout record."""

    source = os.environ if env is None else env
    layout = resolve_installer_layout(source)
    return InstallManifest(
        path="",
        format="tab",
        version=str(version),
        installer_version=str(installer_version),
        os_name=layout.os_name,
        arch=layout.arch,
        bin_dir=layout.bin_dir,
        data_dir=layout.data_dir,
        config_dir=layout.config_dir,
        state_dir=layout.state_dir,
        cache_dir=layout.cache_dir,
    )


def verify_manifest_files(
    manifest: InstallManifest,
    *,
    limit: int = 5000,
) -> dict[str, Any]:
    """Report missing manifest-listed files without modifying anything."""

    missing: list[str] = []
    present: list[str] = []
    checked = 0
    for item in manifest.files[:limit]:
        checked += 1
        if os.path.lexists(item.path):
            present.append(item.path)
        else:
            missing.append(item.path)
    return {
        "path": manifest.path,
        "checked": checked,
        "present": present,
        "missing": missing,
        "ok": not missing,
    }


@dataclass
class InstallerHookContract:
    """Machine-readable description of the A03 entry/installer contract."""

    route_flags: dict[str, str] = field(default_factory=lambda: dict(LIFECYCLE_ROUTE_FLAGS))
    path_block_start: str = PATH_BLOCK_START
    path_block_end: str = PATH_BLOCK_END
    manifest_header: str = MANIFEST_HEADER
    manifest_version: str = MANIFEST_VERSION
    components: tuple[str, ...] = SUPPORTED_COMPONENTS
    entry_actions: tuple[str, ...] = ("doctor", "update", "uninstall", "version", "rollback")

    def to_dict(self) -> dict[str, Any]:
        return {
            "route_flags": dict(self.route_flags),
            "path_block_start": self.path_block_start,
            "path_block_end": self.path_block_end,
            "manifest_header": self.manifest_header,
            "manifest_version": self.manifest_version,
            "components": list(self.components),
            "entry_actions": list(self.entry_actions),
        }


def entry_installer_contract() -> InstallerHookContract:
    return InstallerHookContract()


def load_installed_manifest(
    env: Optional[Mapping[str, str]] = None,
    *,
    extra: Sequence[str | os.PathLike[str]] = (),
) -> Optional[InstallManifest]:
    """Return the first parseable installed manifest, or ``None``."""

    from .manifest import discover_manifests

    manifests, _warnings = discover_manifests(env, extra=extra)
    return manifests[0] if manifests else None


def shell_rc_marker_block(
    *,
    bin_dir_value: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    shell: str = "posix",
) -> str:
    """Format the POSIX/fish PATH block used by the installer."""

    bdir = norm(bin_dir_value or bin_dir(env))
    if shell.lower() == "fish":
        body = f"fish_add_path {bdir}"
    elif shell.lower() == "powershell":
        body = f"$env:PATH = \"{bdir}\" + [IO.Path]::PathSeparator + $env:PATH"
    else:
        body = f"export PATH=\"{bdir}:$PATH\""
    return f"{PATH_BLOCK_START}\n{body}\n{PATH_BLOCK_END}\n"


__all__ = [
    "InstallManifest",
    "InstallerHookContract",
    "InstallerLayout",
    "LIFECYCLE_ROUTE_FLAGS",
    "MANIFEST_HEADER",
    "MANIFEST_VERSION",
    "PATH_BLOCK_END",
    "PATH_BLOCK_START",
    "SUPPORTED_COMPONENTS",
    "entry_installer_contract",
    "format_tab_manifest",
    "load_installed_manifest",
    "manifest_for_env",
    "manifest_from_installed_files",
    "parse_manifest_file",
    "resolve_installer_layout",
    "shell_rc_marker_block",
    "verify_manifest_files",
    "write_install_manifest",
]
