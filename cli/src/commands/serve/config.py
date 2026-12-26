"""Configuration for the ``qwan serve`` HTTP API server.

The configuration is deliberately self-contained (standard library only) so it
can be imported by the CLI dispatcher without pulling in Textual, Rich, or any
other optional dependency.  Values may come from three layers:

1. a JSON config file (``--config``),
2. environment variables (``QWAN_SERVE_*``),
3. explicit command-line arguments (highest priority).

Secrets (the API bearer token) are never included by :meth:`ServeConfig.to_dict`
or exposed through the HTTP API.
"""

from __future__ import annotations

import json
import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple


class ConfigError(ValueError):
    """Raised when serve configuration is invalid or cannot be loaded."""


def _as_tuple_str(value: Any, *, field_name: str) -> Tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        items: Iterable[Any] = [part.strip() for part in value.split(",")]
    elif isinstance(value, (list, tuple, set, frozenset)):
        items = value
    else:
        raise ConfigError(f"{field_name} must be a string or list of strings")
    result: List[str] = []
    seen = set()
    for item in items:
        text = str(item).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return tuple(result)


def _as_bool(value: Any, *, field_name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("1", "true", "yes", "on"):
            return True
        if lowered in ("0", "false", "no", "off", ""):
            return False
    raise ConfigError(f"{field_name} must be a boolean")


def _as_int(value: Any, *, field_name: str) -> int:
    if isinstance(value, bool):
        raise ConfigError(f"{field_name} must be an integer")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{field_name} must be an integer") from exc


def _as_float(value: Any, *, field_name: str) -> float:
    if isinstance(value, bool):
        raise ConfigError(f"{field_name} must be a number")
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{field_name} must be a number") from exc


def _command_tuple(value: Any, *, field_name: str) -> Optional[Tuple[str, ...]]:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            parts = tuple(shlex.split(text))
        except ValueError as exc:
            raise ConfigError(f"{field_name} is not a valid command string: {exc}") from exc
        return parts or None
    if isinstance(value, (list, tuple)):
        parts = tuple(str(part) for part in value if str(part) != "")
        return parts or None
    raise ConfigError(f"{field_name} must be a string or list of strings")


@dataclass
class CORSConfig:
    """Cross-origin resource sharing policy.

    An empty ``origins`` tuple disables CORS headers entirely.  A single
    ``"*"`` permits any origin (credentials must then be disabled).
    """

    origins: Tuple[str, ...] = ("*",)
    allow_methods: Tuple[str, ...] = ("GET", "POST", "OPTIONS")
    allow_headers: Tuple[str, ...] = (
        "Authorization",
        "Content-Type",
        "X-API-Key",
        "X-Request-Id",
    )
    expose_headers: Tuple[str, ...] = (
        "X-Request-Id",
        "X-RateLimit-Limit",
        "X-RateLimit-Remaining",
        "X-RateLimit-Reset",
        "Retry-After",
    )
    allow_credentials: bool = False
    max_age: int = 600

    def __post_init__(self) -> None:
        self.origins = _as_tuple_str(self.origins, field_name="cors.origins")
        self.allow_methods = tuple(
            method.upper()
            for method in _as_tuple_str(self.allow_methods, field_name="cors.allow_methods")
        )
        self.allow_headers = _as_tuple_str(self.allow_headers, field_name="cors.allow_headers")
        self.expose_headers = _as_tuple_str(
            self.expose_headers, field_name="cors.expose_headers"
        )
        self.allow_credentials = _as_bool(
            self.allow_credentials, field_name="cors.allow_credentials"
        )
        self.max_age = _as_int(self.max_age, field_name="cors.max_age")
        if self.max_age < 0:
            raise ConfigError("cors.max_age must be >= 0")
        if "*" in self.origins and self.allow_credentials:
            raise ConfigError(
                "cors.allow_credentials cannot be enabled with wildcard origin '*'"
            )

    @property
    def enabled(self) -> bool:
        return bool(self.origins)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "origins": list(self.origins),
            "allow_methods": list(self.allow_methods),
            "allow_headers": list(self.allow_headers),
            "expose_headers": list(self.expose_headers),
            "allow_credentials": self.allow_credentials,
            "max_age": self.max_age,
        }


