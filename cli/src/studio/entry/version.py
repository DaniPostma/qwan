"""Version resolution for the global ``qwan-studio`` entry point."""

from __future__ import annotations

import os
from pathlib import Path

_FALLBACK_VERSION = "2.0.0"


def _from_qwan_cli() -> str:
    try:
        from qwan_cli.version import __version__ as cli_version  # type: ignore

        text = str(cli_version).strip()
        if text:
            return text
    except Exception:
        pass
    return ""


def _from_repo_version_file() -> str:
    try:
        # cli/src/studio/entry/version.py -> repo root is four parents up.
        candidate = Path(__file__).resolve().parents[4] / "VERSION"
        if candidate.is_file():
            text = candidate.read_text(encoding="utf-8").strip()
            if text:
                return text
    except Exception:
        pass
    return ""


def _from_metadata() -> str:
    try:
        import importlib.metadata

        return str(importlib.metadata.version("qwan-cli")).strip()
    except Exception:
        return ""


def resolve_version() -> str:
    """Return the Studio/CLI version, preferring explicit environment override."""

    override = os.environ.get("QWAN_STUDIO_VERSION", "").strip()
    if override:
        return override
    for getter in (_from_qwan_cli, _from_repo_version_file, _from_metadata):
        value = getter()
        if value:
            return value
    return _FALLBACK_VERSION


__version__ = resolve_version()

__all__ = ["__version__", "resolve_version"]
