"""Offline manifest and artifact cache for the updater."""

from __future__ import annotations

import hashlib
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

from .errors import FeedUnavailableError, ManifestError
from .models import Asset, UpdateManifest
from .semver import normalize_channel
from .util import (
    atomic_write_bytes,
    atomic_write_json,
    read_json,
    safe_filename,
    utc_now,
)

DEFAULT_MANIFEST_TTL = 6 * 60 * 60  # 6 hours
STALE_GRACE = 30 * 24 * 60 * 60  # stale cached manifests remain usable for 30 days


def default_cache_dir() -> Path:
    env = os.environ.get("QWAN_CACHE_DIR", "").strip()
    if env:
        return Path(env).expanduser() / "update"
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".cache"
    return base / "qwan" / "update"


@dataclass
class CachedManifest:
    manifest: UpdateManifest
    fetched_at: str
    age_seconds: float
    stale: bool
    raw: bytes


class UpdateCache:
    """Content-addressed artifact cache plus per-channel manifest cache."""

    def __init__(self, root: "str | Path | None" = None) -> None:
        self.root = Path(root).expanduser() if root else default_cache_dir()
        self.manifests_dir = self.root / "manifests"
        self.artifacts_dir = self.root / "artifacts"
        self.tmp_dir = self.root / "tmp"

    def ensure(self) -> None:
        for directory in (self.root, self.manifests_dir, self.artifacts_dir, self.tmp_dir):
            directory.mkdir(parents=True, exist_ok=True)

    # -- manifests ---------------------------------------------------------

    def _manifest_paths(self, channel: str) -> Tuple[Path, Path]:
        safe_channel = safe_filename(channel, fallback="stable")
        return (
            self.manifests_dir / f"{safe_channel}.json",
            self.manifests_dir / f"{safe_channel}.meta.json",
        )

    def put_manifest(
        self, channel: str, data: bytes, *, source: str = "", fetched_at: str = ""
    ) -> None:
        channel = normalize_channel(channel)
        self.ensure()
        data_path, meta_path = self._manifest_paths(channel)
        atomic_write_bytes(data_path, data)
        atomic_write_json(
            meta_path,
            {
                "schema": 1,
                "channel": channel,
                "source": source,
                "fetched_at": fetched_at or utc_now(),
                "fetched_unix": time.time(),
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            },
        )

    def read_manifest(
        self,
        channel: str,
        *,
        ttl_seconds: float = DEFAULT_MANIFEST_TTL,
        allow_stale: bool = True,
    ) -> Optional[CachedManifest]:
        from .manifest import parse_manifest

        channel = normalize_channel(channel)
        data_path, meta_path = self._manifest_paths(channel)
        if not data_path.is_file():
            return None
        try:
            raw = data_path.read_bytes()
            meta = read_json(meta_path) if meta_path.is_file() else {}
        except (OSError, ValueError):
            return None
        fetched_at = str(meta.get("fetched_at") or utc_now())
        fetched_unix = meta.get("fetched_unix")
        if isinstance(fetched_unix, (int, float)):
            age = max(0.0, time.time() - float(fetched_unix))
        elif fetched_at:
            age = 0.0  # unknown age; treat as fresh unless explicitly stale
        else:
            age = float("inf")
        stale = age > ttl_seconds
        if stale and not allow_stale:
            return None
        if stale and age > STALE_GRACE:
            return None
        try:
            manifest = parse_manifest(raw, source=f"cache:{channel}")
        except ManifestError:
            return None
        return CachedManifest(
            manifest=manifest,
            fetched_at=fetched_at,
            age_seconds=age,
            stale=stale,
            raw=raw,
        )

    def manifest_source(self, channel: str) -> str:
        meta_path = self._manifest_paths(channel)[1]
        try:
            meta = read_json(meta_path)
            return str(meta.get("source") or "")
        except (OSError, ValueError):
            return ""

    def clear_manifests(self) -> None:
        for path in self.manifests_dir.glob("*"):
            try:
                path.unlink()
            except OSError:
                pass

    # -- artifacts ---------------------------------------------------------

    def artifact_key(self, asset: Asset) -> str:
        if asset.sha256:
            return f"sha256-{asset.sha256.lower()}"
        if asset.sha512:
            return f"sha512-{asset.sha512.lower()}"
        seed = f"{asset.name}|{asset.url}".encode("utf-8")
        return "unverified-" + hashlib.sha256(seed).hexdigest()[:24]

    def artifact_path(self, asset: Asset) -> Path:
        return self.artifacts_dir / self.artifact_key(asset) / safe_filename(asset.name)

    def has_artifact(self, asset: Asset) -> bool:
        path = self.artifact_path(asset)
        if not path.is_file():
            return False
        if asset.size is not None and path.stat().st_size != asset.size:
            return False
        return True

    def lookup_artifact(self, asset: Asset) -> Optional[Path]:
        if self.has_artifact(asset):
            return self.artifact_path(asset)
        return None

    def temp_path(self, prefix: str = "download") -> Path:
        self.ensure()
        token = hashlib.sha256(
            f"{os.getpid()}-{time.time_ns()}-{prefix}".encode("utf-8")
        ).hexdigest()[:12]
        return self.tmp_dir / f"{safe_filename(prefix)}-{token}.part"

    def cleanup_temp(self, path: Path) -> None:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass

    def clear_artifacts(self) -> None:
        import shutil

        if self.artifacts_dir.is_dir():
            for child in self.artifacts_dir.iterdir():
                try:
                    if child.is_dir():
                        shutil.rmtree(child)
                    else:
                        child.unlink()
                except OSError:
                    pass

    def stats(self) -> dict:
        manifests = list(self.manifests_dir.glob("*.json")) if self.manifests_dir.is_dir() else []
        artifacts = (
            [p for p in self.artifacts_dir.rglob("*") if p.is_file()]
            if self.artifacts_dir.is_dir()
            else []
        )
        return {
            "root": str(self.root),
            "manifest_files": len(manifests),
            "artifact_files": len(artifacts),
            "artifact_bytes": sum(p.stat().st_size for p in artifacts),
        }