@dataclass
class RateLimitConfig:
    """Token-bucket rate limiting keyed by client IP (or auth identity)."""

    enabled: bool = True
    limit: int = 120
    window_seconds: float = 60.0
    burst: Optional[int] = None

    def __post_init__(self) -> None:
        self.enabled = _as_bool(self.enabled, field_name="rate_limit.enabled")
        self.limit = _as_int(self.limit, field_name="rate_limit.limit")
        self.window_seconds = _as_float(
            self.window_seconds, field_name="rate_limit.window_seconds"
        )
        if self.burst is not None:
            self.burst = _as_int(self.burst, field_name="rate_limit.burst")
        if self.limit < 0:
            raise ConfigError("rate_limit.limit must be >= 0")
        if self.window_seconds <= 0:
            raise ConfigError("rate_limit.window_seconds must be > 0")
        if self.enabled and self.limit <= 0:
            raise ConfigError("rate_limit.limit must be > 0 when rate limiting is enabled")
        if self.burst is not None and self.burst <= 0:
            raise ConfigError("rate_limit.burst must be > 0")
        if self.enabled and self.burst is None:
            self.burst = self.limit

    @property
    def capacity(self) -> int:
        if self.burst is not None:
            return self.burst
        return max(self.limit, 1)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "limit": self.limit,
            "window_seconds": self.window_seconds,
            "burst": self.burst,
        }


