"""Platform detection and deterministic install paths for QWAN.

The installer never guesses from the current working directory when computing
installed locations.  All paths derive from the platform, environment overrides
(``QWAN_PREFIX``, ``QWAN_STATE_DIR`` and the XDG variables on POSIX) and the
explicit ``--prefix`` / ``--state-dir`` CLI options.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
import platform as _platform
import sys
from typing import Any, Dict, Mapping, Optional


@dataclass(frozen=True)
class PlatformInfo:
    system: str
    arch: str
    key: str
    is_windows: bool
    exe_suffix: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "system": self.system,
            "arch": self.arch,
            "key": self.key,
            "is_windows": self.is_windows,
            "exe_suffix": self.exe_suffix,
        }


def _normalise_system(value: str) -> str:
    lowered = value.strip().lower()
    if lowered.startswith("win"):
        return "windows"
    if lowered in {"darwin", "mac", "macos", "osx"}:
        return "darwin"
    if lowered.startswith("linux"):
        return "linux"
    if lowered in {"freebsd", "openbsd", "netbsd"}:
        return lowered
    return lowered or "unknown"


def _normalise_arch(value: str) -> str:
    lowered = value.strip().lower()
    mapping = {
        "x86_64": "x86_64",
        "amd64": "x86_64",
        "x64": "x86_64",
        "aarch64": "arm64",
        "arm64": "arm64",
        "armv7l": "armv7",
        "armv7": "armv7",
        "i386": "x86",
        "i686": "x86",
        "x86": "x86",
        "ppc64le": "ppc64le",
        "riscv64": "riscv64",
    }
    return mapping.get(lowered, lowered or "unknown")


def detect_platform(system: Optional[str] = None, machine: Optional[str] = None) -> PlatformInfo:
    raw_system = system if system is not None else sys.platform
    raw_machine = machine if machine is not None else _platform.machine()
    normal_system = _normalise_system(raw_system)
    normal_arch = _normalise_arch(raw_machine)
    is_windows = normal_system == "windows"
    return PlatformInfo(
        system=normal_system,
        arch=normal_arch,
        key=f"{normal_system}-{normal_arch}",
        is_windows=is_windows,
        exe_suffix=".exe" if is_windows else "",
    )


def _env_path(env: Mapping[str, str], *names: str) -> Optional[Path]:
    for name in names:
        raw = env.get(name)
        if raw:
            return Path(os.path.expandvars(os.path.expanduser(raw)))
    return None


@dataclass(frozen=True)
class PlatformPaths:
    platform: PlatformInfo
    prefix: Path
    state_dir: Path
    config_dir: Path
    cache_dir: Path
    data_dir: Path
    bin_dir: Path
    lib_dir: Path
    include_dir: Path
    share_dir: Path
    cli_dir: Path
    studio_dir: Path
    docs_dir: Path
    sample_models_dir: Path
    completions_dir: Path
    manifest_path: Path
    backup_dir: Path
    temp_dir: Path

    @classmethod
    def from_environment(
        cls,
        *,
        prefix: Optional[Path] = None,
        state_dir: Optional[Path] = None,
        env: Optional[Mapping[str, str]] = None,
        platform_info: Optional[PlatformInfo] = None,
    ) -> "PlatformPaths":
        env_map = dict(os.environ if env is None else env)
        info = platform_info or detect_platform()
        home = _env_path(env_map, "HOME", "USERPROFILE")
        if home is None:
            home = Path.home()

        if info.is_windows:
            local_app = _env_path(env_map, "LOCALAPPDATA") or (home / "AppData" / "Local")
            app_data = _env_path(env_map, "APPDATA") or (home / "AppData" / "Roaming")
            default_prefix = local_app / "QWAN"
            default_state = local_app / "QWAN" / "state"
            default_config = app_data / "QWAN" / "config"
            default_cache = local_app / "QWAN" / "cache"
        elif info.system == "darwin":
            default_prefix = home / ".local"
            default_state = home / "Library" / "Application Support" / "qwan" / "state"
            default_config = home / "Library" / "Application Support" / "qwan" / "config"
            default_cache = home / "Library" / "Caches" / "qwan"
        else:
            default_prefix = home / ".local"
            xdg_state = _env_path(env_map, "XDG_STATE_HOME") or (home / ".local" / "state")
            xdg_config = _env_path(env_map, "XDG_CONFIG_HOME") or (home / ".config")
            xdg_cache = _env_path(env_map, "XDG_CACHE_HOME") or (home / ".cache")
            default_state = xdg_state / "qwan"
            default_config = xdg_config / "qwan"
            default_cache = xdg_cache / "qwan"

        chosen_prefix = prefix or _env_path(env_map, "QWAN_PREFIX") or default_prefix
        chosen_state = state_dir or _env_path(env_map, "QWAN_STATE_DIR") or default_state
        chosen_config = _env_path(env_map, "QWAN_CONFIG_DIR") or default_config
        chosen_cache = _env_path(env_map, "QWAN_CACHE_DIR") or default_cache
        chosen_data = _env_path(env_map, "QWAN_DATA_DIR") or (chosen_prefix / "share" / "qwan")

        prefix_path = Path(chosen_prefix).expanduser()
        state_path = Path(chosen_state).expanduser()

        return cls(
            platform=info,
            prefix=prefix_path,
            state_dir=state_path,
            config_dir=Path(chosen_config).expanduser(),
            cache_dir=Path(chosen_cache).expanduser(),
            data_dir=Path(chosen_data).expanduser(),
            bin_dir=prefix_path / "bin",
            lib_dir=prefix_path / "lib",
            include_dir=prefix_path / "include",
            share_dir=prefix_path / "share" / "qwan",
            cli_dir=prefix_path / "lib" / "qwan" / "cli",
            studio_dir=prefix_path / "share" / "qwan" / "studio",
            docs_dir=prefix_path / "share" / "qwan" / "docs",
            sample_models_dir=prefix_path / "share" / "qwan" / "sample-models",
            completions_dir=prefix_path / "share" / "completions",
            manifest_path=state_path / "install-manifest.json",
            backup_dir=state_path / "backups",
            temp_dir=state_path / "tmp",
        )

    def destination(self, relative_path: str) -> Path:
        """Resolve a validated prefix-relative destination."""
        return self.prefix / relative_path

    def token_map(self, *, component_version: str = "", python_executable: Optional[str] = None) -> Dict[str, str]:
        """Tokens usable in artifact destinations and generated templates."""
        return {
            "prefix": str(self.prefix),
            "bin_dir": str(self.bin_dir),
            "lib_dir": str(self.lib_dir),
            "include_dir": str(self.include_dir),
            "share_dir": str(self.share_dir),
            "cli_dir": str(self.cli_dir),
            "cli_src": str(self.cli_dir / "src"),
            "state_dir": str(self.state_dir),
            "config_dir": str(self.config_dir),
            "cache_dir": str(self.cache_dir),
            "python": python_executable or sys.executable or "python3",
            "exe": self.platform.exe_suffix,
            "system": self.platform.system,
            "arch": self.platform.arch,
            "platform": self.platform.key,
            "version": component_version,
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "platform": self.platform.to_dict(),
            "prefix": str(self.prefix),
            "state_dir": str(self.state_dir),
            "config_dir": str(self.config_dir),
            "cache_dir": str(self.cache_dir),
            "data_dir": str(self.data_dir),
            "bin_dir": str(self.bin_dir),
            "lib_dir": str(self.lib_dir),
            "include_dir": str(self.include_dir),
            "share_dir": str(self.share_dir),
            "cli_dir": str(self.cli_dir),
            "studio_dir": str(self.studio_dir),
            "docs_dir": str(self.docs_dir),
            "sample_models_dir": str(self.sample_models_dir),
            "completions_dir": str(self.completions_dir),
            "manifest_path": str(self.manifest_path),
            "backup_dir": str(self.backup_dir),
            "temp_dir": str(self.temp_dir),
        }


class _SafeFormat(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def format_template(value: str, tokens: Mapping[str, Any]) -> str:
    """Format a template while leaving unknown placeholders untouched."""
    try:
        return value.format_map(_SafeFormat({k: str(v) for k, v in tokens.items()}))
    except (ValueError, IndexError):
        return value


def default_source_root() -> Path:
    """Locate the repository/source root containing release inputs.

    ``QWAN_SOURCE_ROOT`` wins.  Otherwise walk up from this module looking for
    the repository layout markers; fall back to the current working directory.
    """
    env_value = os.environ.get("QWAN_SOURCE_ROOT")
    if env_value:
        return Path(env_value).expanduser()
    here = Path(__file__).resolve()
    for parent in here.parents:
        markers = (parent / "cli" / "src", parent / "docs", parent / "src")
        if all(marker.exists() for marker in markers):
            return parent
    return Path.cwd()
