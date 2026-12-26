"""Built-in QWAN CLI command help catalog.

The catalog provides sensible default help metadata for every planned product
command.  Command modules own the authoritative runtime argument parsers; they
can register a richer :class:`~shell.help.model.CommandSpec` with
``registry.register_command(spec, replace=True)`` (or through
``register_plugin``) to override a built-in entry without losing the rest of
the overview.

Everything here is declarative data and pure Python; no command module is
imported and no runtime artifact is touched.
"""

from __future__ import annotations

from typing import Tuple

from .model import CommandSpec, FlagSpec, argument, example, flag

__all__ = ["GLOBAL_FLAGS", "builtin_commands", "global_flags"]


GLOBAL_FLAGS: Tuple[FlagSpec, ...] = (
    flag(
        "-h",
        "--help",
        description="Show shell help. With no target print the overview; "
        "with a command or topic print its page.",
        value_type="bool",
    ),
    flag(
        "--version",
        description="Print version and build information.",
        value_type="bool",
    ),
    flag(
        "--no-color",
        description="Disable ANSI colors and styling.",
        value_type="bool",
        env="NO_COLOR",
    ),
    flag(
        "--plain",
        description="Emit plain text without Rich panels.",
        value_type="bool",
    ),
    flag(
        "--config",
        value_type="path",
        value_name="PATH",
        env="QWAN_CONFIG",
        description="Use an explicit configuration file instead of discovery.",
    ),
    flag(
        "-v",
        "--verbose",
        description="Increase diagnostic verbosity (repeatable).",
        value_type="int",
        repeatable=True,
    ),
)


def global_flags() -> Tuple[FlagSpec, ...]:
    """Return the global option definitions."""
    return GLOBAL_FLAGS