@dataclass
class ServeConfig:
    """Runtime configuration for ``qwan serve``.

    ``model`` and ``bank`` are accepted aliases for the path to a local
    ``.qbin`` artifact.  ``token`` and ``auth_token`` are accepted aliases for
    the bearer token.  The canonical attributes are ``model`` and
    ``auth_token``; both aliases stay synchronized.
    """

    host: str = "127.0.0.1"
    port: int = 8080
    model: Optional[str] = None
    bank: Optional[str] = None
    model_name: Optional[str] = None
    workers: int = 4
    cors: CORSConfig = field(default_factory=CORSConfig)
    auth_token: Optional[str] = None
    token: Optional[str] = None
    rate_limit: RateLimitConfig = field(default_factory=RateLimitConfig)

    max_body_bytes: int = 1_048_576
    max_input_chars: int = 65_536
    adapter: str = "local"
    adapter_command: Optional[Tuple[str, ...]] = None
    compile_command: Optional[Tuple[str, ...]] = None
    adapter_timeout: float = 60.0
    shutdown_timeout: float = 10.0

    log_store_size: int = 2000
    log_format: str = "plain"
    log_file: Optional[str] = None
    tui: bool = False

    allow_local_paths: bool = False
    openapi_title: str = "QWAN Serve API"
    openapi_version: str = "2.0.0"
    service_version: str = "2.0.0"
    trust_proxy_headers: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.model, os.PathLike):
            self.model = os.fspath(self.model)
        if isinstance(self.bank, os.PathLike):
            self.bank = os.fspath(self.bank)
        self.host = str(self.host).strip()
        self.port = _as_int(self.port, field_name="port")
        self.workers = _as_int(self.workers, field_name="workers")
        if self.model_name is not None:
            self.model_name = str(self.model_name).strip() or None

        if isinstance(self.cors, Mapping):
            self.cors = CORSConfig(**dict(self.cors))
        elif isinstance(self.cors, (list, tuple, set, frozenset, str)):
            self.cors = CORSConfig(origins=tuple(self.cors) if not isinstance(self.cors, str) else self.cors)
        if not isinstance(self.cors, CORSConfig):
            raise ConfigError("cors must be a CORSConfig or mapping")

        if isinstance(self.rate_limit, Mapping):
            self.rate_limit = RateLimitConfig(**dict(self.rate_limit))
        if not isinstance(self.rate_limit, RateLimitConfig):
            raise ConfigError("rate_limit must be a RateLimitConfig or mapping")

        if self.auth_token is not None and not isinstance(self.auth_token, str):
            self.auth_token = str(self.auth_token)
        if self.token is not None and not isinstance(self.token, str):
            self.token = str(self.token)
        if self.auth_token and self.token and self.auth_token != self.token:
            raise ConfigError("auth_token and token specify different values")
        chosen_token = self.auth_token if self.auth_token is not None else self.token
        if chosen_token == "":
            chosen_token = None
        self.auth_token = chosen_token
        self.token = chosen_token

        if self.model is not None:
            self.model = str(self.model).strip() or None
        if self.bank is not None:
            self.bank = str(self.bank).strip() or None
        if self.model and self.bank and os.path.abspath(self.model) != os.path.abspath(self.bank):
            raise ConfigError("model and bank specify different paths")
        chosen_model = self.model or self.bank
        self.model = chosen_model
        self.bank = chosen_model

        self.max_body_bytes = _as_int(self.max_body_bytes, field_name="max_body_bytes")
        self.max_input_chars = _as_int(self.max_input_chars, field_name="max_input_chars")
        self.adapter = str(self.adapter or "local").strip() or "local"
        self.adapter_command = _command_tuple(
            self.adapter_command, field_name="adapter_command"
        )
        self.compile_command = _command_tuple(
            self.compile_command, field_name="compile_command"
        )
        self.adapter_timeout = _as_float(self.adapter_timeout, field_name="adapter_timeout")
        self.shutdown_timeout = _as_float(
            self.shutdown_timeout, field_name="shutdown_timeout"
        )
        self.log_store_size = _as_int(self.log_store_size, field_name="log_store_size")
        self.log_format = str(self.log_format).strip().lower()
        if self.log_file is not None:
            self.log_file = str(self.log_file).strip() or None
        self.tui = _as_bool(self.tui, field_name="tui")
        self.allow_local_paths = _as_bool(
            self.allow_local_paths, field_name="allow_local_paths"
        )
        self.trust_proxy_headers = _as_bool(
            self.trust_proxy_headers, field_name="trust_proxy_headers"
        )
        self.openapi_title = str(self.openapi_title).strip() or "QWAN Serve API"
        self.openapi_version = str(self.openapi_version).strip() or "2.0.0"
        self.service_version = str(self.service_version).strip() or "2.0.0"
        self.validate()

    def validate(self) -> None:
        if not self.host:
            raise ConfigError("host must not be empty")
        if not 0 <= self.port <= 65535:
            raise ConfigError("port must be between 0 and 65535")
        if not 1 <= self.workers <= 512:
            raise ConfigError("workers must be between 1 and 512")
        if self.max_body_bytes < 1:
            raise ConfigError("max_body_bytes must be >= 1")
        if self.max_input_chars < 1:
            raise ConfigError("max_input_chars must be >= 1")
        if self.adapter_timeout <= 0:
            raise ConfigError("adapter_timeout must be > 0")
        if self.shutdown_timeout < 0:
            raise ConfigError("shutdown_timeout must be >= 0")
        if self.log_store_size < 1:
            raise ConfigError("log_store_size must be >= 1")
        if self.log_format not in ("plain", "json"):
            raise ConfigError("log_format must be 'plain' or 'json'")
        if not self.adapter:
            raise ConfigError("adapter must not be empty")

    @property
    def model_id(self) -> str:
        if self.model_name:
            return self.model_name
        if self.model:
            return Path(self.model).stem or "qwan"
        return "qwan"

    @property
    def auth_enabled(self) -> bool:
        return bool(self.auth_token)

    @property
    def cors_origins(self) -> Tuple[str, ...]:
        return self.cors.origins

    def to_dict(self, *, redact_secrets: bool = True) -> Dict[str, Any]:
        token_value: Optional[str]
        if redact_secrets and self.auth_token:
            token_value = "***"
        else:
            token_value = self.auth_token
        return {
            "host": self.host,
            "port": self.port,
            "model": self.model,
            "model_name": self.model_name,
            "workers": self.workers,
            "cors": self.cors.to_dict(),
            "auth_token": token_value,
            "rate_limit": self.rate_limit.to_dict(),
            "max_body_bytes": self.max_body_bytes,
            "max_input_chars": self.max_input_chars,
            "adapter": self.adapter,
            "adapter_command": list(self.adapter_command) if self.adapter_command else None,
            "compile_command": list(self.compile_command) if self.compile_command else None,
            "adapter_timeout": self.adapter_timeout,
            "shutdown_timeout": self.shutdown_timeout,
            "log_store_size": self.log_store_size,
            "log_format": self.log_format,
            "log_file": self.log_file,
            "tui": self.tui,
            "allow_local_paths": self.allow_local_paths,
            "openapi_title": self.openapi_title,
            "openapi_version": self.openapi_version,
            "service_version": self.service_version,
            "trust_proxy_headers": self.trust_proxy_headers,
        }

    @classmethod
    def from_mapping(
        cls, mapping: Mapping[str, Any], *, base: Optional["ServeConfig"] = None
    ) -> "ServeConfig":
        """Build a config by overlaying ``mapping`` on ``base`` (or defaults)."""
        current: Dict[str, Any] = (
            base.to_dict(redact_secrets=False)
            if base is not None
            else cls().to_dict(redact_secrets=False)
        )
        if not isinstance(mapping, Mapping):
            raise ConfigError("configuration must be a mapping")
        allowed_top = set(cls.__dataclass_fields__.keys()) | {
            "api_token",
            "cors_origins",
            "rate_limiting",
        }
        overlay: Dict[str, Any] = {}
        for raw_key, value in mapping.items():
            key = str(raw_key)
            if key not in allowed_top:
                raise ConfigError(f"unknown configuration key: {key}")
            if key == "api_token":
                key = "auth_token"
            elif key == "cors_origins":
                current_cors = dict(current.get("cors") or {})
                current_cors["origins"] = list(_as_tuple_str(value, field_name="cors_origins"))
                current["cors"] = current_cors
                continue
            elif key == "rate_limiting":
                key = "rate_limit"
            if key == "cors" and isinstance(value, Mapping):
                merged_cors = dict(current.get("cors") or {})
                merged_cors.update(dict(value))
                overlay["cors"] = CORSConfig(**merged_cors)
            elif key == "rate_limit" and isinstance(value, Mapping):
                merged_limits = dict(current.get("rate_limit") or {})
                merged_limits.update(dict(value))
                overlay["rate_limit"] = RateLimitConfig(**merged_limits)
            elif key == "bank":
                # Handle bank/model conflict after the overlay is assembled.
                if value is not None:
                    overlay["bank"] = value
            elif key in ("auth_token", "token"):
                overlay["auth_token"] = value
            else:
                overlay[key] = value
        # If a mapping supplies both model and bank they are compared in
        # ServeConfig.__post_init__.  If only bank is supplied, clear the
        # inherited model so the new path wins.
        if "bank" in overlay and "model" not in mapping and "model" not in overlay:
            overlay["model"] = overlay["bank"]
        if "auth_token" in overlay:
            overlay["token"] = overlay["auth_token"]
        merged = dict(current)
        merged.update(overlay)
        return cls(**merged)


