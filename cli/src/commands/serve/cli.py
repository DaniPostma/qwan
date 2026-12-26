"""Command-line entry point for ``qwan serve``."""

from __future__ import annotations

import argparse
import sys
from typing import Optional, Sequence

from .config import ConfigError, ServeConfig, config_from_args
from .openapi import export_openapi, render_openapi
from .server import run_serve


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qwan serve",
        description=(
            "Serve the local QWAN engine over an HTTP API (health, models, "
            "generate, compile, tokenize, metrics, and OpenAPI)."
        ),
    )
    parser.add_argument(
        "--config",
        metavar="PATH",
        help="JSON (or Python 3.11+ TOML) configuration file.",
    )
    parser.add_argument("--host", help="Bind host (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, help="Bind port (0 selects a free port).")
    parser.add_argument(
        "--model",
        "--bank",
        dest="model",
        metavar="PATH",
        help="Path to a local .qbin v2 model/bank artifact.",
    )
    parser.add_argument(
        "--model-name",
        help="Served model id/alias (defaults to the model filename stem or 'qwan').",
    )
    parser.add_argument(
        "--workers",
        type=int,
        help="Maximum concurrent HTTP request workers.",
    )

    cors_group = parser.add_argument_group("CORS")
    cors_group.add_argument(
        "--cors-origin",
        dest="cors_origins",
        action="append",
        metavar="ORIGIN",
        help="Allowed CORS origin (repeatable; supports '*' wildcards).",
    )
    cors_group.add_argument(
        "--no-cors",
        action="store_true",
        help="Disable all CORS response headers.",
    )
    cors_group.add_argument(
        "--cors-methods",
        metavar="LIST",
        help="Comma-separated CORS allowed methods (default: GET,POST,OPTIONS).",
    )
    cors_group.add_argument(
        "--cors-headers",
        metavar="LIST",
        help="Comma-separated CORS allowed request headers.",
    )

    auth_group = parser.add_argument_group("authentication")
    auth_group.add_argument(
        "--token",
        "--api-token",
        dest="token",
        metavar="TOKEN",
        help="Require Authorization: Bearer TOKEN or X-API-Key: TOKEN.",
    )
    auth_group.add_argument(
        "--no-auth",
        action="store_true",
        help="Disable token authentication even if configured elsewhere.",
    )

    rate_group = parser.add_argument_group("rate limiting")
    rate_group.add_argument(
        "--rate-limit",
        type=int,
        metavar="N",
        help="Requests allowed per rate-limit window.",
    )
    rate_group.add_argument(
        "--rate-window",
        type=float,
        metavar="SECONDS",
        help="Rate-limit window length in seconds.",
    )
    rate_group.add_argument(
        "--rate-burst",
        type=int,
        metavar="N",
        help="Token-bucket burst capacity (defaults to --rate-limit).",
    )
    rate_group.add_argument(
        "--no-rate-limit",
        action="store_true",
        help="Disable request rate limiting.",
    )

    adapter_group = parser.add_argument_group("runtime adapter")
    adapter_group.add_argument(
        "--adapter",
        metavar="SPEC",
        help=(
            "Adapter selection: 'local' (default), a local module:factory path, "
            "or 'command' when --adapter-command is supplied."
        ),
    )
    adapter_group.add_argument(
        "--adapter-command",
        metavar="CMD",
        help=(
            "Local executable for generate/tokenize/compile; receives JSON on "
            "stdin and prints JSON on stdout. The operation name is appended "
            "(or substituted for {operation})."
        ),
    )
    adapter_group.add_argument(
        "--compile-command",
        metavar="CMD",
        help="Optional separate local executable for the compile operation.",
    )
    adapter_group.add_argument(
        "--adapter-timeout",
        type=float,
        metavar="SECONDS",
        help="Timeout for adapter command invocations.",
    )

    limits_group = parser.add_argument_group("limits and shutdown")
    limits_group.add_argument(
        "--max-body-bytes",
        type=int,
        metavar="N",
        help="Maximum accepted HTTP request body size.",
    )
    limits_group.add_argument(
        "--max-input-chars",
        type=int,
        metavar="N",
        help="Maximum query/text length for generate and tokenize.",
    )
    limits_group.add_argument(
        "--shutdown-timeout",
        type=float,
        metavar="SECONDS",
        help="Graceful drain timeout for in-flight requests.",
    )
    limits_group.add_argument(
        "--log-store-size",
        type=int,
        metavar="N",
        help="Number of recent requests kept in the in-memory log store.",
    )

    output_group = parser.add_argument_group("output and TUI")
    output_group.add_argument(
        "--log-format",
        choices=("plain", "json"),
        help="Console event/request log format.",
    )
    output_group.add_argument(
        "--json",
        dest="log_format",
        action="store_const",
        const="json",
        default=None,
        help="Shorthand for --log-format json.",
    )
    output_group.add_argument(
        "--plain",
        dest="log_format",
        action="store_const",
        const="plain",
        default=None,
        help="Shorthand for --log-format plain.",
    )
    output_group.add_argument(
        "--log-file",
        metavar="PATH",
        help="Append JSON Lines request/event records to this file.",
    )
    output_group.add_argument(
        "--tui",
        dest="tui",
        action="store_true",
        default=None,
        help="Attach the live Textual request-log TUI (requires a TTY).",
    )
    output_group.add_argument(
        "--no-tui",
        dest="tui",
        action="store_false",
        default=None,
        help="Disable the live TUI even if enabled in config/env.",
    )
    output_group.add_argument(
        "--allow-local-paths",
        action="store_true",
        help="Allow /v1/compile to read a local .qms source path.",
    )
    output_group.add_argument(
        "--openapi",
        "--export-openapi",
        dest="export_openapi",
        metavar="PATH",
        help="Write the OpenAPI JSON document to PATH and exit ('-' prints to stdout).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version="qwan serve 2.0.0",
    )
    return parser


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    return build_parser().parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run ``qwan serve``; return a process exit code."""
    try:
        args = parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        if isinstance(code, int):
            return code
        return 2 if code else 0

    try:
        config: ServeConfig = config_from_args(args)
    except ConfigError as exc:
        print(f"qwan serve: configuration error: {exc}", file=sys.stderr)
        return 2

    export_path = getattr(args, "export_openapi", None)
    if export_path is not None:
        try:
            if export_path == "-":
                sys.stdout.write(render_openapi(config))
                sys.stdout.flush()
            else:
                written = export_openapi(export_path, config)
                print(f"Wrote OpenAPI document to {written}")
            return 0
        except OSError as exc:
            print(f"qwan serve: failed to export OpenAPI document: {exc}", file=sys.stderr)
            return 1

    try:
        return run_serve(config)
    except ConfigError as exc:
        print(f"qwan serve: configuration error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"qwan serve: failed to start server: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


run = main
command_main = main


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


__all__ = [
    "build_parser",
    "command_main",
    "main",
    "parse_args",
    "run",
]
