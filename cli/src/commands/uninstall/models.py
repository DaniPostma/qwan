"""Data models shared by the QWAN uninstaller.

The uninstaller is deliberately plain-standard-library Python so that it works
before, during, and after a QWAN installation (including when the Rich/Textual
CLI dependencies are no longer importable).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


# Action kinds
KIND_FILE = "file"
KIND_SYMLINK = "symlink"
KIND_DIRECTORY = "directory"
KIND_SHELL_RC = "shell_rc"


@dataclass
class Action:
    """A single planned removal or shell-profile edit."""

    path: str
    kind: str
    category: str
    reason: str
    sources: list[str] = field(default_factory=list)
    size_bytes: int = 0
    recursive: bool = False
    # ``None`` means "everything not protected is owned" (dedicated product
    # directories). A set restricts removal to those exact paths unless
    # ``force`` is set.
    owned_paths: set[str] | None = None
    status: str = "planned"
    error: str | None = None
    bytes_freed: int = 0
    details: dict[str, Any] = field(default_factory=dict)
    preserved: list[dict[str, Any]] = field(default_factory=list)
    removed_entries: int = 0

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "path": self.path,
            "kind": self.kind,
            "category": self.category,
            "reason": self.reason,
            "sources": list(self.sources),
            "planned_size_bytes": self.size_bytes,
            "bytes_freed": self.bytes_freed,
            "recursive": self.recursive,
            "status": self.status,
            "removed_entries": self.removed_entries,
        }
        if self.error:
            data["error"] = self.error
        if self.details:
            data["details"] = self.details
        if self.preserved:
            data["preserved"] = list(self.preserved)
        return data


@dataclass
class PreservedItem:
    """Something QWAN recognised but deliberately did not schedule for removal."""

    path: str
    category: str
    reason: str
    size_bytes: int = 0
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "category": self.category,
            "reason": self.reason,
            "size_bytes": self.size_bytes,
            "source": self.source,
        }


@dataclass
class Leftover:
    """A QWAN-related path remaining after the uninstall pass."""

    path: str
    kind: str
    category: str
    size_bytes: int
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "kind": self.kind,
            "category": self.category,
            "size_bytes": self.size_bytes,
            "reason": self.reason,
        }


@dataclass
class ManifestInfo:
    path: str
    prefix: str
    version: str = ""
    installed_at: str = ""
    schema: str = ""
    product: str = ""
    raw_keys: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "prefix": self.prefix,
            "version": self.version,
            "installed_at": self.installed_at,
            "schema": self.schema,
            "product": self.product,
            "warnings": list(self.warnings),
        }


@dataclass
class UninstallPlan:
    home: str
    repo_root: str | None
    cwd: str
    prefixes: list[str]
    config_dir: str
    state_dirs: list[str]
    cache_dirs: list[str]
    data_dirs: list[str]
    manifest_sources: list[ManifestInfo] = field(default_factory=list)
    manifests_found: bool = False
    actions: list[Action] = field(default_factory=list)
    preserved: list[PreservedItem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # Known product locations and shell profiles to re-check for leftovers.
    scan_targets: list[dict[str, str]] = field(default_factory=list)
    keep_config: bool = True
    force: bool = False

    @property
    def planned_bytes(self) -> int:
        return sum(a.size_bytes for a in self.actions)

    def action_for(self, path: str, kind: str | None = None) -> Action | None:
        for action in self.actions:
            if action.path == path and (kind is None or action.kind == kind):
                return action
        return None