def load_config_file(path: str | os.PathLike[str]) -> Dict[str, Any]:
    """Read a JSON (or TOML on Python 3.11+) configuration mapping."""
    config_path = Path(path)
    try:
        raw = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read config file {config_path}: {exc}") from exc
    suffix = config_path.suffix.lower()
    try:
        if suffix == ".toml":
            try:
                import tomllib  # type: ignore[import-not-found]
            except ModuleNotFoundError as exc:  # pragma: no cover - Python 3.10
                raise ConfigError(
                    "TOML config files require Python 3.11+; use JSON instead"
                ) from exc
            data = tomllib.loads(raw)
        else:
            data = json.loads(raw)
    except ConfigError:
        raise
    except Exception as exc:
        raise ConfigError(f"cannot parse config file {config_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("config file root must be a JSON/TOML object")
    return data


def config_from_env(
    env: Optional[Mapping[str, str]] = None, *, base: Optional[ServeConfig] = None
) -> ServeConfig:
    """Overlay ``QWAN_SERVE_*`` environment variables on ``base``."""
    environ = os.environ if env is None else env
    mapping: Dict[str, Any] = {}

    def put(key: str, env_name: str, converter: Any = None) -> None:
        if env_name not in environ:
            return
        value: Any = environ[env_name]
        if converter is not None:
            value = converter(value)
        mapping[key] = value

    put("host", "QWAN_SERVE_HOST")
    put("port", "QWAN_SERVE_PORT", lambda v: _as_int(v, field_name="QWAN_SERVE_PORT"))
    put("model", "QWAN_SERVE_MODEL")
    put("bank", "QWAN_SERVE_BANK")
    put("model_name", "QWAN_SERVE_MODEL_NAME")
    put("workers", "QWAN_SERVE_WORKERS", lambda v: _as_int(v, field_name="QWAN_SERVE_WORKERS"))
    if "QWAN_SERVE_CORS_ORIGINS" in environ:
        mapping["cors_origins"] = environ["QWAN_SERVE_CORS_ORIGINS"]
    if "QWAN_SERVE_TOKEN" in environ:
        mapping["auth_token"] = environ["QWAN_SERVE_TOKEN"] or None
    elif "QWAN_SERVE_AUTH_TOKEN" in environ:
        mapping["auth_token"] = environ["QWAN_SERVE_AUTH_TOKEN"] or None

    if "QWAN_SERVE_RATE_LIMIT" in environ:
        rl = dict(
            mapping.get("rate_limit")
            or (base.rate_limit.to_dict() if base else RateLimitConfig().to_dict())
        )
        rl["limit"] = _as_int(
            environ["QWAN_SERVE_RATE_LIMIT"], field_name="QWAN_SERVE_RATE_LIMIT"
        )
        mapping["rate_limit"] = rl
    if "QWAN_SERVE_RATE_WINDOW" in environ:
        rl = dict(mapping.get("rate_limit") or (base.rate_limit.to_dict() if base else RateLimitConfig().to_dict()))
        rl["window_seconds"] = _as_float(
            environ["QWAN_SERVE_RATE_WINDOW"], field_name="QWAN_SERVE_RATE_WINDOW"
        )
        mapping["rate_limit"] = rl
    if "QWAN_SERVE_RATE_BURST" in environ:
        rl = dict(mapping.get("rate_limit") or (base.rate_limit.to_dict() if base else RateLimitConfig().to_dict()))
        rl["burst"] = _as_int(
            environ["QWAN_SERVE_RATE_BURST"], field_name="QWAN_SERVE_RATE_BURST"
        )
        mapping["rate_limit"] = rl
    if "QWAN_SERVE_RATE_LIMIT_ENABLED" in environ:
        rl = dict(mapping.get("rate_limit") or (base.rate_limit.to_dict() if base else RateLimitConfig().to_dict()))
        rl["enabled"] = _as_bool(
            environ["QWAN_SERVE_RATE_LIMIT_ENABLED"],
            field_name="QWAN_SERVE_RATE_LIMIT_ENABLED",
        )
        mapping["rate_limit"] = rl

    put("adapter", "QWAN_SERVE_ADAPTER")
    put("adapter_command", "QWAN_SERVE_ADAPTER_COMMAND")
    put("compile_command", "QWAN_SERVE_COMPILE_COMMAND")
    put("max_body_bytes", "QWAN_SERVE_MAX_BODY_BYTES", lambda v: _as_int(v, field_name="QWAN_SERVE_MAX_BODY_BYTES"))
    put("max_input_chars", "QWAN_SERVE_MAX_INPUT_CHARS", lambda v: _as_int(v, field_name="QWAN_SERVE_MAX_INPUT_CHARS"))
    put("log_format", "QWAN_SERVE_LOG_FORMAT")
    put("log_file", "QWAN_SERVE_LOG_FILE")
    if "QWAN_SERVE_TUI" in environ:
        mapping["tui"] = _as_bool(environ["QWAN_SERVE_TUI"], field_name="QWAN_SERVE_TUI")
    if "QWAN_SERVE_ALLOW_LOCAL_PATHS" in environ:
        mapping["allow_local_paths"] = _as_bool(
            environ["QWAN_SERVE_ALLOW_LOCAL_PATHS"],
            field_name="QWAN_SERVE_ALLOW_LOCAL_PATHS",
        )
    if not mapping:
        return base if base is not None else ServeConfig()
    return ServeConfig.from_mapping(mapping, base=base)


def build_parser():  # type: ignore[no-untyped-def]
    """Return the argument parser for ``qwan serve``.

    Kept here as well as in :mod:`cli` so the integrator can attach the
    parser to a larger CLI without importing the command runner.
    """
    from .cli import build_parser as _build_parser

    return _build_parser()


def config_from_args(args: Any, env: Optional[Mapping[str, str]] = None) -> ServeConfig:
    """Resolve a :class:`ServeConfig` from parsed CLI args, env, and config file."""
    config: Optional[ServeConfig] = None
    config_path = getattr(args, "config", None)
    if config_path:
        config = ServeConfig.from_mapping(load_config_file(config_path))
    config = config_from_env(env, base=config)

    mapping: Dict[str, Any] = {}

    def provided(name: str) -> bool:
        return getattr(args, name, None) is not None

    if provided("host"):
        mapping["host"] = args.host
    if provided("port"):
        mapping["port"] = args.port
    if provided("model"):
        mapping["model"] = args.model
    if provided("bank"):
        mapping["bank"] = args.bank
    if provided("model_name"):
        mapping["model_name"] = args.model_name
    if provided("workers"):
        mapping["workers"] = args.workers
    if provided("token"):
        mapping["auth_token"] = args.token
    if getattr(args, "no_auth", False):
        mapping["auth_token"] = None
    cors_override: Optional[Dict[str, Any]] = None
    if getattr(args, "no_cors", False):
        cors_override = dict((config.cors.to_dict() if config else CORSConfig().to_dict()))
        cors_override["origins"] = []
    if getattr(args, "cors_origins", None):
        cors_override = cors_override or dict(
            (config.cors.to_dict() if config else CORSConfig().to_dict())
        )
        cors_override["origins"] = list(
            _as_tuple_str(args.cors_origins, field_name="--cors-origin")
        )
    if getattr(args, "cors_methods", None):
        cors_override = cors_override or dict(
            (config.cors.to_dict() if config else CORSConfig().to_dict())
        )
        cors_override["allow_methods"] = list(
            _as_tuple_str(args.cors_methods, field_name="--cors-methods")
        )
    if getattr(args, "cors_headers", None):
        cors_override = cors_override or dict(
            (config.cors.to_dict() if config else CORSConfig().to_dict())
        )
        cors_override["allow_headers"] = list(
            _as_tuple_str(args.cors_headers, field_name="--cors-headers")
        )
    if cors_override is not None:
        mapping["cors"] = cors_override

    rl_changed = False
    rl = dict((config.rate_limit.to_dict() if config else RateLimitConfig().to_dict()))
    if provided("rate_limit"):
        rl["limit"] = args.rate_limit
        rl_changed = True
    if provided("rate_window"):
        rl["window_seconds"] = args.rate_window
        rl_changed = True
    if provided("rate_burst"):
        rl["burst"] = args.rate_burst
        rl_changed = True
    if getattr(args, "no_rate_limit", False):
        rl["enabled"] = False
        rl_changed = True
    if rl_changed:
        mapping["rate_limit"] = rl

    if provided("adapter"):
        mapping["adapter"] = args.adapter
    if provided("adapter_command"):
        mapping["adapter_command"] = args.adapter_command
    if provided("compile_command"):
        mapping["compile_command"] = args.compile_command
    if provided("adapter_timeout"):
        mapping["adapter_timeout"] = args.adapter_timeout
    if provided("max_body_bytes"):
        mapping["max_body_bytes"] = args.max_body_bytes
    if provided("max_input_chars"):
        mapping["max_input_chars"] = args.max_input_chars
    if provided("shutdown_timeout"):
        mapping["shutdown_timeout"] = args.shutdown_timeout
    if provided("log_store_size"):
        mapping["log_store_size"] = args.log_store_size
    if provided("log_format"):
        mapping["log_format"] = args.log_format
    if provided("log_file"):
        mapping["log_file"] = args.log_file
    if provided("tui"):
        mapping["tui"] = args.tui
    if getattr(args, "allow_local_paths", False):
        mapping["allow_local_paths"] = True

    if not mapping:
        return config if config is not None else ServeConfig()
    return ServeConfig.from_mapping(mapping, base=config)
