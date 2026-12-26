"""Built-in conceptual help topics for ``qwan help <topic>``.

Topics explain workflows and concepts that do not map one-to-one to a single
command (qbin v2 banks, model specs, tokenizer, configuration, environment,
exit codes, keyboard shortcuts, themes, completions, plugins).  Plugin authors
can register additional topics through the help registry.
"""

from __future__ import annotations

from typing import Tuple

from .model import HelpSection, TopicSpec, example

__all__ = ["builtin_topics", "TOPIC_NAMES"]


def builtin_topics() -> Tuple[TopicSpec, ...]:
    """Return all built-in help topics."""
    topics = (
        TopicSpec(
            name="qbin",
            title="qbin v2 Model Bank",
            summary="The single portable artifact containing model data, graph, and indexes.",
            body=(
                "A qbin v2 file is the one portable artifact produced by the QWAN "
                "compiler and consumed by the runtime. It is a versioned "
                "container that can carry vocabulary and tokenizer data, "
                "metadata, section indexes, tensors, and graph structure.\n\n"
                "The format is deterministic and self-contained: at query time "
                "only the bank and the local runtime are needed. There is no "
                "network lookup and no hosted model service."
            ),
            sections=(
                HelpSection(
                    key="contents",
                    title="What lives inside",
                    items=(
                        "Header, footer, and directory with section offsets and checksums.",
                        "Vocabulary and self-based tokenizer tables.",
                        "Typed tensors with shapes, layouts, and quantization metadata.",
                        "Graph nodes, edges, rule operators, and typed relations.",
                        "Retrieval indexes and provenance metadata.",
                    ),
                ),
                HelpSection(
                    key="workflow",
                    title="Working with banks",
                    body=(
                        "Compile a `.qms` model spec into a bank, inspect it, then "
                        "query it locally with chat or serve it to local apps."
                    ),
                    items=(
                        "qwan compile model.qms --out model.qbin",
                        "qwan inspect model model.qbin --verify",
                        "qwan inspect tensors model.qbin",
                        "qwan chat --model model.qbin",
                    ),
                ),
                HelpSection(
                    key="compatibility",
                    title="Compatibility",
                    body=(
                        "qbin v2 is intentionally not wire-compatible with legacy "
                        "v1 files. Recompile legacy specs with the v2 compiler "
                        "rather than converting old artifacts in place."
                    ),
                ),
            ),
            examples=(
                example("qwan inspect model model.qbin", "Summarize and verify a bank."),
                example("qwan inspect tensors model.qbin --json", "List tensor descriptors."),
            ),
            tips=(
                "Copy banks as binary files; do not edit section bytes by hand.",
                "Use `qwan doctor` if a bank fails checksum or section validation.",
            ),
            related_commands=("compile", "inspect model", "inspect tensors", "doctor"),
            related_topics=("model-spec", "tokenizer", "compiler", "runtime"),
            see_also=("qwan compile", "qwan inspect model"),
            order=10,
        ),
        TopicSpec(
            name="model-spec",
            title="Declarative Model Spec (.qms)",
            summary="The model specification language consumed by the compiler.",
            body=(
                "QWAN models are described declaratively in a `.qms` model spec. "
                "The compiler frontend parses and validates the spec, lowers it "
                "to typed neural IR operations, runs deterministic passes, and "
                "emits a qbin v2 bank.\n\n"
                "Specs describe model structure, tensor shapes and dtypes, "
                "tokenizer settings, and training references. Keep the spec in "
                "version control alongside project configuration so builds are "
                "reproducible."
            ),
            sections=(
                HelpSection(
                    key="pipeline",
                    title="Compilation pipeline",
                    items=(
                        "Frontend: parse declarations and validate references and shapes.",
                        "Neural IR: typed graph nodes, attributes, and transform passes.",
                        "Backend: tensor placement, quantization metadata, graph emission.",
                        "Writer: deterministic qbin v2 container with section checksums.",
                    ),
                    body=(
                        "The pipeline is local and deterministic for a given spec, "
                        "dataset, and compiler toolchain."
                    ),
                ),
            ),
            examples=(
                example("qwan compile model.qms --out model.qbin"),
                example("qwan inspect model model.qbin --graph"),
            ),
            tips=(
                "Validate the spec by compiling early; the frontend reports structured diagnostics.",
                "Use `qwan init` templates as starting points for common model families.",
            ),
            related_commands=("init", "compile", "inspect model"),
            related_topics=("qbin", "compiler", "training"),
            see_also=("qwan compile", "qwan init"),
            order=20,
        ),
        TopicSpec(
            name="tokenizer",
            title="Self-Based Tokenizer",
            summary="In-repo tokenization data stored with the model bank.",
            body=(
                "QWAN uses a self-based tokenizer built from in-repository code "
                "and data. Tokenization tables live in the qbin v2 bank so a "
                "compiled artifact carries everything needed to encode input "
                "and decode runtime output without calling an external service "
                "or loading a vendor tokenizer."
            ),
            sections=(
                HelpSection(
                    key="inspection",
                    title="Inspecting tokenizer data",
                    body=(
                        "The model inspector reports the tokenizer fingerprint and "
                        "table metadata; the studio explorer can browse sections."
                    ),
                    items=(
                        "qwan inspect model model.qbin",
                        "qwan studio explorer model.qbin",
                    ),
                ),
            ),
            tips=("Keep tokenizer changes paired with a recompile; fingerprints change.",),
            related_commands=("compile", "inspect model", "studio explorer"),
            related_topics=("qbin", "model-spec", "compiler"),
            see_also=("qwan inspect model"),
            order=30,
        ),
        TopicSpec(
            name="compiler",
            title="Declarative Compiler",
            summary="Frontend, neural IR passes, and qbin v2 backend.",
            body=(
                "The compiler turns declarative model specs into qbin v2 banks. "
                "It is split into a frontend, a neural IR layer with "
                "deterministic transforms, and a backend that lays out tensors, "
                "graph data, and metadata for the container writer."
            ),
            sections=(
                HelpSection(
                    key="diagnostics",
                    title="Diagnostics",
                    items=(
                        "Parse and validation errors point at the offending spec location.",
                        "Use `--json` on compile to capture structured diagnostics.",
                        "Run `qwan doctor` to check the local toolchain before compiling.",
                    ),
                ),
            ),
            examples=(
                example("qwan compile model.qms --out model.qbin"),
                example("qwan compile model.qms --out model.qbin --json"),
            ),
            tips=(
                "Compiler invocations are deterministic; compare checksums when debugging output drift.",
            ),
            related_commands=("compile", "doctor", "inspect model"),
            related_topics=("model-spec", "qbin", "runtime"),
            see_also=("qwan compile", "qwan doctor"),
            order=40,
        ),
        TopicSpec(
            name="runtime",
            title="Local Runtime",
            summary="How QWAN loads and queries a qbin v2 bank locally.",
            body=(
                "The QWAN runtime is a local native engine that loads a qbin v2 "
                "bank directly and executes its operators locally. There is no "
                "download of model weights, no external inference runtime, and "
                "no hosted API in the query path.\n\n"
                "The Python CLI drives the local runtime through the bridge "
                "used by chat, serve, bench, and studio."
            ),
            sections=(
                HelpSection(
                    key="surfaces",
                    title="Runtime-facing commands",
                    items=(
                        "qwan chat --model model.qbin: interactive and one-shot queries.",
                        "qwan serve --model model.qbin: local bridge for apps and studio.",
                        "qwan bench model.qbin: measured local performance.",
                        "qwan doctor: environment and artifact checks.",
                    ),
                ),
                HelpSection(
                    key="flow",
                    title="Typical flow",
                    body=(
                        "Compile a spec to a bank, inspect it, optionally serve it "
                        "locally, and run queries through chat or the bridge."
                    ),
                ),
            ),
            examples=(
                example("qwan chat --model model.qbin"),
                example("qwan serve --model model.qbin --port 8080"),
                example("qwan bench model.qbin --suite quick"),
            ),
            tips=(
                "Keep the bridge bound to loopback unless you explicitly need local network access.",
                "Benchmark on your own hardware; only measured numbers are reported.",
            ),
            related_commands=("chat", "serve", "bench", "doctor"),
            related_topics=("qbin", "training", "troubleshooting"),
            see_also=("qwan chat", "qwan serve", "qwan bench"),
            order=50,
        ),
        TopicSpec(
            name="training",
            title="Local Training",
            summary="Train locally and emit checkpoints or model data for compilation.",
            body=(
                "Training runs locally against in-repo datasets and emits "
                "checkpoints plus model data consumed by the compiler. The "
                "default `qwan train` path is non-TUI and scriptable; the "
                "interactive Textual dashboard is available with `--tui`."
            ),
            sections=(
                HelpSection(
                    key="options",
                    title="Useful training controls",
                    items=(
                        "--spec PATH: model spec or config describing the run.",
                        "--dataset PATH: dataset file or directory.",
                        "--epochs N, --batch-size N, --lr RATE: core optimization settings.",
                        "--seed N: deterministic seed for reproducible runs.",
                        "--checkpoint-dir DIR and --resume PATH: checkpoint management.",
                        "--no-tui / --tui: choose non-interactive or dashboard mode.",
                        "--dry-run: validate configuration and print the launch plan.",
                    ),
                ),
                HelpSection(
                    key="outputs",
                    title="Outputs",
                    body=(
                        "Checkpoints and history metadata are written under the "
                        "checkpoint directory. Trained model data is then fed to "
                        "the compiler to produce the final qbin bank."
                    ),
                ),
            ),
            examples=(
                example("qwan train qwan.toml --dry-run"),
                example("qwan train qwan.toml --epochs 3 --seed 42"),
                example("qwan train qwan.toml --tui"),
            ),
            tips=(
                "Start with --dry-run to confirm merged config precedence.",
                "Keep datasets local and deterministic when comparing runs.",
            ),
            related_commands=("train", "compile", "studio train"),
            related_topics=("model-spec", "configuration", "runtime"),
            see_also=("qwan train", "qwan studio train"),
            order=60,
        ),
        TopicSpec(
            name="configuration",
            title="Configuration",
            summary="Config files, precedence, and the configuration command.",
            body=(
                "QWAN resolves configuration from layered sources so projects can "
                "override user preferences while environment variables override "
                "both for a single invocation."
            ),
            sections=(
                HelpSection(
                    key="precedence",
                    title="Precedence (highest to lowest)",
                    items=(
                        "Command-line flags.",
                        "Environment variables such as QWAN_*.",
                        "Project config: qwan.toml, qwan.json, .qwan/config.toml or .qwan/config.json found upward.",
                        "User config: $XDG_CONFIG_HOME/qwan/config.toml or ~/.config/qwan/config.toml.",
                        "System config: /etc/qwan/config.toml (platform-dependent).",
                        "Built-in schema defaults.",
                    ),
                ),
                HelpSection(
                    key="commands",
                    title="Managing configuration",
                    items=(
                        "qwan config list — show effective values and origins.",
                        "qwan config get KEY — read one dotted key.",
                        "qwan config set KEY VALUE --scope project|user|system — write a layer.",
                        "qwan config unset KEY — remove a key from a layer.",
                        "qwan config path — print discovered config paths.",
                        "qwan config edit — open the config file in your editor.",
                    ),
                ),
            ),
            examples=(
                example("qwan config list"),
                example("qwan config get compile.jobs"),
                example("qwan config set compile.jobs 4 --scope project"),
            ),
            tips=(
                "Use `--config PATH` (or QWAN_CONFIG) to pin one file for a command.",
                "Use the project scope for settings that should travel with the repository.",
            ),
            related_commands=("config", "doctor", "init"),
            related_topics=("environment", "troubleshooting", "plugins"),
            see_also=("qwan config", "qwan doctor"),
            order=70,
        ),
        TopicSpec(
            name="environment",
            title="Environment Variables",
            summary="Environment variables recognized by the QWAN CLI.",
            body=(
                "Environment variables provide invocation-scoped overrides and "
                "feed the highest-precedence configuration layer. Empty values "
                "are treated as unset."
            ),
            sections=(
                HelpSection(
                    key="variables",
                    title="Common variables",
                    items=(
                        "QWAN_CONFIG — path to an explicit configuration file.",
                        "QWAN_USER_CONFIG — override the user config file path.",
                        "QWAN_SYSTEM_CONFIG — override the system config file path.",
                        "QWAN_MODEL — default compiled model bank for chat/serve/studio.",
                        "QWAN_MODELS_DIR — alternate local models registry root.",
                        "QWAN_TEMPLATE — default project template for init.",
                        "QWAN_OUTPUT — default output path for compile.",
                        "QWAN_JOBS — default compiler worker count.",
                        "QWAN_HOST / QWAN_PORT — local bridge bind defaults for serve.",
                        "QWAN_HELP_FORMAT — default help export format.",
                        "NO_COLOR — disable ANSI color output.",
                        "COLUMNS — terminal width used for wrapped output.",
                        "XDG_CONFIG_HOME — base for user configuration discovery.",
                    ),
                ),
            ),
            tips=(
                "Prefer project config for persistent settings and environment variables for one-off overrides.",
                "Check effective values with `qwan config list`.",
            ),
            related_commands=("config", "help", "serve"),
            related_topics=("configuration", "themes", "exit-codes"),
            see_also=("qwan config",),
            order=75,
        ),
        TopicSpec(
            name="exit-codes",
            title="Exit Codes",
            summary="Process status codes returned by QWAN CLI commands.",
            body=(
                "Commands use conventional process exit codes so shell scripts "
                "and automation can branch on outcomes. Structured JSON output "
                "(when requested) includes a stable result status."
            ),
            sections=(
                HelpSection(
                    key="codes",
                    title="Common codes",
                    items=(
                        "0 — success.",
                        "1 — runtime or validation failure (diagnostic was printed).",
                        "2 — usage error such as an unknown command, flag, or help target.",
                        "3 — strict diagnostic failure or warnings promoted by --strict.",
                        "64 — command-specific usage error in some subcommands.",
                        "130 — cancelled by the user (Ctrl-C).",
                    ),
                ),
            ),
            tips=(
                "Use `qwan doctor --strict` in automation when warnings should fail a check.",
            ),
            related_commands=("doctor", "help", "version"),
            related_topics=("troubleshooting", "configuration"),
            see_also=("qwan doctor",),
            order=80,
        ),
        TopicSpec(
            name="keyboard",
            title="Keyboard Shortcuts",
            summary="Navigation and interaction keys for Textual TUI surfaces.",
            body=(
                "Interactive QWAN surfaces such as studio, chat, training "
                "dashboards, and wizards use Textual key bindings. Plain and "
                "non-interactive fallback modes do not require these keys."
            ),
            sections=(
                HelpSection(
                    key="global",
                    title="General",
                    items=(
                        "Tab / Shift+Tab — move focus between widgets.",
                        "Enter — activate the focused control or submit input.",
                        "Escape — close a dialog, overlay, or cancel the current action.",
                        "Ctrl+C — interrupt the running operation or exit when idle.",
                        "Ctrl+Q — quit the TUI where supported.",
                        "? or F1 — open contextual help or shortcuts.",
                        "Ctrl+P — open the command palette when available.",
                    ),
                ),
                HelpSection(
                    key="chat",
                    title="Chat session",
                    items=(
                        "/ — start a slash command.",
                        "/help — list slash commands.",
                        "/clear — clear the session view.",
                        "/sessions — list saved sessions.",
                        "/export — export the transcript.",
                        "/quit — leave the session.",
                    ),
                ),
            ),
            tips=(
                "Key bindings may be refined by individual views; press ? in a view for its local map.",
            ),
            related_commands=("studio", "chat", "train"),
            related_topics=("themes", "studio", "runtime"),
            see_also=("qwan studio", "qwan chat"),
            order=85,
        ),
        TopicSpec(
            name="themes",
            title="Themes and Color",
            summary="Color modes, accessibility, and theme preferences.",
            body=(
                "QWAN keeps colors semantic so interactive and plain output "
                "degrade cleanly across terminals. Rich output uses rounded "
                "panels and semantic color roles; plain output drops all ANSI "
                "styling."
            ),
            sections=(
                HelpSection(
                    key="color",
                    title="Color controls",
                    items=(
                        "--no-color or NO_COLOR disables ANSI styling.",
                        "--plain prints text without Rich panels.",
                        "The studio --theme option accepts dark, light, or system.",
                        "Studio and CLI theme preferences can be managed via studio settings.",
                    ),
                ),
            ),
            tips=(
                "Set NO_COLOR=1 globally if your terminal or log pipeline prefers plain text.",
                "Help output wraps to COLUMNS and never truncates flag descriptions.",
            ),
            related_commands=("studio settings", "studio", "help"),
            related_topics=("configuration", "environment", "keyboard"),
            see_also=("qwan studio settings", "qwan help"),
            order=88,
        ),
        TopicSpec(
            name="completions",
            title="Shell Completions",
            summary="Generate and install completion definitions for bash, zsh, and fish.",
            body=(
                "Completion definitions expose commands, subcommands, and common "
                "flags in your shell. Generate them with `qwan completions "
                "<shell>` or install them for the current user."
            ),
            examples=(
                example("qwan completions bash > ~/.local/share/bash-completion/completions/qwan"),
                example("qwan completions zsh --install"),
                example("qwan completions fish"),
            ),
            tips=("Reload your shell or source the generated file after installing.",),
            related_commands=("completions", "install"),
            related_topics=("configuration", "plugins"),
            see_also=("qwan completions",),
            order=90,
        ),
        TopicSpec(
            name="plugins",
            title="Plugins and Help Registration",
            summary="Registering plugin commands and topics with the help system.",
            body=(
                "Plugin help metadata is registered through the shell help "
                "registry. A plugin can contribute commands, conceptual topics, "
                "or both, and is unregistered as a unit."
            ),
            sections=(
                HelpSection(
                    key="usage",
                    title="Programmatic registration",
                    items=(
                        "from shell.help import get_default_registry, register_plugin",
                        "register_plugin('my-plugin', commands=[...], topics=[...])",
                        "registry.register_command(CommandSpec.from_mapping({...}))",
                        "registry.register_topic(TopicSpec.from_mapping({...}))",
                        "handle = register_plugin(...); handle.unregister() removes the bundle.",
                    ),
                ),
                HelpSection(
                    key="conflicts",
                    title="Duplicate names",
                    body=(
                        "Registration raises HelpError on duplicate command names, "
                        "flag names, aliases, or topic names unless replace=True "
                        "is passed. Plugin entries appear in the overview under "
                        "their declared group or the Plugins group."
                    ),
                ),
            ),
            tips=(
                "Set plugin=`name` on CommandSpec/TopicSpec or pass it to register_plugin.",
                "Plugin names must be stable; use them for diagnostics and unregister ownership.",
            ),
            related_commands=("help", "config"),
            related_topics=("configuration", "keyboard"),
            see_also=("qwan help",),
            order=95,
        ),
        TopicSpec(
            name="troubleshooting",
            title="Troubleshooting",
            summary="First checks when a QWAN command or artifact fails.",
            body=(
                "Most failures fall into configuration discovery, local "
                "toolchain availability, or model artifact integrity. Start "
                "with the doctor and help commands, then narrow down with the "
                "focused inspect commands."
            ),
            sections=(
                HelpSection(
                    key="checks",
                    title="Quick checks",
                    items=(
                        "qwan doctor — environment, toolchain, config, and artifacts.",
                        "qwan config list — confirm which configuration layer wins.",
                        "qwan inspect model model.qbin --verify — verify checksums and structure.",
                        "qwan help <command> — confirm flags before rerunning.",
                        "qwan doctor --json — capture structured diagnostics for a report.",
                    ),
                ),
                HelpSection(
                    key="common",
                    title="Common causes",
                    items=(
                        "Unknown flag or command: use did-you-mean suggestions from help.",
                        "Missing toolchain: run `qwan doctor` and check compiler availability.",
                        "Wrong config value: environment variables override project files.",
                        "Truncated or modified bank: verify fails; recompile or restore the artifact.",
                        "No colors: NO_COLOR or --no-color/--plain is active.",
                        "Narrow terminal: output wraps to width; pass --width to override.",
                    ),
                ),
            ),
            tips=(
                "Include the output of `qwan doctor --json` and `qwan version --json` when requesting help.",
            ),
            related_commands=("doctor", "config", "inspect model", "help"),
            related_topics=("configuration", "environment", "exit-codes", "runtime"),
            see_also=("qwan doctor", "qwan help"),
            order=100,
        ),
        TopicSpec(
            name="studio",
            title="CLI Studio",
            summary="The local Textual workbench for graph, explorer, train, and settings.",
            body=(
                "`qwan studio` opens a local Textual workbench for working with "
                "compiled banks and runs. It offers graph inspection, an "
                "explorer for model structure, a training dashboard, and "
                "preferences. When Textual is unavailable or the terminal is "
                "not interactive, a plain overview is printed."
            ),
            sections=(
                HelpSection(
                    key="views",
                    title="Studio views",
                    items=(
                        "qwan studio graph [MODEL] — graph nodes, edges, tensor wiring.",
                        "qwan studio explorer [MODEL] — sections, tokenizer, indexes.",
                        "qwan studio train — training metrics and controls.",
                        "qwan studio settings — themes, motion, and layout preferences.",
                    ),
                ),
            ),
            examples=(
                example("qwan studio"),
                example("qwan studio --model model.qbin"),
                example("qwan studio graph model.qbin --json"),
            ),
            tips=(
                "Studio state is local to the workspace and never overwrites model banks.",
                "Use --no-tui to print the overview in scripts.",
            ),
            related_commands=("studio", "studio graph", "studio explorer", "studio train", "studio settings"),
            related_topics=("keyboard", "themes", "runtime"),
            see_also=("qwan studio", "qwan studio graph"),
            order=98,
        ),
    )
    return tuple(topics)


TOPIC_NAMES: Tuple[str, ...] = tuple(topic.name for topic in builtin_topics())
