"""Default QWAN command completion specification.

The command registry (or an integrator-provided spec) can replace or merge this
spec.  Keeping a complete default here makes ``qwan completions init`` useful
even before every command module is wired into the registry.
"""

from __future__ import annotations

from .model import (
    ArgumentSpec,
    CommandSpec,
    CompletionSpec,
    OptionSpec,
)

SHELL_CHOICES = ("bash", "zsh", "fish", "powershell")
COLOR_CHOICES = ("auto", "always", "never")
LOG_LEVEL_CHOICES = ("debug", "info", "warning", "error", "critical")


def _help_option() -> OptionSpec:
    return OptionSpec("--help", "Show help for this command", aliases=("-h",))


def build_default_spec() -> CompletionSpec:
    """Return the built-in completion spec for the ``qwan`` CLI."""
    spec = CompletionSpec(
        prog="qwan",
        description="QWAN command-line interface",
        version="",
        global_options=[
            OptionSpec("--help", "Show help and exit", aliases=("-h",)),
            OptionSpec("--version", "Show QWAN version and exit", aliases=("-V",)),
            OptionSpec(
                "--config",
                "Path to a QWAN configuration file",
                value_kind="path",
                value_name="FILE",
            ),
            OptionSpec(
                "--theme",
                "Interface theme",
                value_kind="theme",
                value_name="THEME",
            ),
            OptionSpec(
                "--color",
                "Color output mode",
                choices=COLOR_CHOICES,
                value_name="WHEN",
            ),
            OptionSpec("--no-color", "Disable colored output"),
            OptionSpec("--quiet", "Suppress non-essential output", aliases=("-q",)),
            OptionSpec("--verbose", "Enable verbose output", aliases=("-v",), repeatable=True),
            OptionSpec("--debug", "Enable debug diagnostics"),
            OptionSpec("--json", "Emit machine-readable JSON output"),
            OptionSpec("--yes", "Assume yes for confirmation prompts", aliases=("-y",)),
            OptionSpec("--cwd", "Use this working directory", value_kind="directory", value_name="DIR"),
        ],
    )

    model_option = lambda desc="Model name or artifact path": OptionSpec(  # noqa: E731
        "--model", desc, value_kind="model", value_name="MODEL"
    )
    config_option = lambda desc="Override a config key": OptionSpec(  # noqa: E731
        "--config", desc, value_kind="config_key", value_name="KEY=VALUE"
    )
    output_file_option = lambda desc="Write output to this file": OptionSpec(  # noqa: E731
        "--output", desc, aliases=("-o",), value_kind="file", value_name="FILE"
    )
    output_dir_option = lambda desc="Write output into this directory": OptionSpec(  # noqa: E731
        "--output", desc, aliases=("-o",), value_kind="directory", value_name="DIR"
    )

    init_cmd = CommandSpec(
        "init",
        "Initialize a new QWAN project or workspace",
        aliases=("new",),
        arguments=[
            ArgumentSpec("path", "Target project directory", kind="directory", value_name="DIR"),
        ],
        options=[
            _help_option(),
            OptionSpec("--name", "Project name", value_kind="value", value_name="NAME"),
            OptionSpec("--template", "Project template", choices=("default", "chat", "embedding", "classifier"), value_name="TEMPLATE"),
            model_option("Initial model name or local artifact"),
            OptionSpec("--dataset", "Dataset directory or file", value_kind="path", value_name="PATH"),
            OptionSpec("--config", "Config key to set during initialization", value_kind="config_key", value_name="KEY=VALUE", repeatable=True),
            OptionSpec("--force", "Overwrite existing files"),
            OptionSpec("--no-git", "Do not create project metadata for version control"),
        ],
    )

    compile_cmd = CommandSpec(
        "compile",
        "Compile a model specification or graph into a qbin artifact",
        aliases=("build",),
        arguments=[
            ArgumentSpec("source", "Model source spec or project directory", kind="path", value_name="PATH"),
        ],
        options=[
            _help_option(),
            output_file_option("Output qbin artifact path"),
            OptionSpec("--model", "Model definition or local model", value_kind="model", value_name="MODEL"),
            OptionSpec("--target", "Compilation target", choices=("cpu", "native", "portable", "qbin"), value_name="TARGET"),
            OptionSpec("--quant", "Quantization format", choices=("none", "int8", "int4", "binary", "ternary"), value_name="FORMAT"),
            OptionSpec("--opt-level", "Optimization level", choices=("0", "1", "2", "3"), value_name="LEVEL"),
            config_option(),
            OptionSpec("--check", "Validate the compiled artifact after writing"),
            OptionSpec("--force", "Overwrite the output artifact"),
            OptionSpec("--json", "Emit compilation report as JSON"),
        ],
    )

    train_cmd = CommandSpec(
        "train",
        "Train or fine-tune a local QWAN model",
        options=[
            _help_option(),
            model_option("Base model to train"),
            OptionSpec("--dataset", "Training dataset path", value_kind="path", value_name="PATH", repeatable=True),
            OptionSpec("--epochs", "Number of training epochs", value_kind="value", value_name="N"),
            OptionSpec("--steps", "Maximum optimizer steps", value_kind="value", value_name="N"),
            OptionSpec("--batch-size", "Training batch size", value_kind="value", value_name="N"),
            OptionSpec("--learning-rate", "Learning rate", aliases=("--lr",), value_kind="value", value_name="LR"),
            OptionSpec(
                "--optimizer",
                "Optimizer implementation",
                choices=("sgd", "adam", "adamw"),
                value_name="NAME",
            ),
            OptionSpec(
                "--objective",
                "Training objective",
                choices=("causal", "mlm", "self-supervised"),
                value_name="OBJECTIVE",
            ),
            OptionSpec("--seed", "Random seed", value_kind="value", value_name="SEED"),
            OptionSpec(
                "--device",
                "Execution device",
                choices=("auto", "cpu", "cuda", "metal", "vulkan"),
                value_name="DEVICE",
            ),
            output_dir_option("Checkpoint output directory"),
            OptionSpec("--resume", "Resume from a checkpoint", value_kind="file", value_name="FILE"),
            OptionSpec("--config", "Config key override", value_kind="config_key", value_name="KEY=VALUE", repeatable=True),
            OptionSpec("--tui", "Open the interactive training dashboard"),
            OptionSpec("--no-tui", "Use plain non-interactive output"),
            OptionSpec("--dry-run", "Validate configuration without training"),
        ],
    )

    chat_cmd = CommandSpec(
        "chat",
        "Chat with a local model in the terminal",
        options=[
            _help_option(),
            model_option(),
            OptionSpec("--system", "System prompt", value_kind="value", value_name="PROMPT"),
            OptionSpec("--prompt", "Single-turn user prompt", aliases=("-p",), value_kind="value", value_name="TEXT"),
            OptionSpec("--temperature", "Sampling temperature", value_kind="value", value_name="FLOAT"),
            OptionSpec("--top-p", "Nucleus sampling probability", value_kind="value", value_name="FLOAT"),
            OptionSpec("--top-k", "Top-k sampling limit", value_kind="value", value_name="N"),
            OptionSpec("--max-tokens", "Maximum tokens to generate", value_kind="value", value_name="N"),
            OptionSpec("--theme", "Interface theme", value_kind="theme", value_name="THEME"),
            OptionSpec("--config", "Config key override", value_kind="config_key", value_name="KEY=VALUE", repeatable=True),
            OptionSpec("--system-file", "Read system prompt from a file", value_kind="file", value_name="FILE"),
            OptionSpec("--no-stream", "Disable streaming token output"),
            OptionSpec("--tui", "Use the interactive terminal UI"),
        ],
    )

    inspect_model_cmd = CommandSpec(
        "model",
        "Inspect model metadata, graph, and layout",
        aliases=("models",),
        arguments=[
            ArgumentSpec("model", "Model name or artifact", kind="model", required=True, value_name="MODEL"),
        ],
        options=[
            _help_option(),
            OptionSpec("--graph", "Show the model graph"),
            OptionSpec("--layers", "List model layers"),
            OptionSpec("--tensors", "List model tensors"),
            OptionSpec("--json", "Emit JSON output"),
            OptionSpec("--config", "Config key override", value_kind="config_key", value_name="KEY=VALUE", repeatable=True),
        ],
    )
    inspect_tensors_cmd = CommandSpec(
        "tensors",
        "Inspect tensors stored in a model or qbin artifact",
        arguments=[
            ArgumentSpec("model", "Model artifact to inspect", kind="path", required=True, value_name="PATH"),
            ArgumentSpec("pattern", "Tensor name filter or glob", value_kind="value", repeatable=True, value_name="PATTERN"),
        ],
        options=[
            _help_option(),
            OptionSpec("--layer", "Filter by layer name or index", value_kind="value", value_name="LAYER"),
            OptionSpec("--dtype", "Filter by tensor dtype", choices=("f32", "f16", "bf16", "i8", "i4", "i2", "u8"), value_name="DTYPE"),
            OptionSpec("--stats", "Show tensor statistics"),
            OptionSpec("--head", "Limit number of rows shown", value_kind="value", value_name="N"),
            OptionSpec("--json", "Emit JSON output"),
        ],
    )
    inspect_cmd = CommandSpec(
        "inspect",
        "Inspect models, tensors, graphs, and artifacts",
        subcommands={
            "model": inspect_model_cmd,
            "tensors": inspect_tensors_cmd,
        },
        options=[
            _help_option(),
            OptionSpec("--json", "Emit JSON output"),
            OptionSpec("--verbose", "Show detailed metadata"),
        ],
    )

    doctor_cmd = CommandSpec(
        "doctor",
        "Diagnose the QWAN installation and local environment",
        options=[
            _help_option(),
            OptionSpec("--fix", "Attempt safe automatic repairs"),
            OptionSpec("--json", "Emit diagnostics as JSON"),
            OptionSpec("--verbose", "Include detailed checks"),
            OptionSpec("--config", "Config key to verify", value_kind="config_key", value_name="KEY"),
            OptionSpec("--model", "Model artifact to validate", value_kind="model", value_name="MODEL"),
        ],
    )

    install_cmd = CommandSpec(
        "install",
        "Install models, runtimes, or optional components",
        aliases=("add",),
        arguments=[
            ArgumentSpec("component", "Component or model to install", kind="model", repeatable=True, value_name="TARGET"),
        ],
        options=[
            _help_option(),
            OptionSpec("--source", "Install from a local path or bundle", value_kind="path", value_name="PATH"),
            OptionSpec("--target", "Destination directory", value_kind="directory", aliases=("--dest",), value_name="DIR"),
            OptionSpec("--force", "Reinstall existing components"),
            OptionSpec("--check", "Verify checksums after installation"),
            OptionSpec("--offline", "Do not access any remote source"),
            OptionSpec("--yes", "Skip confirmation prompts", aliases=("-y",)),
        ],
    )

    update_cmd = CommandSpec(
        "update",
        "Update QWAN components or models from local bundles",
        arguments=[
            ArgumentSpec("component", "Component or model to update", kind="model", repeatable=True, value_name="TARGET"),
        ],
        options=[
            _help_option(),
            OptionSpec("--all", "Update every installed component"),
            OptionSpec("--source", "Update source directory or archive", value_kind="path", value_name="PATH"),
            OptionSpec("--check", "Check availability without applying changes"),
            OptionSpec("--force", "Reinstall current versions"),
            OptionSpec("--yes", "Skip confirmation prompts", aliases=("-y",)),
        ],
    )

    uninstall_cmd = CommandSpec(
        "uninstall",
        "Remove installed QWAN components or models",
        aliases=("remove",),
        arguments=[
            ArgumentSpec("component", "Component or model to remove", kind="model", repeatable=True, value_name="TARGET"),
        ],
        options=[
            _help_option(),
            OptionSpec("--all", "Remove all installed components"),
            OptionSpec("--purge", "Also remove cached files and configuration"),
            OptionSpec("--dry-run", "Show what would be removed"),
            OptionSpec("--yes", "Skip confirmation prompts", aliases=("-y",)),
        ],
    )

    serve_cmd = CommandSpec(
        "serve",
        "Run a local model server",
        options=[
            _help_option(),
            model_option("Model to serve"),
            OptionSpec("--host", "Bind address", value_kind="value", value_name="ADDR"),
            OptionSpec("--port", "Listen port", value_kind="value", value_name="PORT"),
            OptionSpec("--socket", "Bind to a Unix socket", value_kind="path", value_name="PATH"),
            OptionSpec("--workers", "Number of worker processes", value_kind="value", value_name="N"),
            OptionSpec("--context-length", "Maximum context length", value_kind="value", value_name="N"),
            OptionSpec("--config", "Config key override", value_kind="config_key", value_name="KEY=VALUE", repeatable=True),
            OptionSpec("--log-level", "Server log level", choices=LOG_LEVEL_CHOICES, value_name="LEVEL"),
            OptionSpec("--open", "Open the local dashboard after start"),
        ],
    )

    bench_cmd = CommandSpec(
        "bench",
        "Benchmark model loading, prompt processing, or generation",
        arguments=[
            ArgumentSpec("model", "Model name or artifact to benchmark", kind="model", value_name="MODEL"),
        ],
        options=[
            _help_option(),
            model_option(),
            OptionSpec("--suite", "Benchmark suite", choices=("quick", "inference", "training", "memory", "all"), value_name="SUITE"),
            OptionSpec("--tokens", "Number of tokens to generate", value_kind="value", value_name="N"),
            OptionSpec("--batch-size", "Batch size", value_kind="value", value_name="N"),
            OptionSpec("--iterations", "Number of iterations", value_kind="value", value_name="N"),
            OptionSpec("--warmup", "Warmup iterations", value_kind="value", value_name="N"),
            OptionSpec("--device", "Execution device", choices=("auto", "cpu", "cuda", "metal", "vulkan"), value_name="DEVICE"),
            OptionSpec("--output", "Save benchmark results", aliases=("-o",), value_kind="file", value_name="FILE"),
            OptionSpec("--json", "Emit JSON results"),
        ],
    )

    config_cmd = CommandSpec(
        "config",
        "Read and modify QWAN configuration",
        subcommands={
            "get": CommandSpec(
                "get",
                "Print a configuration value",
                arguments=[
                    ArgumentSpec("key", "Configuration key", kind="config_key", required=True, value_name="KEY"),
                ],
                options=[
                    _help_option(),
                    OptionSpec("--global", "Use the user-global config", aliases=("--global-config",)),
                    OptionSpec("--local", "Use the project-local config"),
                ],
            ),
            "set": CommandSpec(
                "set",
                "Set a configuration value",
                arguments=[
                    ArgumentSpec("key", "Configuration key", kind="config_key", required=True, value_name="KEY"),
                    ArgumentSpec("value", "Configuration value", kind="value", required=True, value_name="VALUE"),
                ],
                options=[
                    _help_option(),
                    OptionSpec("--global", "Use the user-global config", aliases=("--global-config",)),
                    OptionSpec("--local", "Use the project-local config"),
                    OptionSpec("--type", "Value type", choices=("string", "int", "float", "bool", "json"), value_name="TYPE"),
                ],
            ),
            "unset": CommandSpec(
                "unset",
                "Remove a configuration key",
                arguments=[
                    ArgumentSpec("key", "Configuration key", kind="config_key", required=True, value_name="KEY"),
                ],
                options=[
                    _help_option(),
                    OptionSpec("--global", "Use the user-global config", aliases=("--global-config",)),
                    OptionSpec("--local", "Use the project-local config"),
                ],
            ),
            "list": CommandSpec(
                "list",
                "List configuration keys and values",
                options=[
                    _help_option(),
                    OptionSpec("--json", "Emit JSON output"),
                    OptionSpec("--global", "Use the user-global config", aliases=("--global-config",)),
                    OptionSpec("--local", "Use the project-local config"),
                ],
            ),
            "edit": CommandSpec(
                "edit",
                "Open the configuration file in an editor",
                options=[
                    _help_option(),
                    OptionSpec("--global", "Use the user-global config", aliases=("--global-config",)),
                    OptionSpec("--local", "Use the project-local config"),
                ],
            ),
        },
        options=[
            _help_option(),
            OptionSpec("--json", "Emit JSON output"),
            OptionSpec("--global", "Use the user-global config", aliases=("--global-config",)),
            OptionSpec("--local", "Use the project-local config"),
        ],
    )

    models_cmd = CommandSpec(
        "models",
        "List and manage locally available models",
        subcommands={
            "list": CommandSpec(
                "list",
                "List models found on this machine",
                aliases=("ls",),
                options=[
                    _help_option(),
                    OptionSpec("--dir", "Directory to scan", value_kind="directory", value_name="DIR"),
                    OptionSpec("--json", "Emit JSON output"),
                    OptionSpec("--detailed", "Show file sizes and metadata"),
                ],
            ),
            "info": CommandSpec(
                "info",
                "Show details for a model",
                arguments=[
                    ArgumentSpec("model", "Model name or artifact", kind="model", required=True, value_name="MODEL"),
                ],
                options=[_help_option(), OptionSpec("--json", "Emit JSON output")],
            ),
            "verify": CommandSpec(
                "verify",
                "Verify model integrity and metadata",
                arguments=[
                    ArgumentSpec("model", "Model name or artifact", kind="model", repeatable=True, value_name="MODEL"),
                ],
                options=[_help_option(), OptionSpec("--all", "Verify all discovered models"), OptionSpec("--json", "Emit JSON output")],
            ),
            "scan": CommandSpec(
                "scan",
                "Scan directories for local model artifacts",
                options=[
                    _help_option(),
                    OptionSpec("--dir", "Directory to scan", value_kind="directory", repeatable=True, value_name="DIR"),
                    OptionSpec("--json", "Emit JSON output"),
                ],
            ),
            "add": CommandSpec(
                "add",
                "Register a local model artifact",
                aliases=("import",),
                arguments=[
                    ArgumentSpec("path", "Model file or directory", kind="path", required=True, value_name="PATH"),
                ],
                options=[
                    _help_option(),
                    OptionSpec("--name", "Registered model name", value_kind="value", value_name="NAME"),
                    OptionSpec("--force", "Replace an existing registration"),
                ],
            ),
            "remove": CommandSpec(
                "remove",
                "Unregister a model",
                aliases=("rm",),
                arguments=[
                    ArgumentSpec("model", "Model name or artifact", kind="model", required=True, repeatable=True, value_name="MODEL"),
                ],
                options=[_help_option(), OptionSpec("--yes", "Skip confirmation prompts", aliases=("-y",))],
            ),
        },
        options=[_help_option(), OptionSpec("--json", "Emit JSON output")],
    )

    pack_cmd = CommandSpec(
        "pack",
        "Package model artifacts, configuration, and metadata",
        arguments=[
            ArgumentSpec("path", "Path to model artifact or project directory", kind="path", value_name="PATH"),
        ],
        options=[
            _help_option(),
            output_file_option("Output package path"),
            OptionSpec("--model", "Model artifact to pack", value_kind="model", value_name="MODEL"),
            OptionSpec("--format", "Package format", choices=("qwan", "zip", "tar", "dir"), value_name="FORMAT"),
            OptionSpec("--compress", "Compression level", choices=("none", "fast", "best"), value_name="LEVEL"),
            OptionSpec("--include", "Additional file to include", value_kind="path", repeatable=True, value_name="PATH"),
            OptionSpec("--exclude", "Glob pattern to exclude", value_kind="value", repeatable=True, value_name="PATTERN"),
            OptionSpec("--force", "Overwrite the output package"),
        ],
    )

    unpack_cmd = CommandSpec(
        "unpack",
        "Extract a QWAN package or model archive",
        arguments=[
            ArgumentSpec("path", "Package archive to extract", kind="file", required=True, value_name="FILE"),
            ArgumentSpec("destination", "Destination directory", kind="directory", value_name="DIR"),
        ],
        options=[
            _help_option(),
            OptionSpec("--force", "Overwrite existing files"),
            OptionSpec("--verify", "Verify checksums before extracting"),
        ],
    )

    studio_cmd = CommandSpec(
        "studio",
        "Launch the QWAN Studio terminal interface",
        options=[
            _help_option(),
            OptionSpec("--graph", "Open the model graph view", value_kind="model", value_name="MODEL"),
            OptionSpec("--train", "Open the training view", value_kind="path", value_name="PROJECT"),
            OptionSpec("--settings", "Open the settings view"),
            OptionSpec("--theme", "Interface theme", value_kind="theme", value_name="THEME"),
            OptionSpec("--port", "Studio local server port", value_kind="value", value_name="PORT"),
            OptionSpec("--no-splash", "Skip the startup splash screen"),
        ],
    )

    completions_init_cmd = CommandSpec(
        "init",
        "Install shell completion integration for your shell",
        arguments=[
            ArgumentSpec("shell", "Shell to configure", choices=SHELL_CHOICES, value_name="SHELL"),
        ],
        options=[
            _help_option(),
            OptionSpec("--shell", "Shell to configure", choices=SHELL_CHOICES, value_name="SHELL"),
            OptionSpec("--print", "Print the completion script instead of installing it"),
            OptionSpec("--snippet", "Print the shell rc integration snippet only"),
            OptionSpec("--rc", "Write integration to this shell rc file", value_kind="file", value_name="FILE"),
            OptionSpec("--force", "Replace an existing completion file or block"),
            OptionSpec("--no-cache", "Do not use the completion cache"),
        ],
    )
    completions_script_cmd = CommandSpec(
        "script",
        "Generate shell completion script for a supported shell",
        aliases=("generate",),
        arguments=[
            ArgumentSpec("shell", "Shell to target", choices=SHELL_CHOICES, value_name="SHELL"),
        ],
        options=[
            _help_option(),
            OptionSpec("--shell", "Shell to target", choices=SHELL_CHOICES, value_name="SHELL"),
            OptionSpec("--output", "Write script to a file", aliases=("-o",), value_kind="file", value_name="FILE"),
        ],
    )
    completions_refresh_cmd = CommandSpec(
        "refresh",
        "Invalidate cached completion specs and dynamic candidates",
        options=[
            _help_option(),
            OptionSpec("--shell", "Shell integration to refresh", choices=SHELL_CHOICES, value_name="SHELL"),
        ],
    )
    completions_cmd = CommandSpec(
        "completions",
        "Generate and install shell completions",
        aliases=("completion",),
        subcommands={
            "init": completions_init_cmd,
            "script": completions_script_cmd,
            "refresh": completions_refresh_cmd,
        },
        options=[
            _help_option(),
            OptionSpec("--shell", "Target shell", choices=SHELL_CHOICES, value_name="SHELL"),
        ],
    )

    for command in (
        init_cmd,
        compile_cmd,
        train_cmd,
        chat_cmd,
        inspect_cmd,
        doctor_cmd,
        install_cmd,
        update_cmd,
        uninstall_cmd,
        serve_cmd,
        bench_cmd,
        config_cmd,
        models_cmd,
        pack_cmd,
        unpack_cmd,
        studio_cmd,
        completions_cmd,
    ):
        spec.add_command(command)

    return spec
