"""Argparse CLI for ``qwan pack`` and ``qwan unpack``.

Exposes both standalone entry points (``pack_main`` / ``unpack_main``) and
subparser registration helpers (``add_pack_subparser`` /
``add_unpack_subparser``) so the integrator can wire this package into the
top-level ``qwan`` dispatcher without coupling to its internals.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Sequence

from .errors import (
    BundleFormatError,
    IntegrityError,
    PackError,
    SignatureError,
    UsageError,
)
from .format import pack_bundle, read_bundle_info
from .models import BundleInfo, PackResult, UnpackResult, VerifyReport
from .progress import progress_session
from .signing import (
    HmacSignatureProvider,
    SignatureProvider,
    default_signature_path,
    make_hmac_provider,
    sign_bundle_file,
)
from .unpack import unpack_bundle
from .verify import verify_bundle
from .viewer import print_bundle_summary, render_bundle_table, run_viewer

PACK_COMMANDS = frozenset(
    {"create", "list", "ls", "inspect", "verify", "check", "view", "show", "extract", "sign"}
)
_KNOWN_SUFFIXES = (".qwpack", ".qwanpack", ".bundle", ".pack")


class _Parser(argparse.ArgumentParser):
    """ArgumentParser that raises UsageError instead of exiting on bad args."""

    def error(self, message: str) -> None:  # type: ignore[override]
        raise UsageError(message)


def _emit_json(payload: Any) -> None:
    json.dump(payload, sys.stdout, indent=2, sort_keys=True, ensure_ascii=False)
    sys.stdout.write("\n")


def _console(stream: Any | None = None) -> Any:
    from rich.console import Console

    return Console(file=stream, highlight=False)


def _print_error(exc: PackError, *, json_mode: bool) -> None:
    if json_mode:
        _emit_json(exc.to_dict())
        return
    try:
        console = _console(sys.stderr)
        details = ""
        if exc.details:
            details = " (" + ", ".join(
                f"{key}={value}" for key, value in sorted(exc.details.items())
                if key != "issues"
            ) + ")"
        console.print(f"[bold red]error[/] [red]{exc.code}[/]: {exc.message}{details}")
        issues = exc.details.get("issues")
        if isinstance(issues, list) and issues:
            for issue in issues:
                if isinstance(issue, dict):
                    entry = issue.get("entry")
                    suffix = f" [{entry}]" if entry else ""
                    console.print(
                        f"  - {issue.get('code', 'ERROR')}: "
                        f"{issue.get('message', '')}{suffix}"
                    )
    except ImportError:
        print(f"error {exc.code}: {exc.message}", file=sys.stderr)
        issues = exc.details.get("issues")
        if isinstance(issues, list):
            for issue in issues:
                if isinstance(issue, dict):
                    print(f"  - {issue.get('code')}: {issue.get('message')}", file=sys.stderr)


def _parse_metadata(items: Sequence[str] | None) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    for item in items or ():
        if "=" not in item:
            raise UsageError(
                "Metadata must be KEY=VALUE", details={"value": item}
            )
        key, raw = item.split("=", 1)
        key = key.strip()
        if not key:
            raise UsageError("Metadata key must not be empty", details={"value": item})
        try:
            metadata[key] = json.loads(raw)
        except json.JSONDecodeError:
            metadata[key] = raw
    return metadata


def _add_signing_key_args(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--key-file",
        help="File containing the HMAC signing key (one trailing newline stripped)",
    )
    group.add_argument(
        "--key-env",
        help="Environment variable containing the HMAC signing key",
    )
    group.add_argument(
        "--key-hex",
        help="Hex-encoded HMAC signing key",
    )
    parser.add_argument(
        "--key-id",
        default="default",
        help="Key identifier recorded in detached signatures (default: default)",
    )


def _key_args_present(args: argparse.Namespace) -> bool:
    return bool(
        getattr(args, "key_file", None)
        or getattr(args, "key_env", None)
        or getattr(args, "key_hex", None)
    )


def _provider_from_args(args: argparse.Namespace) -> HmacSignatureProvider | None:
    if not _key_args_present(args):
        return None
    return make_hmac_provider(
        key_file=getattr(args, "key_file", None),
        key_env=getattr(args, "key_env", None),
        key_hex=getattr(args, "key_hex", None),
        key_id=getattr(args, "key_id", "default") or "default",
    )


def _signature_verify_context(
    args: argparse.Namespace, bundle: str
) -> tuple[str | None, SignatureProvider | None]:
    """Resolve detached signature path + provider for verify/unpack."""
    explicit_sig = getattr(args, "signature", None)
    provider = _provider_from_args(args)
    if explicit_sig and provider is None:
        raise UsageError(
            "Verifying a detached signature requires a key source "
            "(--key-file, --key-env, or --key-hex)"
        )
    if provider is None:
        return None, None
    sig_path = explicit_sig if explicit_sig else str(default_signature_path(bundle))
    return sig_path, provider


def _progress_enabled(args: argparse.Namespace) -> bool:
    return not bool(getattr(args, "no_progress", False)) and not bool(
        getattr(args, "json", False)
    )


def _add_common_output_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    parser.add_argument(
        "--no-progress",
        action="store_true",
        help="Disable Rich progress reporting",
    )


def _default_bundle_output(
    sources: Sequence[str], name: str | None, output: str | None
) -> str:
    if output:
        candidate = Path(output)
        if candidate.is_dir() or output.endswith(("/", os.sep)):
            default_name = _default_bundle_filename(sources, name)
            return str(candidate / default_name)
        return output
    return _default_bundle_filename(sources, name)


def _default_bundle_filename(
    sources: Sequence[str], name: str | None
) -> str:
    if name:
        base = name
    elif len(sources) == 1:
        source = Path(sources[0])
        base = source.name if source.is_dir() else source.stem
    else:
        base = "bundle"
    if base.lower().endswith(_KNOWN_SUFFIXES):
        return base
    return f"{base}.qwpack"


def _default_unpack_destination(bundle: str) -> str:
    path = Path(bundle)
    name = path.name
    lower = name.lower()
    for suffix in _KNOWN_SUFFIXES:
        if lower.endswith(suffix):
            name = name[: -len(suffix)]
            break
    if not name:
        name = path.stem or "bundle"
    return str(Path.cwd() / f"{name}.unpacked")


def _result_exit_code(report: VerifyReport) -> int:
    if report.ok:
        return 0
    if not report.issues:
        return IntegrityError.exit_code
    code = report.issues[0].code
    if code == IntegrityError.code:
        return IntegrityError.exit_code
    if code == SignatureError.code:
        return SignatureError.exit_code
    return BundleFormatError.exit_code


# ---------------------------------------------------------------------------
# Commands


def _cmd_create(args: argparse.Namespace) -> int:
    sources = list(args.sources)
    output = _default_bundle_output(sources, args.name, args.output)
    signer = _provider_from_args(args)
    signature_path = getattr(args, "signature", None)
    if signature_path and signer is None:
        raise UsageError("--signature output requires a signing key source")
    metadata = _parse_metadata(args.metadata)
    with progress_session(enabled=_progress_enabled(args)) as progress:
        result: PackResult = pack_bundle(
            sources,
            output,
            name=args.name,
            compression=args.compression,
            level=args.level,
            includes=args.include or (),
            excludes=args.exclude or (),
            metadata=metadata,
            description=args.description or "",
            deterministic=args.deterministic,
            overwrite=args.force,
            signature_path=signature_path,
            signer=signer,
            progress=progress,
        )
    if args.json:
        _emit_json(result.to_dict())
    else:
        console = _console()
        ratio = (
            f"{(result.bundle_size / result.total_size) * 100:.1f}%"
            if result.total_size
            else "n/a"
        )
        console.print(
            f"[bold green]Packed[/] {result.entry_count} entries into "
            f"[bold]{result.bundle}[/] "
            f"({result.bundle_size} bytes, {ratio} of original)"
        )
        console.print(f"Bundle ID: {result.bundle_id}")
        console.print(f"Compression: {result.compression}")
        if result.signature_path:
            console.print(f"Signature: {result.signature_path}")
    if args.view and not args.json:
        run_viewer(result.bundle, plain=args.plain if hasattr(args, "plain") else False)
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    info = read_bundle_info(args.bundle)
    if args.json:
        _emit_json(info.to_dict())
    else:
        render_bundle_table(info, console=_console())
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    signature_path, provider = _signature_verify_context(args, args.bundle)
    with progress_session(enabled=_progress_enabled(args)) as progress:
        report = verify_bundle(
            args.bundle,
            signature_path=signature_path,
            provider=provider,
            progress=progress,
        )
    if args.json:
        _emit_json(report.to_dict())
    else:
        console = _console()
        if report.ok:
            console.print(
                f"[bold green]OK[/] {report.bundle_path}: "
                f"{report.entries_checked} entries, "
                f"{report.bytes_checked} bytes verified"
            )
            if report.signature:
                console.print(
                    f"Signature OK: {report.signature.get('algorithm')} "
                    f"key={report.signature.get('key_id')}"
                )
        else:
            console.print(
                f"[bold red]FAILED[/] {report.bundle_path}: "
                f"{len(report.issues)} issue(s)"
            )
            for issue in report.issues:
                entry = f" [{issue.entry}]" if issue.entry else ""
                console.print(f"  - {issue.code}: {issue.message}{entry}")
    return _result_exit_code(report)


def _cmd_view(args: argparse.Namespace) -> int:
    if args.json:
        info = read_bundle_info(args.bundle)
        _emit_json(info.to_dict())
        return 0
    return run_viewer(args.bundle, plain=args.plain, console=_console())


def _cmd_extract(args: argparse.Namespace) -> int:
    signature_path, provider = _signature_verify_context(args, args.bundle)
    destination = args.dest or _default_unpack_destination(args.bundle)
    with progress_session(enabled=_progress_enabled(args)) as progress:
        result: UnpackResult = unpack_bundle(
            args.bundle,
            destination,
            overwrite=args.force,
            only=args.only or (),
            verify=not args.no_verify,
            signature_path=signature_path,
            provider=provider,
            progress=progress,
        )
    _finish_unpack_output(args, result)
    return 0


def _finish_unpack_output(args: argparse.Namespace, result: UnpackResult) -> None:
    if args.json:
        _emit_json(result.to_dict())
        return
    console = _console()
    console.print(
        f"[bold green]Unpacked[/] {result.entry_count} entries "
        f"({result.bytes_written} bytes) into [bold]{result.destination}[/]"
    )
    if result.signature_path:
        console.print(f"Signature: {result.signature_path} (verified)")


def _cmd_sign(args: argparse.Namespace) -> int:
    provider = _provider_from_args(args)
    if provider is None:
        raise UsageError(
            "signing requires a key source (--key-file, --key-env, or --key-hex)"
        )
    info = read_bundle_info(args.bundle)
    target = args.output or str(default_signature_path(args.bundle))
    result = sign_bundle_file(
        args.bundle,
        provider,
        target,
        overwrite=args.force,
    )
    if args.json:
        _emit_json(
            {
                "ok": True,
                "bundle": info.path,
                "signature_path": result.signature_path,
                "signature": result.signature.to_dict(),
            }
        )
    else:
        console = _console()
        console.print(
            f"[bold green]Signed[/] {result.bundle_path} -> "
            f"{result.signature_path}"
        )
        console.print(
            f"Algorithm: {result.signature.algorithm}  "
            f"Key id: {result.signature.key_id}"
        )
        console.print(f"Bundle SHA-256: {result.signature.bundle_sha256}")
    return 0


# ---------------------------------------------------------------------------
# Parsers


def add_pack_subparser(subparsers: Any) -> argparse.ArgumentParser:
    """Register the ``pack`` command on an existing subparsers object."""
    parser = subparsers.add_parser(
        "pack",
        help="Create, inspect, verify, view, sign, or unpack QWPACK bundles",
        description=(
            "Pack qbin models and assets into a versioned, checksummed QWPACK "
            "bundle; inspect, verify, sign, view, or unpack bundles."
        ),
    )
    _configure_pack_parser(parser)
    return parser


def _configure_pack_parser(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    create = sub.add_parser(
        "create",
        help="Create a bundle from qbin models and assets",
        description="Create a QWPACK v1 bundle from files/directories.",
    )
    create.add_argument("sources", nargs="+", help="Files and directories to pack")
    create.add_argument("-o", "--output", help="Output bundle path (default <name>.qwpack)")
    create.add_argument("--name", help="Bundle name recorded in the manifest")
    create.add_argument(
        "--compression",
        default="auto",
        choices=["auto", "store", "deflate", "lzma"],
        help="Compression codec (default: auto)",
    )
    create.add_argument(
        "--level", type=int, default=None, help="Compression level 0-9"
    )
    create.add_argument(
        "--include",
        action="append",
        metavar="GLOB",
        help="Only pack member paths matching this glob (repeatable)",
    )
    create.add_argument(
        "--exclude",
        action="append",
        metavar="GLOB",
        help="Skip member paths matching this glob (repeatable)",
    )
    create.add_argument(
        "--metadata",
        action="append",
        metavar="KEY=VALUE",
        help="Attach manifest metadata (repeatable; VALUE parsed as JSON or string)",
    )
    create.add_argument("--description", help="Bundle description")
    create.add_argument(
        "--deterministic",
        action="store_true",
        help="Use fixed epoch timestamp (or SOURCE_DATE_EPOCH) and stable ordering",
    )
    create.add_argument(
        "--force", action="store_true", help="Overwrite an existing bundle/signature"
    )
    create.add_argument(
        "--signature", help="Detached signature sidecar path (default <bundle>.sig)"
    )
    _add_signing_key_args(create)
    create.add_argument(
        "--view", action="store_true", help="Open the viewer after packing"
    )
    create.add_argument(
        "--plain", action="store_true", help="With --view, skip the TUI and print a table"
    )
    _add_common_output_args(create)
    create.set_defaults(func=_cmd_create)

    list_cmd = sub.add_parser(
        "list",
        aliases=["ls", "inspect"],
        help="List bundle entries from the manifest",
    )
    list_cmd.add_argument("bundle", help="Bundle file")
    _add_common_output_args(list_cmd)
    list_cmd.set_defaults(func=_cmd_list)

    verify = sub.add_parser(
        "verify", aliases=["check"], help="Verify container, checksums, and signature"
    )
    verify.add_argument("bundle", help="Bundle file")
    verify.add_argument(
        "--signature", help="Detached signature file (default <bundle>.sig)"
    )
    _add_signing_key_args(verify)
    _add_common_output_args(verify)
    verify.set_defaults(func=_cmd_verify)

    view = sub.add_parser(
        "view", aliases=["show"], help="Open the TUI pack viewer (or table)"
    )
    view.add_argument("bundle", help="Bundle file")
    view.add_argument(
        "--plain", action="store_true", help="Print a Rich table instead of launching TUI"
    )
    view.add_argument("--json", action="store_true", help="Emit manifest JSON")
    view.set_defaults(func=_cmd_view)

    extract = sub.add_parser(
        "extract", help="Verify and safely unpack a bundle"
    )
    _configure_unpack_arguments(extract)
    extract.set_defaults(func=_cmd_extract)

    sign = sub.add_parser(
        "sign", help="Create a detached signature sidecar for an existing bundle"
    )
    sign.add_argument("bundle", help="Bundle file")
    sign.add_argument("-o", "--output", help="Signature output path (default <bundle>.sig)")
    sign.add_argument("--force", action="store_true", help="Overwrite existing signature")
    _add_signing_key_args(sign)
    sign.add_argument("--json", action="store_true", help="Emit JSON")
    sign.set_defaults(func=_cmd_sign)


def _configure_unpack_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("bundle", help="Bundle file to unpack")
    parser.add_argument(
        "-d",
        "--dest",
        "--output",
        dest="dest",
        help="Destination directory (default ./<name>.unpacked)",
    )
    parser.add_argument(
        "--force", action="store_true", help="Overwrite existing regular files"
    )
    parser.add_argument(
        "--only",
        action="append",
        metavar="GLOB",
        help="Only extract entries matching this path/glob (repeatable)",
    )
    parser.add_argument(
        "--no-verify",
        action="store_true",
        help="Skip the pre-extraction full verification pass (per-entry checks still run)",
    )
    parser.add_argument(
        "--signature",
        help="Detached signature sidecar (default <bundle>.sig with a key)",
    )
    _add_signing_key_args(parser)
    _add_common_output_args(parser)
    parser.set_defaults(func=_cmd_extract)


def build_pack_parser(prog: str = "qwan pack") -> argparse.ArgumentParser:
    parser = _Parser(
        prog=prog,
        description=(
            "Create, inspect, verify, view, sign, and unpack QWPACK bundles. "
            "If no subcommand is given, 'create' is assumed."
        ),
    )
    _configure_pack_parser(parser)
    return parser


def build_unpack_parser(prog: str = "qwan unpack") -> argparse.ArgumentParser:
    parser = _Parser(
        prog=prog,
        description="Verify and safely unpack a QWPACK bundle.",
    )
    _configure_unpack_arguments(parser)
    return parser


def add_unpack_subparser(subparsers: Any) -> argparse.ArgumentParser:
    """Register the top-level ``unpack`` command."""
    parser = subparsers.add_parser(
        "unpack",
        help="Verify and safely unpack a QWPACK bundle",
        description="Verify and safely unpack a QWPACK bundle.",
    )
    _configure_unpack_arguments(parser)
    return parser


def _run_parser(parser: argparse.ArgumentParser, argv: Sequence[str], *, prog: str) -> int:
    argv_list = list(argv)
    json_mode = "--json" in argv_list
    try:
        args = parser.parse_args(argv_list)
        if not hasattr(args, "func"):
            parser.print_help()
            return 0
        return int(args.func(args) or 0)
    except PackError as exc:
        _print_error(exc, json_mode=json_mode)
        return exc.exit_code
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


def pack_main(argv: Sequence[str] | None = None) -> int:
    """Entry point for ``qwan pack``."""
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] not in PACK_COMMANDS and args_list[0] not in (
        "-h",
        "--help",
    ):
        args_list = ["create", *args_list]
    parser = build_pack_parser()
    return _run_parser(parser, args_list, prog="qwan pack")


def unpack_main(argv: Sequence[str] | None = None) -> int:
    """Entry point for ``qwan unpack``."""
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = build_unpack_parser()
    result = _run_parser(parser, args_list, prog="qwan unpack")
    return result


def main(argv: Sequence[str] | None = None) -> int:
    """Module entry point: first token selects ``pack`` or ``unpack``.

    With no leading selector the arguments are treated as ``qwan pack ...``.
    """
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] == "unpack":
        return unpack_main(args_list[1:])
    if args_list and args_list[0] == "pack":
        return pack_main(args_list[1:])
    return pack_main(args_list)


def pack_command(args: argparse.Namespace) -> int:
    """Callable hook for dispatchers that pre-parse args into a Namespace."""
    func = getattr(args, "func", None)
    if func is None:
        raise UsageError("pack command Namespace has no handler")
    return int(func(args) or 0)


def unpack_command(args: argparse.Namespace) -> int:
    args.func = _cmd_extract
    return int(_cmd_extract(args) or 0)


# Re-exported convenience names for dispatchers.
__all__ = [
    "HmacSignatureProvider",
    "add_pack_subparser",
    "add_unpack_subparser",
    "build_pack_parser",
    "build_unpack_parser",
    "main",
    "pack_command",
    "pack_main",
    "unpack_command",
    "unpack_main",
]

# Referenced for re-export clarity.
_ = SignatureProvider
