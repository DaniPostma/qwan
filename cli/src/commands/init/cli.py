"""Command-line interface and Rich output for ``qwan init`` / ``qwan new``."""

from __future__ import annotations

import argparse
import sys
from typing import Any, Optional, Sequence

from .models import (
    DEFAULT_CHECKPOINT_DIR,
    DEFAULT_DATASET,
    TEMPLATE_IDS,
    TEMPLATES,
    InitOptions,
    InitResult,
    ModelSettings,
    ValidationError,
)
from .scaffold import execute_init
from .validation import normalize_template

try:  # Rich is part of the CLI stack; keep a plain fallback for minimal hosts.
    from rich.console import Console
    from rich.markup import escape as _escape
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text

    RICH_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised only without Rich installed
    Console = None  # type: ignore[assignment]
    Panel = None  # type: ignore[assignment]
    Table = None  # type: ignore[assignment]
    Text = None  # type: ignore[assignment]
    RICH_AVAILABLE = False

    def _escape(value: Any) -> str:
        return str(value)


EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2
EXIT_CANCELLED = 130


def _template_arg(value: str) -> str:
    try:
        return normalize_template(value)
    except ValidationError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _add_common_arguments(parser: argparse.ArgumentParser, command: str) -> None:
    parser.add_argument(
        "name",
        nargs="?",
        help=(
            "project name; creates ./<name> unless --dir is given "
            + ("(required for 'new' unless --dir is given)" if command == "new" else "")
        ),
    )
    parser.add_argument(
        "--name",
        dest="name_option",
        metavar="NAME",
        help="project name (alternative to the positional argument)",
    )
    parser.add_argument(
        "-d",
        "--dir",
        "--directory",
        dest="directory",
        metavar="PATH",
        help=(
            "target directory (default: ./<name>; 'qwan init' without a name "
            "targets the current directory)"
        ),
    )
    parser.add_argument(
        "-t",
        "--template",
        type=_template_arg,
        default="language-model",
        metavar="{" + ",".join(TEMPLATE_IDS) + "}",
        help=(
            "project template: language-model, classifier, embedding, or blank "
            "(aliases: lm, classify, embed, minimal)"
        ),
    )
    parser.add_argument(
        "--model-name",
        metavar="IDENT",
        help=".qms model identifier (default: derived from the project name)",
    )
    parser.add_argument(
        "--description",
        metavar="TEXT",
        help="short project description written into metadata and docs",
    )

    model = parser.add_argument_group("model settings")
    model.add_argument("--vocab-size", type=int, default=ModelSettings.vocab_size,
                       help="tokenizer vocabulary size, >= 268 (default: 4096)")
    model.add_argument("--dim", type=int, default=ModelSettings.dim,
                       help="language-model hidden width (default: 128)")
    model.add_argument("--layers", type=int, default=ModelSettings.layers,
                       help="language-model residual layers (default: 2)")
    model.add_argument("--seq-len", type=int, default=ModelSettings.seq_len,
                       help="reference sequence length for docs/config (default: 128)")
    model.add_argument("--num-classes", type=int, default=ModelSettings.num_classes,
                       help="classifier number of classes (default: 4)")
    model.add_argument("--embedding-dim", type=int,
                       default=ModelSettings.embedding_dim,
                       help="embedding template output width (default: 128)")
    model.add_argument("--feature-dim", type=int,
                       default=ModelSettings.feature_dim,
                       help="classifier/blank input feature width (default: 64)")
    model.add_argument("--hidden-dim", type=int,
                       default=ModelSettings.hidden_dim,
                       help="classifier hidden width (default: 64)")
    model.add_argument("--epochs", type=int, default=ModelSettings.epochs,
                       help="training epochs written to the train block (default: 3)")
    model.add_argument("--batch-size", type=int,
                       default=ModelSettings.batch_size,
                       help="training batch size (default: 16)")
    model.add_argument("--lr", type=float,
                       default=ModelSettings.learning_rate,
                       help="AdamW learning rate (default: 0.001)")
    model.add_argument("--seed", type=int, default=ModelSettings.seed,
                       help="deterministic training seed (default: 42)")

    data = parser.add_argument_group("dataset and training")
    data.add_argument("--dataset", default=DEFAULT_DATASET, metavar="REL_PATH",
                      help="relative dataset path hint (default: data/train.bin)")
    data.add_argument("--checkpoint", metavar="REL_PATH",
                      help="relative checkpoint path (default: out/<name>.ckpt)")
    data.add_argument("--train", dest="include_train", action="store_true",
                      default=True,
                      help="include a train block for templates that support it (default)")
    data.add_argument("--no-train", dest="include_train", action="store_false",
                      help="omit the train block from model.qms and qwan.toml")

    behavior = parser.add_argument_group("behavior")
    git_group = behavior.add_mutually_exclusive_group()
    git_group.add_argument("--git", dest="git", action="store_true", default=False,
                           help="run 'git init' in the new project directory")
    git_group.add_argument("--no-git", dest="git", action="store_false",
                           help="do not initialize a git repository (default)")
    behavior.add_argument("--force", action="store_true",
                          help="overwrite generated files in a non-empty directory")
    behavior.add_argument("--dry-run", action="store_true",
                          help="validate and show planned files without writing")
    behavior.add_argument("--non-interactive", action="store_true",
                          help="never launch the Textual wizard; use flags/defaults")
    behavior.add_argument("--wizard", action="store_true",
                          help="force the full-screen Textual wizard")