def builtin_commands() -> Tuple[CommandSpec, ...]:
    """Return all built-in command specifications in presentation order."""

    commands = (
        CommandSpec(
            name="init",
            aliases=("new",),
            group="Getting Started",
            summary="Scaffold a local workspace, config, and starter model layout.",
            description=(
                "Create a self-contained QWAN project with a declarative `.qms` "
                "model spec, starter dataset layout, configuration, and optional "
                "git metadata. Run it without a name to target the current "
                "directory, or with a name to create `./<name>`."
            ),
            arguments=(
                argument(
                    "project",
                    required=False,
                    value_name="NAME",
                    description="Project name; creates ./<name> unless --dir is given.",
                ),
            ),
            flags=(
                flag(
                    "-t",
                    "--template",
                    value_type="choice",
                    choices=("language-model", "classifier", "embedding", "blank"),
                    default="language-model",
                    env="QWAN_TEMPLATE",
                    description="Project template to scaffold.",
                ),
                flag(
                    "-d",
                    "--dir",
                    "--directory",
                    value_type="path",
                    value_name="PATH",
                    description="Target directory (default: ./<name> or the current directory).",
                ),
                flag(
                    "--model-name",
                    value_type="str",
                    value_name="IDENT",
                    description="Model identifier written into the .qms spec.",
                ),
                flag(
                    "--description",
                    value_type="str",
                    value_name="TEXT",
                    description="Short project description written into metadata and docs.",
                ),
                flag(
                    "--force",
                    description="Overwrite existing generated files.",
                    value_type="bool",
                ),
                flag(
                    "--dry-run",
                    description="Print the planned files without writing them.",
                    value_type="bool",
                ),
                flag(
                    "--non-interactive",
                    description="Never prompt; fail if required input is missing.",
                    value_type="bool",
                ),
                flag(
                    "--wizard",
                    description="Launch the interactive Textual setup wizard.",
                    value_type="bool",
                ),
            ),
            examples=(
                example("qwan init", "Create a project in the current directory."),
                example(
                    "qwan init demo -t language-model",
                    "Create ./demo from the language-model template.",
                ),
                example("qwan init --wizard", "Guided interactive setup."),
            ),
            related=("compile", "doctor", "config"),
            tips=(
                "Run `qwan doctor` after scaffolding to check the local environment.",
                "Use --dry-run to preview generated files without touching disk.",
            ),
            see_also=("model-spec", "configuration"),
            order=10,
        ),
        CommandSpec(
            name="compile",
            group="Build & Train",
            summary="Compile a declarative `.qms` model into a qbin v2 bank.",
            description=(
                "Run the declarative compiler frontend, neural IR passes, and "
                "qbin v2 backend to produce a single portable model bank. The "
                "compiler is local and deterministic for a given spec, dataset, "
                "and toolchain."
            ),
            arguments=(
                argument(
                    "spec",
                    value_type="path",
                    value_name="SPEC",
                    description="Path to the declarative .qms model specification.",
                ),
            ),
            flags=(
                flag(
                    "-o",
                    "--out",
                    "--output",
                    value_type="path",
                    value_name="PATH",
                    default="model.qbin",
                    env="QWAN_OUTPUT",
                    description="Output qbin path.",
                ),
                flag(
                    "--transport",
                    value_type="str",
                    value_name="MODE",
                    default="local",
                    env="QWAN_COMPILE_TRANSPORT",
                    description="Compiler transport mode (local command or bridge).",
                ),
                flag(
                    "--jobs",
                    "-j",
                    value_type="int",
                    value_name="N",
                    env="QWAN_JOBS",
                    description="Maximum parallel compiler workers.",
                ),
                flag(
                    "--watch",
                    description="Recompile when the spec or referenced inputs change.",
                    value_type="bool",
                ),
                flag(
                    "--tui",
                    description="Open the compile progress view in the Textual UI.",
                    value_type="bool",
                ),
                flag(
                    "--json",
                    description="Emit a machine-readable JSON result.",
                    value_type="bool",
                ),
            ),
            examples=(
                example(
                    "qwan compile model.qms --out model.qbin",
                    "Compile a model spec into model.qbin.",
                ),
                example(
                    "qwan compile model.qms -o build/demo.qbin --jobs 4",
                    "Compile with parallel workers into a build directory.",
                ),
                example(
                    "qwan compile model.qms --watch",
                    "Rebuild continuously while editing the spec.",
                ),
            ),
            related=("train", "inspect model", "doctor"),
            tips=(
                "Inspect the result with `qwan inspect model model.qbin`.",
                "Keep model.qbin local: the bank is self-contained and needs no network runtime.",
            ),
            see_also=("qbin", "model-spec"),
            order=20,
        ),
        CommandSpec(
            name="train",
            group="Build & Train",
            summary="Run the local training loop and emit checkpoints or model data.",
            description=(
                "Train parameters locally against an in-repo dataset and emit "
                "checkpoints plus model data for compilation into qbin v2. By "
                "default this runs the non-TUI loop; pass --tui for the "
                "interactive Textual dashboard."
            ),
            arguments=(
                argument(
                    "config",
                    required=False,
                    value_type="path",
                    value_name="CONFIG",
                    description="Optional training or model specification path.",
                ),
            ),
            flags=(
                flag(
                    "--spec",
                    value_type="path",
                    value_name="PATH",
                    description="Model spec (.qms) or model config path.",
                ),
                flag(
                    "--dataset",
                    value_type="path",
                    value_name="PATH",
                    description="Training dataset file or directory.",
                ),
                flag(
                    "--epochs",
                    value_type="int",
                    value_name="N",
                    description="Number of training epochs.",
                ),
                flag(
                    "--batch-size",
                    value_type="int",
                    value_name="N",
                    description="Micro-batch size.",
                ),
                flag(
                    "--lr",
                    value_type="float",
                    value_name="RATE",
                    description="Base learning rate.",
                ),
                flag(
                    "--seed",
                    value_type="int",
                    value_name="N",
                    default=0,
                    description="Deterministic training seed.",
                ),
                flag(
                    "--checkpoint-dir",
                    value_type="path",
                    value_name="DIR",
                    description="Checkpoint and history directory.",
                ),
                flag(
                    "--resume",
                    value_type="path",
                    value_name="PATH",
                    description="Resume from a checkpoint path.",
                ),
                flag(
                    "--config",
                    value_type="path",
                    value_name="PATH",
                    description="Path to qwan.toml (default: auto-discover upward).",
                ),
                flag(
                    "--no-tui",
                    description="Disable the Textual training dashboard.",
                    value_type="bool",
                ),
                flag(
                    "--tui",
                    description="Launch the interactive Textual training dashboard.",
                    value_type="bool",
                ),
                flag(
                    "--live",
                    description="Use the one-shot Rich live dashboard.",
                    value_type="bool",
                ),
                flag(
                    "--dry-run",
                    description="Validate config and print the launch plan without running.",
                    value_type="bool",
                ),
                flag(
                    "--json",
                    description="Emit one machine-readable JSON result on stdout.",
                    value_type="bool",
                ),
            ),
            examples=(
                example("qwan train qwan.toml", "Train from a project config."),
                example(
                    "qwan train qwan.toml --tui",
                    "Monitor training in the interactive dashboard.",
                ),
                example(
                    "qwan train --spec model.qms --dataset data/train.bin --epochs 3",
                    "Train with explicit inputs.",
                ),
            ),
            related=("compile", "studio train", "inspect model"),
            tips=(
                "Use --dry-run first to verify configuration resolution.",
                "Trained output is consumed by `qwan compile` to build the final bank.",
            ),
            see_also=("training", "configuration", "runtime"),
            order=30,
        ),
        CommandSpec(
            name="chat",
            group="Inspect & Query",
            summary="Start a local query/chat session against a compiled bank.",
            description=(
                "Open an interactive local session backed by a compiled qbin "
                "bank. The session supports slash commands such as /help, "
                "/model, /sessions and /export. Pass a prompt for a one-shot "
                "answer, or omit it for the REPL."
            ),
            arguments=(
                argument(
                    "prompt",
                    required=False,
                    nargs="*",
                    value_name="PROMPT",
                    description="Prompt text for a one-shot query; reads stdin when omitted.",
                ),
            ),
            flags=(
                flag(
                    "-m",
                    "--model",
                    value_type="path",
                    value_name="PATH",
                    env="QWAN_MODEL",
                    description="Compiled qbin model bank to query.",
                ),
                flag(
                    "--system",
                    value_type="str",
                    value_name="TEXT",
                    description="System instruction for the session.",
                ),
                flag(
                    "--temperature",
                    value_type="float",
                    value_name="F",
                    default=0.7,
                    description="Sampling temperature where supported.",
                ),
                flag(
                    "--max-tokens",
                    value_type="int",
                    value_name="N",
                    description="Maximum response length in tokens.",
                ),
                flag(
                    "--no-save",
                    description="Do not persist sessions or history.",
                    value_type="bool",
                ),
                flag(
                    "--export",
                    value_type="path",
                    value_name="PATH",
                    description="Export the transcript (.md or .json) on exit.",
                ),
                flag(
                    "--textual",
                    description="Prefer the Textual UI when available.",
                    value_type="bool",
                ),
                flag(
                    "--json",
                    description="Emit a machine-readable JSON event stream.",
                    value_type="bool",
                ),
            ),
            examples=(
                example("qwan chat --model model.qbin", "Open a local session."),
                example(
                    "qwan chat --model model.qbin 'summarize the bank'",
                    "Run one query and exit.",
                ),
                example(
                    "qwan chat --model model.qbin --export transcript.md",
                    "Save the transcript when exiting.",
                ),
            ),
            related=("serve", "inspect model", "bench"),
            tips=(
                "Type /help inside the session to list slash commands.",
                "Use --no-save for ephemeral scripts or shared terminals.",
            ),
            see_also=("runtime", "keyboard"),
            order=40,
        ),
        CommandSpec(
            name="inspect",
            group="Inspect & Query",
            summary="Summarize an artifact from the outside in.",
            description=(
                "High-level artifact inspection entry point. Use the focused "
                "subcommands to inspect tensors or model metadata, or run this "
                "form for a compact summary."
            ),
            arguments=(
                argument(
                    "path",
                    required=False,
                    value_type="path",
                    value_name="PATH",
                    description="Artifact to summarize (for example a .qbin bank).",
                ),
            ),
            flags=(
                flag(
                    "--json",
                    description="Emit inspection results as JSON.",
                    value_type="bool",
                ),
                flag(
                    "--plain",
                    description="Emit plain text instead of Rich panels.",
                    value_type="bool",
                ),
            ),
            examples=(
                example("qwan inspect model.qbin", "Print a compact artifact summary."),
                example("qwan inspect tensors model.qbin", "List tensors and shapes."),
                example("qwan inspect model model.qbin --graph", "Show model graph info."),
            ),
            related=("inspect tensors", "inspect model", "doctor"),
            tips=(
                "Use the explicit subcommands for detailed tensor or model views.",
                "Add --json when piping into another local tool.",
            ),
            see_also=("qbin",),
            order=50,
        ),
        CommandSpec(
            name="inspect tensors",
            group="Inspect & Query",
            summary="Inspect tensor names, shapes, dtypes, and quantization metadata.",
            description=(
                "Read a qbin v2 bank and report tensor descriptors, shapes, "
                "data types, layouts, quantization parameters, and byte sizes "
                "without loading the full runtime."
            ),
            arguments=(
                argument(
                    "path",
                    value_type="path",
                    value_name="PATH",
                    description="Path to the qbin model bank.",
                ),
            ),
            flags=(
                flag(
                    "--filter",
                    value_type="str",
                    value_name="PATTERN",
                    description="Only show tensor names matching this substring or glob.",
                ),
                flag(
                    "--limit",
                    value_type="int",
                    value_name="N",
                    description="Maximum number of tensors to display.",
                ),
                flag(
                    "--json",
                    description="Emit tensor descriptors as JSON.",
                    value_type="bool",
                ),
            ),
            examples=(
                example("qwan inspect tensors model.qbin", "List all tensors."),
                example(
                    "qwan inspect tensors model.qbin --filter attention --json",
                    "Filter tensors and emit JSON.",
                ),
            ),
            related=("inspect model", "compile", "pack"),
            tips=(
                "--filter matches against tensor names, so `attn` or `embed` narrows large banks quickly.",
            ),
            see_also=("qbin", "model-spec"),
            order=51,
        ),
        CommandSpec(
            name="inspect model",
            group="Inspect & Query",
            summary="Inspect metadata, tokenizer fingerprint, graph, and index.",
            description=(
                "Inspect the model-level sections of a qbin v2 bank: header "
                "metadata, tokenizer fingerprint, graph structure, retrieval "
                "index summary, checksums, and schema validity."
            ),
            arguments=(
                argument(
                    "path",
                    value_type="path",
                    value_name="PATH",
                    description="Path to the qbin model bank.",
                ),
            ),
            flags=(
                flag(
                    "--graph",
                    description="Include a summary of graph nodes and edges.",
                    value_type="bool",
                ),
                flag(
                    "--verify",
                    description="Verify section checksums and container integrity.",
                    value_type="bool",
                ),
                flag(
                    "--json",
                    description="Emit model information as JSON.",
                    value_type="bool",
                ),
            ),
            examples=(
                example("qwan inspect model model.qbin", "Show model metadata."),
                example(
                    "qwan inspect model model.qbin --graph --verify",
                    "Verify the bank and show graph details.",
                ),
            ),
            related=("inspect tensors", "compile", "doctor"),
            tips=(
                "Run with --verify after copying or transferring a bank to catch truncated files.",
            ),
            see_also=("qbin", "tokenizer"),
            order=52,
        ),
        CommandSpec(
            name="doctor",
            group="Getting Started",
            summary="Diagnose environment, toolchain, config, and artifact problems.",
            description=(
                "Run local diagnostic checks for the QWAN CLI installation, "
                "toolchain availability, configuration resolution, and model "
                "artifact health. Exit status and JSON output are suitable for "
                "scripts and CI smoke checks."
            ),
            flags=(
                flag(
                    "--fix",
                    description="Apply safe automatic fixes for repairable issues.",
                    value_type="bool",
                ),
                flag(
                    "--strict",
                    description="Treat warnings as failures.",
                    value_type="bool",
                ),
                flag(
                    "--verbose",
                    "-v",
                    description="Include detailed diagnostic context.",
                    value_type="bool",
                ),
                flag(
                    "--json",
                    description="Emit the diagnostic report as JSON.",
                    value_type="bool",
                ),
                flag(
                    "--config",
                    value_type="path",
                    value_name="PATH",
                    description="Check an explicit configuration file.",
                ),
            ),
            examples=(
                example("qwan doctor", "Run all standard diagnostics."),
                example("qwan doctor --json", "Capture a machine-readable report."),
                example("qwan doctor --fix", "Attempt safe repairs."),
            ),
            related=("init", "inspect model", "config"),
            tips=(
                "Start with `qwan doctor` when a command reports a configuration or toolchain error.",
                "Review --fix actions before running; model data is never modified silently.",
            ),
            see_also=("configuration", "troubleshooting", "exit-codes"),
            order=15,
        ),
        CommandSpec(
            name="install",
            group="Models & Packages",
            summary="Register or install local CLI assets and entry points.",
            description=(
                "Install local CLI assets, shell completions, and entry points "
                "for the selected scope. Installation is local and does not "
                "modify user model data."
            ),
            arguments=(
                argument(
                    "target",
                    required=False,
                    value_type="path",
                    value_name="TARGET",
                    description="Optional local asset, wheel, or package path.",
                ),
            ),
            flags=(
                flag(
                    "--scope",
                    value_type="choice",
                    choices=("user", "system", "project"),
                    default="user",
                    description="Installation scope.",
                ),
                flag(
                    "--force",
                    description="Overwrite existing installed assets.",
                    value_type="bool",
                ),
                flag(
                    "--dry-run",
                    description="Print the install plan without writing files.",
                    value_type="bool",
                ),
                flag(
                    "--json",
                    description="Emit a machine-readable result.",
                    value_type="bool",
                ),
            ),
            examples=(
                example("qwan install --scope user", "Install for the current user."),
                example(
                    "qwan install ./dist/qwan-2.0.0-py3-none-any.whl",
                    "Install from a local wheel.",
                ),
            ),
            related=("update", "uninstall", "completions"),
            tips=(
                "Use --dry-run to inspect paths before installing.",
                "Uninstall with `qwan uninstall` to remove assets without deleting model banks.",
            ),
            see_also=("configuration", "completions"),
            order=60,
        ),
        CommandSpec(
            name="update",
            group="Models & Packages",
            summary="Update a local installation through the documented local path.",
            description=(
                "Check for or apply an update to the local QWAN installation "
                "using the configured local or packaged source. No background "
                "or hosted model service is involved."
            ),
            flags=(
                flag(
                    "--check",
                    description="Report whether an update is available without installing it.",
                    value_type="bool",
                ),
                flag(
                    "-y",
                    "--yes",
                    description="Accept prompts non-interactively.",
                    value_type="bool",
                ),
                flag(
                    "--dry-run",
                    description="Show the planned update steps without applying them.",
                    value_type="bool",
                ),
                flag(
                    "--json",
                    description="Emit update status as JSON.",
                    value_type="bool",
                ),
            ),
            examples=(
                example("qwan update --check", "Check for an available update."),
                example("qwan update --yes", "Apply the update without prompting."),
            ),
            related=("install", "uninstall", "doctor"),
            tips=("Run --check first in scripts and review the plan.",),
            see_also=("configuration", "troubleshooting"),
            order=61,
        ),
        CommandSpec(
            name="uninstall",
            group="Models & Packages",
            summary="Remove installed assets without touching user model data.",
            description=(
                "Remove CLI installations, completions, and managed assets for "
                "the selected scope. User model banks, datasets, and project "
                "files are preserved unless explicitly requested."
            ),
            flags=(
                flag(
                    "--scope",
                    value_type="choice",
                    choices=("user", "system", "project"),
                    default="user",
                    description="Uninstall scope.",
                ),
                flag(
                    "--purge",
                    description="Also remove managed configuration and caches.",
                    value_type="bool",
                ),
                flag(
                    "-y",
                    "--yes",
                    description="Accept prompts non-interactively.",
                    value_type="bool",
                ),
                flag(
                    "--dry-run",
                    description="Print what would be removed.",
                    value_type="bool",
                ),
            ),
            examples=(
                example("qwan uninstall --dry-run", "Preview removed paths."),
                example("qwan uninstall --scope user --yes", "Remove user-scope assets."),
            ),
            related=("install", "update", "doctor"),
            tips=(
                "Model banks under your workspace are not removed; back up configs if you use --purge.",
            ),
            see_also=("configuration", "troubleshooting"),
            order=62,
        ),
        CommandSpec(
            name="serve",
            group="Runtime & Studio",
            summary="Start the local runtime/bridge service for local apps and studio.",
            description=(
                "Expose the local qbin runtime through a local bridge (HTTP or "
                "stdio) for the CLI studio and local applications. The service "
                "is local-only by default and does not contact hosted services."
            ),
            arguments=(
                argument(
                    "model",
                    required=False,
                    value_type="path",
                    value_name="MODEL",
                    description="Compiled qbin model bank to serve.",
                ),
            ),
            flags=(
                flag(
                    "-m",
                    "--model",
                    value_type="path",
                    value_name="PATH",
                    env="QWAN_MODEL",
                    description="Compiled qbin model bank path.",
                ),
                flag(
                    "--host",
                    value_type="str",
                    value_name="HOST",
                    default="127.0.0.1",
                    env="QWAN_HOST",
                    description="Loopback interface to bind.",
                ),
                flag(
                    "--port",
                    value_type="int",
                    value_name="PORT",
                    default=8080,
                    env="QWAN_PORT",
                    description="TCP port for the local bridge.",
                ),
                flag(
                    "--read-only",
                    description="Reject requests that would mutate server state.",
                    value_type="bool",
                ),
            ),
            examples=(
                example("qwan serve --model model.qbin", "Serve on 127.0.0.1:8080."),
                example(
                    "qwan serve model.qbin --port 8090",
                    "Serve on a custom local port.",
                ),
            ),
            related=("studio", "chat", "bench"),
            tips=(
                "Keep the default loopback host unless a trusted local container network requires otherwise.",
            ),
            see_also=("runtime", "configuration"),
            order=70,
        ),
        CommandSpec(
            name="bench",
            group="Inspect & Query",
            summary="Run local benchmarks and report only measured results.",
            description=(
                "Measure local runtime behavior for a compiled model bank. "
                "Results are reported for the machine and inputs actually "
                "measured; no synthetic or vendor comparison numbers are added."
            ),
            arguments=(
                argument(
                    "model",
                    required=False,
                    value_type="path",
                    value_name="MODEL",
                    description="Compiled qbin bank to benchmark.",
                ),
            ),
            flags=(
                flag(
                    "--suite",
                    value_type="choice",
                    choices=("quick", "standard", "full"),
                    default="quick",
                    description="Benchmark suite profile.",
                ),
                flag(
                    "--iterations",
                    value_type="int",
                    value_name="N",
                    default=100,
                    description="Measured iterations per case.",
                ),
                flag(
                    "--warmup",
                    value_type="int",
                    value_name="N",
                    default=10,
                    description="Warmup iterations excluded from statistics.",
                ),
                flag(
                    "-o",
                    "--out",
                    value_type="path",
                    value_name="PATH",
                    description="Write measured results to a path.",
                ),
                flag(
                    "--json",
                    description="Emit benchmark results as JSON.",
                    value_type="bool",
                ),
            ),
            examples=(
                example("qwan bench model.qbin", "Run the quick suite."),
                example(
                    "qwan bench model.qbin --suite standard --iterations 200 --json",
                    "Run a longer measured benchmark with JSON output.",
                ),
            ),
            related=("inspect model", "doctor", "serve"),
            tips=(
                "Close other heavy processes before benchmarking; results are local measurements.",
                "Use --warmup to exclude cache-cold first runs.",
            ),
            see_also=("runtime",),
            order=55,
        ),
        CommandSpec(
            name="config",
            group="Configuration",
            summary="Read and write local CLI configuration.",
            description=(
                "Inspect or modify configuration keys using layered discovery: "
                "environment, project file, user file, system file, and schema "
                "defaults. Values can be read, set, unset, edited, or listed as "
                "a layered view."
            ),
            arguments=(
                argument(
                    "action",
                    required=False,
                    value_name="ACTION",
                    description="Config action such as get, set, unset, list, edit, or path.",
                ),
                argument(
                    "key",
                    required=False,
                    value_name="KEY",
                    description="Dotted configuration key.",
                ),
                argument(
                    "value",
                    required=False,
                    value_name="VALUE",
                    description="Value to write for set.",
                ),
            ),
            flags=(
                flag(
                    "--scope",
                    value_type="choice",
                    choices=("project", "user", "system"),
                    default="user",
                    description="File layer written by set/unset/edit.",
                ),
                flag(
                    "--file",
                    value_type="path",
                    value_name="PATH",
                    description="Explicit configuration file path.",
                ),
                flag(
                    "--json",
                    description="Emit configuration data as JSON.",
                    value_type="bool",
                ),
                flag(
                    "--edit",
                    description="Open the configuration file in the configured editor.",
                    value_type="bool",
                ),
            ),
            examples=(
                example("qwan config list", "List effective configuration values."),
                example("qwan config get compile.jobs", "Read one key."),
                example(
                    "qwan config set compile.jobs 4 --scope project",
                    "Write a project-scoped value.",
                ),
                example("qwan config path", "Print discovered configuration paths."),
            ),
            related=("init", "doctor", "models"),
            tips=(
                "Precedence is environment > project > user > system > defaults.",
                "Use --scope project to keep team settings inside the repository.",
            ),
            see_also=("configuration", "environment"),
            order=80,
        ),
        CommandSpec(
            name="models",
            group="Models & Packages",
            summary="Inventory and manage locally available model banks.",
            description=(
                "List, inspect, import, export, tag, or remove locally managed "
                "model banks in the model registry. Operations are filesystem "
                "local and respect the configured models root."
            ),
            arguments=(
                argument(
                    "action",
                    required=False,
                    value_name="ACTION",
                    description="Registry action such as list, info, import, export, tag, or remove.",
                ),
                argument(
                    "model_id",
                    required=False,
                    value_name="ID",
                    description="Model identifier for targeted operations.",
                ),
            ),
            flags=(
                flag(
                    "--root",
                    value_type="path",
                    value_name="DIR",
                    env="QWAN_MODELS_DIR",
                    description="Override the local models registry root.",
                ),
                flag(
                    "--json",
                    description="Emit registry output as JSON.",
                    value_type="bool",
                ),
                flag(
                    "--columns",
                    value_type="str",
                    value_name="LIST",
                    description="Comma-separated columns for tabular listing.",
                ),
            ),
            examples=(
                example("qwan models list", "List locally managed model banks."),
                example("qwan models info demo", "Show registry metadata for a model."),
                example("qwan models list --json", "Machine-readable model inventory."),
            ),
            related=("inspect model", "pack", "install"),
            tips=(
                "Use --root for an isolated registry when testing local artifacts.",
            ),
            see_also=("qbin", "configuration"),
            order=63,
        ),
        CommandSpec(
            name="pack",
            group="Models & Packages",
            summary="Package a bank and related artifacts for transfer or release.",
            description=(
                "Bundle a compiled qbin bank and optional manifest into a "
                "portable archive or directory with checksums. Packaging is "
                "deterministic and works entirely with local artifacts."
            ),
            arguments=(
                argument(
                    "model",
                    value_type="path",
                    value_name="MODEL",
                    description="qbin model bank or artifact directory to package.",
                ),
            ),
            flags=(
                flag(
                    "-o",
                    "--out",
                    value_type="path",
                    value_name="PATH",
                    description="Output archive or directory path.",
                ),
                flag(
                    "--format",
                    value_type="choice",
                    choices=("archive", "directory"),
                    default="archive",
                    description="Output package format.",
                ),
                flag(
                    "--compression",
                    value_type="choice",
                    choices=("store", "deflate"),
                    default="deflate",
                    description="Compression strategy for archives.",
                ),
                flag(
                    "--json",
                    description="Emit package metadata as JSON.",
                    value_type="bool",
                ),
            ),
            examples=(
                example(
                    "qwan pack model.qbin --out demo.qwanpack",
                    "Create a portable model package.",
                ),
                example(
                    "qwan pack model.qbin --format directory --out dist/demo",
                    "Create an unpacked package directory with manifest.",
                ),
            ),
            related=("inspect model", "models", "install"),
            tips=(
                "Verify packaged artifacts with `qwan inspect model --verify` after extraction.",
            ),
            see_also=("qbin",),
            order=64,
        ),
        CommandSpec(
            name="studio",
            group="Runtime & Studio",
            summary="Open the CLI studio workbench.",
            description=(
                "Launch the local Textual studio workbench for exploring model "
                "graphs, tensors, training runs, and preferences. When Textual "
                "is unavailable or output is not interactive, a plain overview "
                "is printed instead."
            ),
            flags=(
                flag(
                    "--model",
                    "-m",
                    value_type="path",
                    value_name="PATH",
                    env="QWAN_MODEL",
                    description="Model bank to open on launch.",
                ),
                flag(
                    "--theme",
                    value_type="choice",
                    choices=("dark", "light", "system"),
                    default="system",
                    description="Studio theme preference.",
                ),
                flag(
                    "--no-tui",
                    description="Print the plain studio overview instead of launching Textual.",
                    value_type="bool",
                ),
            ),
            examples=(
                example("qwan studio", "Open the workbench."),
                example("qwan studio --model model.qbin", "Open with a model loaded."),
                example("qwan studio graph model.qbin", "Jump to the graph view."),
            ),
            related=("studio graph", "studio explorer", "studio train", "studio settings"),
            tips=(
                "Use --no-tui in scripts or terminals without interactive TUI support.",
            ),
            see_also=("keyboard", "themes"),
            order=71,
        ),
        CommandSpec(
            name="studio graph",
            group="Runtime & Studio",
            summary="View the executable graph and tensor relationships.",
            description=(
                "Open or export the graph view for a compiled bank, showing "
                "graph nodes, tensor wiring, and operator attributes."
            ),
            arguments=(
                argument(
                    "model",
                    required=False,
                    value_type="path",
                    value_name="MODEL",
                    description="Compiled qbin model bank to view.",
                ),
            ),
            flags=(
                flag(
                    "--json",
                    description="Emit graph structure as JSON.",
                    value_type="bool",
                ),
                flag(
                    "-o",
                    "--export",
                    value_type="path",
                    value_name="PATH",
                    description="Export the graph summary to a file.",
                ),
            ),
            examples=(
                example("qwan studio graph model.qbin", "Open the graph view."),
                example(
                    "qwan studio graph model.qbin --json",
                    "Print graph structure for inspection.",
                ),
            ),
            related=("studio", "inspect model", "studio explorer"),
            tips=("Use `qwan inspect model model.qbin --graph` for a quick textual summary.",),
            see_also=("qbin", "keyboard"),
            order=72,
        ),
        CommandSpec(
            name="studio explorer",
            group="Runtime & Studio",
            summary="Explore model, tokenizer, index, and artifact structure.",
            description=(
                "Browse qbin sections, tokenizer data, index metadata, and "
                "tensor groups in an interactive explorer or plain fallback."
            ),
            arguments=(
                argument(
                    "model",
                    required=False,
                    value_type="path",
                    value_name="MODEL",
                    description="Compiled qbin model bank to explore.",
                ),
            ),
            flags=(
                flag(
                    "--json",
                    description="Emit explorer snapshot as JSON.",
                    value_type="bool",
                ),
            ),
            examples=(
                example("qwan studio explorer model.qbin", "Open the explorer."),
            ),
            related=("studio", "inspect model", "inspect tensors"),
            tips=("The explorer is read-only; use inspect or pack commands for exports.",),
            see_also=("qbin", "tokenizer", "keyboard"),
            order=73,
        ),
        CommandSpec(
            name="studio train",
            group="Runtime & Studio",
            summary="Inspect and control local training from the studio.",
            description=(
                "View training checkpoints, live metrics, and run controls in "
                "the studio workbench while the local training loop runs."
            ),
            flags=(
                flag(
                    "--model",
                    "-m",
                    value_type="path",
                    value_name="PATH",
                    description="Model bank or training config to attach.",
                ),
                flag(
                    "--config",
                    value_type="path",
                    value_name="PATH",
                    description="Training config path.",
                ),
                flag(
                    "--json",
                    description="Emit the training snapshot as JSON.",
                    value_type="bool",
                ),
            ),
            examples=(
                example("qwan studio train", "Open the training dashboard."),
                example(
                    "qwan studio train --config qwan.toml",
                    "Attach the dashboard to a project config.",
                ),
            ),
            related=("studio", "train", "studio settings"),
            tips=("The non-TUI training dashboard is available via `qwan train --tui`.",),
            see_also=("training", "configuration"),
            order=74,
        ),
        CommandSpec(
            name="studio settings",
            group="Runtime & Studio",
            summary="Manage studio and CLI preferences and themes.",
            description=(
                "View or update studio preferences such as theme, motion "
                "reduction, and layout options for the current scope."
            ),
            flags=(
                flag(
                    "--scope",
                    value_type="choice",
                    choices=("project", "user", "system"),
                    default="user",
                    description="Settings scope to view or update.",
                ),
                flag(
                    "--json",
                    description="Emit settings as JSON.",
                    value_type="bool",
                ),
                flag(
                    "--reset",
                    description="Reset studio preferences for the selected scope.",
                    value_type="bool",
                ),
            ),
            examples=(
                example("qwan studio settings", "Open settings."),
                example("qwan studio settings --json", "Print effective settings."),
            ),
            related=("studio", "config", "studio graph"),
            tips=("Use `qwan config set` for non-studio CLI keys.",),
            see_also=("themes", "configuration", "keyboard"),
            order=75,
        ),
        CommandSpec(
            name="help",
            group="Getting Started",
            summary="Read shell help, topics, and per-command guidance.",
            description=(
                "With no target, print the command and topic overview. With a "
                "command name or topic name, print its full help page. Help "
                "pages can also be exported as Markdown, HTML, or roff man "
                "pages for documentation and packaging."
            ),
            arguments=(
                argument(
                    "target",
                    required=False,
                    value_name="TARGET",
                    description="Command or topic to explain; omit for the overview.",
                ),
            ),
            flags=(
                flag(
                    "--all",
                    description="Include every command and topic in the overview.",
                    value_type="bool",
                ),
                flag(
                    "--topics",
                    description="List available help topics.",
                    value_type="bool",
                ),
                flag(
                    "--format",
                    value_type="choice",
                    choices=("rich", "plain", "markdown", "html", "roff"),
                    default="rich",
                    env="QWAN_HELP_FORMAT",
                    description="Output format for the rendered help page.",
                ),
                flag(
                    "--width",
                    value_type="int",
                    value_name="N",
                    default=88,
                    env="COLUMNS",
                    description="Wrap output to this many columns.",
                ),
                flag(
                    "--no-color",
                    description="Disable ANSI colors and styling.",
                    value_type="bool",
                    env="NO_COLOR",
                ),
            ),
            examples=(
                example("qwan help", "Show the overview."),
                example("qwan help compile", "Show help for the compile command."),
                example("qwan help qbin", "Show the qbin topic."),
                example("qwan help compile --format markdown", "Export command docs as Markdown."),
            ),
            related=("doctor", "version", "completions"),
            tips=(
                "Unknown targets get did-you-mean suggestions.",
                "Use `qwan help topics` to discover conceptual guides.",
            ),
            see_also=("configuration", "plugins", "exit-codes"),
            order=90,
        ),
        CommandSpec(
            name="version",
            group="Configuration",
            summary="Print version and build information.",
            description="Display the QWAN CLI version and local build metadata.",
            flags=(
                flag(
                    "--json",
                    description="Emit version information as JSON.",
                    value_type="bool",
                ),
            ),
            examples=(example("qwan version --json", "Print machine-readable version info."),),
            related=("help", "doctor"),
            tips=("`qwan --version` is the global shorthand.",),
            see_also=(),
            order=92,
        ),
        CommandSpec(
            name="completions",
            group="Configuration",
            summary="Generate or expose shell completion definitions.",
            description=(
                "Print shell completion definitions for bash, zsh, or fish, or "
                "install them into the selected shell configuration location."
            ),
            arguments=(
                argument(
                    "shell",
                    required=False,
                    value_type="choice",
                    choices=("bash", "zsh", "fish"),
                    value_name="SHELL",
                    description="Target shell; inferred from $SHELL when omitted.",
                ),
            ),
            flags=(
                flag(
                    "-o",
                    "--output",
                    value_type="path",
                    value_name="PATH",
                    description="Write completion definitions to a file.",
                ),
                flag(
                    "--install",
                    description="Install the generated completion into the shell config.",
                    value_type="bool",
                ),
            ),
            examples=(
                example("qwan completions bash", "Print bash completions."),
                example(
                    "qwan completions zsh --install",
                    "Install zsh completions for the current user.",
                ),
            ),
            related=("install", "help"),
            tips=("Reload your shell after installing completions.",),
            see_also=("configuration", "environment"),
            order=91,
        ),
    )
    return tuple(commands)
