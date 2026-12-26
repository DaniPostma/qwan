"""Argument parsing and dispatch for ``qwan config``.

Public integration surface:

* :func:`run` — execute ``config <args>`` and return a process exit code.
* :func:`main` — alias of :func:`run` for console-script style wiring.
* :func:`build_parser` — standalone ``argparse`` parser for ``qwan config``.
* :func:`add_config_parser` / :func:`register` — attach the ``config``
  subparser to a parent ``qwan`` parser; the parent dispatches to
  ``args.config_handler`` (set on parsed args) or can call :func:`run`.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, TextIO

from . import operations
from .errors import (
    ConfigError,
    ConfigIOError,
    ConfigTuiError,
    ConfigValidationError,
    EDITOR_ERROR,
    PARSE_ERROR,
    READ_ERROR,
    diag,
)
from .io import read_config_document
from .layered import ConfigLoader
from .output import COLOR_MODES, OutputView, emit, emit_error
from .schema import DEFAULT_SCHEMA
from .tui import run_editor, tui_available

PROG = "qwan config"

EPILOG = """\
Layers (highest to lowest precedence):
  env > project > user > system > default
Project config is discovered from the current directory upward
(qwan.toml, qwan.json, .qwan/config.toml, .qwan/config.json).
Global options may appear before or after the subcommand.
Examples:
  qwan config list --source env
  qwan config get chat.temperature --trace
  qwan config set train.learning_rate 0.0005 --project
  qwan config set --profile gpu runtime.threads 16
  qwan config unset train.learning_rate --user
  qwan config validate --json
  qwan config diff --from default --to effective
  qwan config diff --from effective --to effective --profile-from work --profile-to default
  qwan config sources
  qwan config edit --user