def add_command_parser(
    subparsers: "argparse._SubParsersAction[argparse.ArgumentParser]",
    command: str = "init",
) -> argparse.ArgumentParser:
    """Attach one ``init``/``new`` parser to a subparsers action."""
    if command == "new":
        help_text = "create a new QWAN project in a new directory"
        description = (
            "Scaffold a new QWAN project (model.qms, qwan.toml, docs, dataset "
            "hints, .gitignore). Interactive terminals launch a Textual wizard "
            "unless --non-interactive is given."
        )
        epilog = (
            "examples:\n"
            "  qwan new my-model --template language-model\n"
            "  qwan new my-clf --template classifier --num-classes 8\n"
            "  qwan new embedder --template embedding --dir ./projects/embedder\n"
            "  qwan new demo --non-interactive --dry-run --git\n"
        )
    else:
        help_text = "initialize a QWAN project in a directory"
        description = (
            "Initialize a QWAN project in the current directory, ./<name>, or "
            "--dir PATH. Interactive terminals launch a full-screen Textual "
            "wizard unless --non-interactive is given."
        )
        epilog = (
            "examples:\n"
            "  qwan init\n"
            "  qwan init my-model --template classifier\n"
            "  qwan init --name demo --dir ./demo --non-interactive --git\n"
            "  qwan init my-model --template blank --force --dry-run\n"
        )
    parser = subparsers.add_parser(
        command,
        help=help_text,
        description=description,
        epilog=epilog,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_common_arguments(parser, command)
    parser.set_defaults(func=run_from_namespace, init_command=command)
    return parser


def register(
    subparsers: "argparse._SubParsersAction[argparse.ArgumentParser]",
) -> dict[str, argparse.ArgumentParser]:
    """Register both ``init`` and ``new`` with an argparse subparsers action.

    This is the integration hook for ``qwan_cli.main``::

        sub = parser.add_subparsers(dest="command", required=True)
        commands_init.register(sub)

    Both parsers set ``func=run_from_namespace`` and ``init_command``; the
    dispatcher can call ``args.func(args)`` and use the returned exit code.
    """
    return {
        "init": add_command_parser(subparsers, "init"),
        "new": add_command_parser(subparsers, "new"),
    }


# Alias for integrators that prefer an explicit plural name.
register_commands = register


def build_parser(prog: str = "qwan") -> argparse.ArgumentParser:
    """Standalone parser for tests, embedding, and ``python -m`` use."""
    parser = argparse.ArgumentParser(
        prog=prog,
        description="QWAN project scaffolding commands.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    register(subparsers)
    return parser


def namespace_to_options(args: argparse.Namespace) -> InitOptions:
    """Convert parsed argparse values into :class:`InitOptions`."""
    command = getattr(args, "init_command", None) or getattr(args, "command", "init")
    if command not in ("init", "new"):
        command = "init"

    positional = getattr(args, "name", None)
    optional = getattr(args, "name_option", None)
    if positional and optional and positional != optional:
        raise ValidationError(
            [
                "conflicting project names supplied: "
                f"positional '{positional}' and --name '{optional}'"
            ]
        )
    name = optional or positional

    settings = ModelSettings(
        vocab_size=getattr(args, "vocab_size", ModelSettings.vocab_size),
        dim=getattr(args, "dim", ModelSettings.dim),
        layers=getattr(args, "layers", ModelSettings.layers),
        seq_len=getattr(args, "seq_len", ModelSettings.seq_len),
        num_classes=getattr(args, "num_classes", ModelSettings.num_classes),
        embedding_dim=getattr(args, "embedding_dim", ModelSettings.embedding_dim),
        feature_dim=getattr(args, "feature_dim", ModelSettings.feature_dim),
        hidden_dim=getattr(args, "hidden_dim", ModelSettings.hidden_dim),
        epochs=getattr(args, "epochs", ModelSettings.epochs),
        batch_size=getattr(args, "batch_size", ModelSettings.batch_size),
        learning_rate=getattr(args, "lr", ModelSettings.learning_rate),
        seed=getattr(args, "seed", ModelSettings.seed),
    )
    return InitOptions(
        name=name,
        directory=getattr(args, "directory", None),
        command=command,
        template=getattr(args, "template", "language-model"),
        model_name=getattr(args, "model_name", None),
        description=getattr(args, "description", None),
        dataset=getattr(args, "dataset", DEFAULT_DATASET),
        checkpoint=getattr(args, "checkpoint", None),
        include_train=bool(getattr(args, "include_train", True)),
        git=bool(getattr(args, "git", False)),
        force=bool(getattr(args, "force", False)),
        dry_run=bool(getattr(args, "dry_run", False)),
        non_interactive=bool(getattr(args, "non_interactive", False)),
        wizard=bool(getattr(args, "wizard", False)),
        settings=settings,
    )


def _get_console(stderr: bool = False) -> Optional[Any]:
    if not RICH_AVAILABLE:
        return None
    return Console(stderr=stderr, highlight=False, soft_wrap=True)


def _plain_lines(lines: Sequence[str], stderr: bool = False) -> None:
    stream = sys.stderr if stderr else sys.stdout
    for line in lines:
        print(line, file=stream)


def print_validation_errors(errors: Sequence[str], stderr: bool = True) -> None:
    console = _get_console(stderr=stderr)
    if console is not None:
        body = Text()
        for error in errors:
            body.append("  - ", style="bold red")
            body.append(str(error))
            body.append("\n")
        console.print(Panel(body, title="qwan init: validation failed", border_style="red"))
        return
    _plain_lines(
        ["qwan init: validation failed"] + [f"  - {e}" for e in errors],
        stderr=stderr,
    )


def _summary_table(result: InitResult) -> Any:
    project = result.project
    table = Table(title="Project summary", show_header=False, box=None)
    table.add_column("Field", style="bold cyan", no_wrap=True)
    table.add_column("Value")
    rows = [
        ("Project", project.name),
        ("Model", project.model_name),
        ("Template", f"{project.template} — {project.template_info.title}"),
        ("Directory", project.directory.as_posix()),
        ("Spec", project.spec_path),
        ("Compiled", project.compiled_path),
        ("Model description", project.description),
    ]
    if TEMPLATES[project.template].supports_train:
        if project.include_train:
            rows.extend(
                [
                    ("Dataset", project.dataset),
                    ("Checkpoint", project.checkpoint),
                    (
                        "Training",
                        "epochs={} batch_size={} lr={} seed={}".format(
                            project.settings.epochs,
                            project.settings.batch_size,
                            project.settings.learning_rate,
                            project.settings.seed,
                        ),
                    ),
                ]
            )
        else:
            rows.append(("Training", "train block omitted (--no-train)"))
    elif project.template == "blank":
        rows.append(("Feature width", str(project.settings.feature_dim)))
    else:
        rows.append(
            (
                "Dimensions",
                f"vocab_size={project.settings.vocab_size} "
                f"embedding_dim={project.settings.embedding_dim}",
            )
        )
    rows.append(("Git init", "yes" if project.git else "no"))
    rows.append(("Mode", "dry run" if result.dry_run else "write"))
    for key, value in rows:
        table.add_row(str(key), _escape(str(value)))
    return table


def print_plan(result: InitResult) -> None:
    console = _get_console()
    project = result.project
    if console is not None:
        console.print(
            Panel(
                f"[bold]{_escape('Dry run')}[/bold] for [cyan]{_escape(project.name)}[/cyan] "
                f"in [cyan]{_escape(project.directory.as_posix())}[/cyan] — no files written.",
                border_style="yellow",
            )
        )
        console.print(_summary_table(result))
        table = Table(title="Planned files", box=None)
        table.add_column("Action", style="bold yellow", no_wrap=True)
        table.add_column("Path", style="cyan")
        table.add_column("Bytes", justify="right")
        for planned in result.files:
            action = "overwrite" if planned.action == "overwrite" else "create"
            table.add_row(
                action,
                _escape(planned.path),
                str(len(planned.content.encode("utf-8"))),
            )
        console.print(table)
        if project.git:
            console.print(f"[yellow]git:[/yellow] {_escape(result.git_message)}")
        for warning in result.warnings:
            console.print(f"[yellow]warning:[/yellow] {_escape(warning)}")
        console.print(
            "[dim]Re-run without --dry-run to create the project.[/dim]"
        )
        return

    _plain_lines(
        [
            f"Dry run for {project.name} in {project.directory.as_posix()} (no files written)",
            f"  model: {project.model_name}",
            f"  template: {project.template}",
            f"  compiled: {project.compiled_path}",
            "Planned files:",
        ]
        + [
            f"  {planned.action:9s} {planned.path} ({len(planned.content.encode('utf-8'))} bytes)"
            for planned in result.files
        ]
        + ([f"git: {result.git_message}"] if project.git else [])
        + [f"warning: {w}" for w in result.warnings]
    )


def _next_commands(project: Any) -> list[str]:
    commands = [
        f"cd {project.display_directory}",
        f"qwan compile {project.spec_path} --out {project.compiled_path}",
    ]
    if project.include_train:
        commands.append(f"qwan train {project.spec_path} --dataset {project.dataset}")
    commands.append("qwan doctor")
    return commands


def print_success(result: InitResult) -> None:
    console = _get_console()
    project = result.project
    if result.dry_run:
        print_plan(result)
        return
    if console is not None:
        title = "Project created" if result.ok else "Project created with errors"
        style = "green" if result.ok else "red"
        console.print(
            Panel(
                f"[bold]{_escape(title)}[/bold]: [cyan]{_escape(project.name)}[/cyan] "
                f"in [cyan]{_escape(project.directory.as_posix())}[/cyan]",
                border_style=style,
            )
        )
        console.print(_summary_table(result))
        table = Table(title="Files", box=None)
        table.add_column("Action", style="bold", no_wrap=True)
        table.add_column("Path", style="cyan")
        for planned in result.files:
            table.add_row(planned.action, _escape(planned.path))
        console.print(table)
        if result.created_dirs:
            console.print(
                "[dim]Directories created:[/dim] " + _escape(", ".join(result.created_dirs))
            )
        if project.git:
            style_git = "green" if result.git_status in ("initialized", "already_initialized") else "red"
            console.print(
                f"[{style_git}]git:[/{style_git}] "
                f"{_escape(result.git_status)} — {_escape(result.git_message)}"
            )
        for warning in result.warnings:
            console.print(f"[yellow]warning:[/yellow] {_escape(warning)}")
        if result.errors:
            body = Text()
            for error in result.errors:
                body.append("  - ", style="bold red")
                body.append(str(error))
                body.append("\n")
            console.print(Panel(body, title="Errors", border_style="red"))
        commands = _next_commands(project)
        console.print(
            Panel(
                "\n".join(
                    f"{i}. {_escape(cmd)}" for i, cmd in enumerate(commands, 1)
                ),
                title="Next steps",
                border_style="cyan",
            )
        )
        return

    _plain_lines(
        [
            f"Project created: {project.name} in {project.directory.as_posix()}",
            f"  model: {project.model_name}",
            f"  template: {project.template}",
            f"  files: {', '.join(f'{f.action} {f.path}' for f in result.files)}",
            f"  git: {result.git_status} {result.git_message}".rstrip(),
            *[f"warning: {w}" for w in result.warnings],
            *[f"error: {e}" for e in result.errors],
            "Next steps:",
            *[f"  {cmd}" for cmd in _next_commands(project)],
        ]
    )


def print_cancelled() -> None:
    console = _get_console(stderr=True)
    if console is not None:
        console.print("[yellow]Project creation cancelled.[/yellow]")
    else:
        _plain_lines(["Project creation cancelled."], stderr=True)


def _should_launch_wizard(options: InitOptions) -> bool:
    if options.non_interactive:
        return False
    if options.wizard:
        return True
    if options.dry_run:
        return False
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False


def run_from_namespace(args: argparse.Namespace) -> int:
    """Entry point used by argparse ``func`` dispatch for init/new."""
    try:
        options = namespace_to_options(args)
    except ValidationError as exc:
        print_validation_errors(exc.errors)
        return EXIT_USAGE

    if options.wizard and options.non_interactive:
        print_validation_errors(["--wizard and --non-interactive cannot be combined"])
        return EXIT_USAGE

    if _should_launch_wizard(options):
        try:
            from .wizard import run_wizard
        except ImportError as exc:
            print_validation_errors(
                [
                    "the Textual wizard is unavailable "
                    f"({exc}); install textual or re-run with --non-interactive"
                ]
            )
            return EXIT_USAGE
        try:
            result = run_wizard(options)
        except Exception as exc:  # Textual raises several UI errors on bad terminals
            print_validation_errors([f"wizard failed to start: {exc}"])
            return EXIT_FAILURE
        if result is None:
            print_cancelled()
            return EXIT_CANCELLED
        print_success(result)
        return result.exit_code

    try:
        result = execute_init(options)
    except ValidationError as exc:
        print_validation_errors(exc.errors)
        return EXIT_USAGE
    except Exception as exc:  # keep the CLI contract: one diagnostic block, no traceback
        print_validation_errors([f"unexpected error: {exc}"])
        return EXIT_FAILURE

    print_success(result)
    if result.dry_run:
        return EXIT_OK if result.ok else EXIT_FAILURE
    return result.exit_code


def main(argv: Optional[Sequence[str]] = None, prog: str = "qwan") -> int:
    parser = build_parser(prog=prog)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_USAGE
    handler = getattr(args, "func", None)
    if handler is None:
        parser.print_help()
        return EXIT_USAGE
    return int(handler(args))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
