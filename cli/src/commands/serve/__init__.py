"""``qwan serve`` — local HTTP API server for the self-contained QWAN engine.

The package is standard-library-first: HTTP serving uses
``http.server.ThreadingHTTPServer``, request logging and metrics are
thread-safe in-process structures, and the live request-log UI uses Textual
with Rich helpers when installed.  No network-hosted AI or inference services
are used anywhere.
"""

from __future__ import annotations

from .adapters import (
    AdapterError,
    BaseRuntimeAdapter,
    CommandRuntimeAdapter,
    LocalRuntimeAdapter,
    adapter_name,
    crc32c,
    create_adapter,
    inspect_qbin,
)
from .app import (
    APIError,
    APIResponse,
    PROMETHEUS_CONTENT_TYPE,
    ROUTES,
    ServeApplication,
)
from .cli import build_parser, command_main, main, parse_args, run
from .config import (
    CORSConfig,
    ConfigError,
    RateLimitConfig,
    ServeConfig,
    config_from_args,
    config_from_env,
    load_config_file,
)
from .logstore import RequestLogEntry, RequestLogStore
from .metrics import Metrics
from .openapi import build_openapi, export_openapi, render_openapi
from .output import OutputWriter
from .rate_limit import RateLimitDecision, RateLimiter
from .server import (
    ServeController,
    ServeHTTPServer,
    ServeRequestHandler,
    create_http_server,
    create_server,
    run_serve,
)
from .tokenizer import (
    BASE_VOCAB_SIZE,
    ByteTokenizer,
    SPECIAL_TOKEN_LITERALS,
    SPECIAL_TOKEN_NAMES,
    TokenPiece,
)
from .tui import (
    RICH_AVAILABLE,
    TEXTUAL_AVAILABLE,
    ServeLogApp,
    render_log_table_rich,
    run_log_tui,
)

__version__ = "2.0.0"

run_tui = run_log_tui
serve_main = main

__all__ = [
    "APIError",
    "APIResponse",
    "AdapterError",
    "BASE_VOCAB_SIZE",
    "BaseRuntimeAdapter",
    "ByteTokenizer",
    "CORSConfig",
    "CommandRuntimeAdapter",
    "ConfigError",
    "LocalRuntimeAdapter",
    "Metrics",
    "OutputWriter",
    "PROMETHEUS_CONTENT_TYPE",
    "ROUTES",
    "RICH_AVAILABLE",
    "RateLimitConfig",
    "RateLimitDecision",
    "RateLimiter",
    "RequestLogEntry",
    "RequestLogStore",
    "SPECIAL_TOKEN_LITERALS",
    "SPECIAL_TOKEN_NAMES",
    "ServeApplication",
    "ServeConfig",
    "ServeController",
    "ServeHTTPServer",
    "ServeLogApp",
    "ServeRequestHandler",
    "TEXTUAL_AVAILABLE",
    "TokenPiece",
    "__version__",
    "adapter_name",
    "build_openapi",
    "build_parser",
    "command_main",
    "config_from_args",
    "config_from_env",
    "crc32c",
    "create_adapter",
    "create_http_server",
    "create_server",
    "export_openapi",
    "inspect_qbin",
    "load_config_file",
    "main",
    "parse_args",
    "render_log_table_rich",
    "render_openapi",
    "run",
    "run_log_tui",
    "run_serve",
    "run_tui",
    "serve_main",
]