"""

SNAPSHOT_LAYER_CHOICES = ("env", "project", "user", "system", "default", "effective")


def _add_common_options(parser: argparse.ArgumentParser) -> None:
    """Add global options usable before or after the subcommand."""

    parser.add_argument(
        "--config",
        dest="explicit_config",
        metavar="PATH",
        default=argparse.SUPPRESS,
        help="use PATH as the project-layer config file",
    )
    parser.add_argument(
        "-p",
        "--profile",
        dest="profile",
        metavar="NAME",
        default=argparse.SUPPRESS,
        help="profile to select (read commands) or write into (set/unset/edit)",
    )
    parser.add_argument(
        "--format",
        dest="output_format",
        choices=("auto", "rich", "plain", "json"),
        default=argparse.SUPPRESS,
        help="output format (default: auto)",
    )
    parser.add_argument(
        "--json",
        dest="output_format",
        action="store_const",
        const="json",
        default=argparse.SUPPRESS,
        help="shorthand for --format json",
    )
    parser.add_argument(
        "--plain",
        dest="output_format",
        action="store_const",
        const="plain",
        default=argparse.SUPPRESS,
        help="shorthand for --format plain",
    )
    parser.add_argument(
        "--rich",
        dest="output_format",
        action="store_const",
        const="rich",
        default=argparse.SUPPRESS,
        help="shorthand for --format rich",
    )
    parser.add_argument(
        "--color",
        dest="color",
        choices=COLOR_MODES,
        default=argparse.SUPPRESS,
        help="color policy: auto, always, never",
    )
    parser.add_argument(
        "--no-color",
        dest="color",
        action="store_const",
        const="never",
        default=argparse.SUPPRESS,
        help="disable ANSI color",
    )
    parser.add_argument(
        "--width",
        dest="width",
        type=int,
        default=argparse.SUPPRESS,
        metavar="COLS",
        help="force output width",
    )
    parser.add_argument(
        "--no-header",
        dest="no_header",
        action="store_true",
        default=argparse.SUPPRESS,
        help="omit table headers in plain output",
    )
    parser.add_argument(
        "--cwd",
        dest="cwd",
        metavar="DIR",
        default=argparse.SUPPRESS,
        help="working directory used for project config discovery",
    )
    parser.add_argument(
        "--non-interactive",
        "--no-tui",
        dest="no_tui",
        action="store_true",
        default=argparse.SUPPRESS,
        help="never launch the interactive config editor",
    )


def _add_scope_options(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--user",
        dest="scope",
        action="store_const",
        const="user",
        help="target the user config (default)",
    )
    group.add_argument(
        "--project",
        "--local",
        dest="scope",
        action="store_const",
        const="project",
        help="target the project config",
    )
    group.add_argument(
        "--system",
        dest="scope",
        action="store_const",
        const="system",
        help="target the system config",
    )
    parser.add_argument(
        "--file",
        dest="target_file",
        metavar="PATH",
        help="target an explicit TOML/JSON config file",
    )


def _add_subcommands(parser: argparse.ArgumentParser) -> None:
    common = argparse.ArgumentParser(add_help=False)
    _add_common_options(common)
    parser.add_argument("--version", action="version", version=f"qwan config (schema v{DEFAULT_SCHEMA.version})")

    sub = parser.add_subparsers(dest="config_action", required=True, metavar="COMMAND")

    p_get = sub.add_parser(
        "get",
        parents=[common],
        help="show a key's effective value and source",
        description="Show the effective value of one config key.",
    )
    p_get.add_argument("key", help="config key, e.g. chat.temperature")
    p_get.add_argument("--trace", action="store_true", help="include the full precedence trace")
    p_get.add_argument(
        "--source",
        "--show-source",
        dest="show_source",
        action="store_true",
        help="show source/precedence details (implies --trace)",
    )
    p_get.set_defaults(config_action="get", handler="get")

    p_list = sub.add_parser(
        "list",
        aliases=["ls"],
        parents=[common],
        help="list effective config keys and values",
        description="List all schema keys with effective values and sources.",
    )
    p_list.add_argument("--prefix", help="only keys starting with this prefix")
    p_list.add_argument("--section", help="only keys in this section")
    p_list.add_argument(
        "--modified",
        "--changed",
        dest="modified",
        action="store_true",
        help="only keys overridden from defaults",
    )
    p_list.add_argument(
        "--source",
        dest="source_filter",
        choices=("env", "project", "user", "system", "default"),
        help="only keys whose effective value comes from this layer",
    )
    p_list.add_argument("--trace", action="store_true", help="include precedence traces in JSON output")
    p_list.add_argument("--no-schema", dest="no_schema", action="store_true", help="omit schema fields from JSON")
    p_list.set_defaults(config_action="list", handler="list")

    p_set = sub.add_parser(
        "set",
        parents=[common],
        help="set a key in a config layer/file",
        description="Validate and set one config key in the selected target.",
    )
    p_set.add_argument("key", help="config key")
    p_set.add_argument("value", help="value (coerced using the schema; lists/dicts accept JSON or CSV)")
    _add_scope_options(p_set)
    p_set.set_defaults(config_action="set", handler="set")

    p_unset = sub.add_parser(
        "unset",
        parents=[common],
        help="remove a key from a config layer/file",
        description="Remove one config key from the selected target.",
    )
    p_unset.add_argument("key", help="config key")
    _add_scope_options(p_unset)
    p_unset.add_argument(
        "--ignore-missing",
        action="store_true",
        help="succeed even if the key/file is absent",
    )
    p_unset.set_defaults(config_action="unset", handler="unset")

    p_validate = sub.add_parser(
        "validate",
        parents=[common],
        help="validate files, profiles, environment, and schema",
        description="Validate all discovered config files, profiles, and env overrides.",
    )
    p_validate.add_argument(
        "--active-only",
        action="store_true",
        help="skip validation of inactive profile tables",
    )
    p_validate.set_defaults(config_action="validate", handler="validate")

    p_diff = sub.add_parser(
        "diff",
        parents=[common],
        help="compare two layers or profiles",
        description="Show key differences between two config snapshots.",
    )
    p_diff.add_argument(
        "--from",
        dest="source_from",
        choices=SNAPSHOT_LAYER_CHOICES,
        default="default",
        help="left snapshot (default: default)",
    )
    p_diff.add_argument(
        "--to",
        dest="source_to",
        choices=SNAPSHOT_LAYER_CHOICES,
        default="effective",
        help="right snapshot (default: effective)",
    )
    p_diff.add_argument(
        "--profile-from",
        "--from-profile",
        dest="profile_from",
        metavar="NAME",
        help="profile for the left snapshot ('none' for base)",
    )
    p_diff.add_argument(
        "--profile-to",
        "--to-profile",
        dest="profile_to",
        metavar="NAME",
        help="profile for the right snapshot ('none' for base)",
    )
    p_diff.set_defaults(config_action="diff", handler="diff")

    p_sources = sub.add_parser(
        "sources",
        aliases=["source", "show"],
        parents=[common],
        help="show layers, precedence, and per-key provenance",
        description="Show discovered paths, layer precedence, and effective key sources.",
    )
    p_sources.add_argument(
        "key",
        nargs="?",
        help="optional key to focus on (still shows layers)",
    )
    p_sources.set_defaults(config_action="sources", handler="sources")

    p_profiles = sub.add_parser(
        "profiles",
        parents=[common],
        help="list defined profiles and their overrides",
        description="List named profiles found across config layers.",
    )
    p_profiles.set_defaults(config_action="profiles", handler="profiles")

    p_schema = sub.add_parser(
        "schema",
        parents=[common],
        help="show the config schema registry",
        description="Show schema metadata for all keys or one key.",
    )
    p_schema.add_argument("key", nargs="?", help="optional key")
    p_schema.set_defaults(config_action="schema", handler="schema")

    p_edit = sub.add_parser(
        "edit",
        parents=[common],
        help="edit a config file in the Textual editor",
        description="Open the schema-aware Textual config editor (or external editor).",
    )
    _add_scope_options(p_edit)
    p_edit.add_argument(
        "--external",
        "--editor",
        dest="external",
        action="store_true",
        help="open the target in $VISUAL/$EDITOR instead of the TUI",
    )
    p_edit.add_argument(
        "--editor-command",
        dest="editor_command",
        metavar="CMD",
        help="explicit external editor command",
    )
    p_edit.add_argument(
        "--print-path",
        action="store_true",
        help="print the resolved target path and exit",
    )
    p_edit.set_defaults(config_action="edit", handler="edit")


def build_parser(prog: str = PROG) -> argparse.ArgumentParser:
    """Build the standalone ``qwan config`` argument parser."""

    parser = argparse.ArgumentParser(
        prog=prog,
        description="Inspect and edit layered QWAN configuration.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_common_options(parser)
    _add_subcommands(parser)
    return parser


def add_config_parser(
    subparsers: Any,
    *,
    name: str = "config",
    help: str = "inspect and edit layered configuration",
    aliases: Sequence[str] = (),
) -> argparse.ArgumentParser:
    """Attach a ``config`` subparser to a parent parser and return it.

    The returned parser has its own subcommands and sets ``config_handler`` on
    parsed args to :func:`run`-compatible signal?  Simpler for integrators:
    dispatch via ``return config_cli.run(namespace_argv)``; the parser exists
    for help/completion registration.  Also sets ``config_parser`` on args.
    """

    parser = subparsers.add_parser(
        name,
        aliases=list(aliases),
        help=help,
        description="Inspect and edit layered QWAN configuration.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_common_options(parser)
    _add_subcommands(parser)
    parser.set_defaults(config_parser=parser)
    return parser


register = add_config_parser


def _get(args: argparse.Namespace, name: str, default: Any = None) -> Any:
    return getattr(args, name, default)


def _view_from_args(args: argparse.Namespace) -> OutputView:
    return OutputView(
        format=_get(args, "output_format", "auto"),
        color=_get(args, "color", "auto"),
        width=_get(args, "width", None),
        show_header=not _get(args, "no_header", False),
    )


def _emit_plain_or_json_path(path: str, view: OutputView, stdout: TextIO, payload: dict[str, Any]) -> int:
    fmt = view.resolved_format(stdout)
    if fmt == "json":
        data = {"ok": True, **payload}
        stdout.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    else:
        stdout.write(path + "\n")
    try:
        stdout.flush()
    except Exception:
        pass
    return 0


def _external_editor_command(requested: Optional[str]) -> list[str]:
    raw = requested or os.environ.get("QWAN_EDITOR") or os.environ.get("VISUAL") or os.environ.get("EDITOR")
    if raw:
        parts = shlex.split(raw)
        if parts:
            return parts
    for candidate in ("nano", "vi", "vim"):
        found = shutil.which(candidate)
        if found:
            return [found]
    raise ConfigTuiError(
        "no external editor found",
        [
            diag(
                EDITOR_ERROR,
                "no external editor configured",
                hint="set $VISUAL/$EDITOR or pass --editor-command",
            )
        ],
    )


def _run_external_edit(
    loader: ConfigLoader,
    target: dict[str, Any],
    requested_command: Optional[str],
) -> dict[str, Any]:
    path = Path(target["path"])
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ConfigIOError(
            f"could not create directory {path.parent}: {exc}",
            [diag(READ_ERROR, f"could not create directory {path.parent}: {exc}", origin=str(path))],
        ) from None
    command = _external_editor_command(requested_command)
    argv = list(command)
    if any("%s" in part for part in argv):
        argv = [part.replace("%s", str(path)) for part in argv]
    else:
        argv.append(str(path))
    try:
        completed = subprocess.run(argv, check=False)
    except OSError as exc:
        raise ConfigTuiError(
            f"could not launch editor {command[0]!r}: {exc.strerror or exc}",
            [diag(EDITOR_ERROR, f"could not launch editor {command[0]!r}: {exc.strerror or exc}")],
        ) from None
    if completed.returncode != 0:
        raise ConfigError(
            f"editor exited with status {completed.returncode}",
            [diag(EDITOR_ERROR, f"editor exited with status {completed.returncode}", origin=str(path))],
        )
    if not path.exists():
        raise ConfigValidationError(
            f"editor did not create {path}",
            [diag(PARSE_ERROR, f"editor did not create {path}", origin=str(path))],
        )
    doc = read_config_document(path, layer=target["layer"], schema=loader.schema, format_hint=target["format"])
    diagnostics = list(doc.all_diagnostics)
    if not doc.has_errors:
        diagnostics.extend(loader._validate_raw_values(doc.values, layer=target["layer"], origin=str(path), doc=doc))
        if target.get("profile"):
            origin = f"{path} [profile {target['profile']}]"
            diagnostics.extend(
                loader._validate_raw_values(
                    doc.profiles.get(target["profile"], {}),
                    layer=target["layer"],
                    origin=origin,
                    doc=doc,
                    profile=target["profile"],
                )
            )
    errors = [d for d in diagnostics if d.severity == "error"]
    if errors:
        raise ConfigValidationError(f"{len(errors)} config error(s) in {path}", errors)
    return {
        "action": "edit",
        "path": str(path),
        "layer": target["layer"],
        "profile": target.get("profile"),
        "format": target["format"],
        "message": f"edited {path}",
    }


def _dispatch(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    cwd: str,
    stdout: TextIO,
    stderr: TextIO,
    stdin: TextIO,
) -> int:
    view = _view_from_args(args)
    action = _get(args, "config_action")
    if action is None:
        raise ConfigValidationError("missing config subcommand")

    common_profile = _get(args, "profile", None)
    explicit_config = _get(args, "explicit_config", None)

    # For writes, --profile targets a profile table; active profile selection
    # remains driven by env/config.  For reads it selects the active profile.
    if action in ("set", "unset", "edit"):
        loader_profile = None
    else:
        loader_profile = common_profile

    loader = ConfigLoader(
        schema=DEFAULT_SCHEMA,
        cwd=cwd,
        env=env,
        explicit_config=explicit_config,
        profile=loader_profile,
    )

    if action == "get":
        payload = operations.get_value(
            loader,
            args.key,
            include_trace=bool(_get(args, "trace", False) or _get(args, "show_source", False)),
        )
        return emit("get", payload, view, stdout)

    if action == "list":
        payload = operations.list_values(
            loader,
            prefix=_get(args, "prefix"),
            section=_get(args, "section"),
            modified_only=bool(_get(args, "modified", False)),
            source=_get(args, "source_filter"),
            include_trace=bool(_get(args, "trace", False)),
            profile=common_profile,
            include_schema=not bool(_get(args, "no_schema", False)),
        )
        return emit("list", payload, view, stdout)

    if action == "set":
        payload = operations.set_value(
            loader,
            args.key,
            args.value,
            scope=_get(args, "scope", "user") or "user",
            file=_get(args, "target_file"),
            profile=common_profile,
        )
        return emit("set", payload, view, stdout)

    if action == "unset":
        payload = operations.unset_value(
            loader,
            args.key,
            scope=_get(args, "scope", "user") or "user",
            file=_get(args, "target_file"),
            profile=common_profile,
            ignore_missing=bool(_get(args, "ignore_missing", False)),
        )
        return emit("unset", payload, view, stdout)

    if action == "validate":
        payload = operations.validate_config(
            loader,
            include_inactive_profiles=not bool(_get(args, "active_only", False)),
        )
        emit("validate", payload, view, stdout)
        return 0 if payload.get("ok") else 1

    if action == "diff":
        payload = operations.diff_configs(
            loader,
            source_from=_get(args, "source_from", "default"),
            source_to=_get(args, "source_to", "effective"),
            profile_from=_get(args, "profile_from"),
            profile_to=_get(args, "profile_to"),
        )
        return emit("diff", payload, view, stdout)

    if action == "sources":
        if args.key:
            key = loader.schema.ensure_key(loader.schema.normalize_key(args.key)).key
            keys = [key]
        else:
            keys = None
        payload = loader.sources_report(keys=keys)
        return emit("sources", payload, view, stdout)

    if action == "profiles":
        payload = operations.list_profiles(loader)
        return emit("profiles", payload, view, stdout)

    if action == "schema":
        payload = operations.schema_info(loader, _get(args, "key"))
        return emit("schema", payload, view, stdout)

    if action == "edit":
        target = operations.edit_target(
            loader,
            scope=_get(args, "scope", "user") or "user",
            file=_get(args, "target_file"),
            profile=common_profile,
        )
        if _get(args, "print_path", False):
            return _emit_plain_or_json_path(
                str(target["path"]),
                view,
                stdout,
                {"action": "edit", "path": target["path"], "format": target["format"], "layer": target["layer"]},
            )
        use_external = bool(_get(args, "external", False)) or bool(_get(args, "editor_command"))
        if not use_external and bool(_get(args, "no_tui", False)):
            use_external = True
        if use_external:
            payload = _run_external_edit(loader, target, _get(args, "editor_command"))
            return emit("edit", payload, view, stdout)
        if not tui_available():
            # Non-interactive / missing Textual: allow explicit env editor
            # fallback only when attached to a terminal; otherwise raise a
            # clear TUI_UNAVAILABLE diagnostic.
            has_editor = bool(
                os.environ.get("QWAN_EDITOR") or os.environ.get("VISUAL") or os.environ.get("EDITOR")
            )
            try:
                interactive = bool(stdin.isatty()) and bool(stdout.isatty())
            except Exception:
                interactive = False
            if has_editor and interactive:
                payload = _run_external_edit(loader, target, _get(args, "editor_command"))
                return emit("edit", payload, view, stdout)
            raise ConfigTuiError(
                "Textual is not available for the interactive config editor",
                [
                    diag(
                        "QWAN_CFG_TUI_UNAVAILABLE",
                        "Textual is required to launch the config editor",
                        hint="install 'textual' or use 'qwan config edit --external'",
                    )
                ],
            )
        code = run_editor(
            loader,
            target_path=target["path"],
            fmt=target["format"],
            layer=target["layer"],
            scope=target["scope"],
            profile=target.get("profile"),
        )
        return code

    raise ConfigValidationError(
        f"unsupported config command {action!r}",
        [diag("QWAN_CFG_USAGE", f"unsupported config command {action!r}")],
    )


def run(
    argv: Optional[Sequence[str]] = None,
    *,
    env: Optional[Mapping[str, str]] = None,
    cwd: Optional["str | os.PathLike[str]"] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    stdin: Optional[TextIO] = None,
) -> int:
    """Execute ``config`` subcommand arguments and return a process exit code."""

    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    inp = stdin if stdin is not None else sys.stdin
    environment = dict(os.environ if env is None else env)
    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:  # argparse help/usage exits
        code = exc.code
        if isinstance(code, int):
            return code
        return 0 if code is None else 2

    view = _view_from_args(args)
    cwd_value = _get(args, "cwd", None)
    work_dir = str(cwd if cwd is not None else cwd_value or os.getcwd())
    try:
        return _dispatch(
            args,
            env=environment,
            cwd=work_dir,
            stdout=out,
            stderr=err,
            stdin=inp,
        )
    except ConfigError as exc:
        emit_error(exc.to_dict(), view, err)
        return getattr(exc, "exit_code", 1) or 1
    except KeyboardInterrupt:
        err.write("error: interrupted\n")
        return 130


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Console-compatible alias for :func:`run`."""

    return run(argv)


__all__ = [
    "EPILOG",
    "PROG",
    "add_config_parser",
    "build_parser",
    "main",
    "register",
    "run",
]
