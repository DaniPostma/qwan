"""Dynamic completion providers for models, paths, config keys, and themes."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from .model import (
    ArgumentSpec,
    CommandSpec,
    CompletionCandidate,
    CompletionRequest,
    CompletionSpec,
    OptionSpec,
    coerce_candidates,
)

Provider = Callable[[CompletionRequest], Iterable[Any]]

MODEL_EXTENSIONS = (
    ".qbin",
    ".qwan",
    ".qmodel",
    ".gguf",
    ".onnx",
    ".safetensors",
    ".bin",
    ".pt",
    ".pth",
    ".json",
)
MODEL_MARKERS = ("config.json", "tokenizer.json", "model.qbin", "model.qwan")

DEFAULT_CONFIG_KEYS: tuple[tuple[str, str], ...] = (
    ("model", "Default model path or name"),
    ("model.name", "Default model name"),
    ("model.path", "Default model artifact path"),
    ("model.quantization", "Preferred quantization"),
    ("runtime.backend", "Compute backend"),
    ("runtime.device", "Device used for execution"),
    ("runtime.threads", "Worker thread count"),
    ("runtime.memory_limit", "Runtime memory limit"),
    ("runtime.context_length", "Default context window"),
    ("runtime.cache_dir", "KV/compile cache directory"),
    ("train.dataset", "Default training dataset"),
    ("train.epochs", "Default number of epochs"),
    ("train.batch_size", "Default training batch size"),
    ("train.learning_rate", "Default learning rate"),
    ("train.optimizer", "Default optimizer"),
    ("train.seed", "Random seed"),
    ("train.checkpoint_dir", "Checkpoint output directory"),
    ("inference.temperature", "Sampling temperature"),
    ("inference.top_p", "Nucleus sampling probability"),
    ("inference.top_k", "Top-k sampling limit"),
    ("inference.max_tokens", "Maximum generated tokens"),
    ("inference.seed", "Inference random seed"),
    ("chat.system_prompt", "Default chat system prompt"),
    ("chat.theme", "TUI theme name"),
    ("ui.theme", "TUI theme name"),
    ("ui.color", "Enable or disable color output"),
    ("ui.quiet", "Suppress non-essential output"),
    ("ui.verbose", "Enable verbose logging"),
    ("ui.log_level", "Logging verbosity"),
    ("paths.models", "Model search directory"),
    ("paths.data", "Dataset directory"),
    ("paths.output", "Default output directory"),
    ("paths.cache", "Cache directory"),
    ("theme", "Active interface theme"),
    ("device", "Execution device"),
    ("backend", "Execution backend"),
    ("threads", "Execution thread count"),
    ("seed", "Default random seed"),
    ("temperature", "Default sampling temperature"),
    ("top_p", "Default nucleus sampling probability"),
    ("top_k", "Default top-k sampling limit"),
    ("max_tokens", "Default token limit"),
    ("context_length", "Default context length"),
    ("system_prompt", "Default system prompt"),
    ("output", "Default output path"),
    ("format", "Default output format"),
    ("quiet", "Suppress non-essential output"),
    ("verbose", "Enable verbose logging"),
    ("color", "Enable or disable color"),
    ("json", "Emit JSON output"),
)

DEFAULT_THEMES: tuple[tuple[str, str], ...] = (
    ("default", "Default QWAN theme"),
    ("dark", "Dark terminal theme"),
    ("light", "Light terminal theme"),
    ("high-contrast", "High contrast theme"),
    ("solarized-dark", "Solarized dark theme"),
    ("solarized-light", "Solarized light theme"),
    ("nord", "Nord theme"),
    ("monokai", "Monokai theme"),
    ("dracula", "Dracula theme"),
    ("gruvbox", "Gruvbox theme"),
    ("midnight", "Midnight theme"),
    ("paper", "Paper theme"),
    ("ocean", "Ocean theme"),
    ("forest", "Forest theme"),
)


def _candidate(value: str, description: str, kind: str, *, nospace: bool = False) -> CompletionCandidate:
    return CompletionCandidate(
        value=value,
        description=description,
        kind=kind,
        nospace=nospace,
    )


def _is_hidden_name(name: str) -> bool:
    return name.startswith(".") and name not in (".", "..")


def complete_paths(
    request: CompletionRequest,
    *,
    files: bool = True,
    directories: bool = True,
    description: bool = False,
    glob_hidden: bool | None = None,
) -> list[CompletionCandidate]:
    """Complete filesystem paths relative to the completion working directory."""
    prefix = request.prefix or ""
    kind = request.kind if request.kind in ("file", "files", "dir", "dirs", "directory", "directories") else "path"
    if kind in ("file", "files"):
        directories = False
        files = True
    elif kind in ("dir", "dirs", "directory", "directories"):
        files = False
        directories = True

    if prefix == "":
        list_prefix = ""
        dir_part = ""
        base_part = ""
    elif prefix.startswith("~") and "/" not in prefix and os.sep not in prefix:
        expanded_home = os.path.expanduser(prefix)
        if expanded_home != prefix and os.path.isdir(expanded_home):
            dir_part = prefix + "/"
            base_part = ""
            list_prefix = dir_part
        else:
            dir_part = ""
            base_part = prefix
            list_prefix = ""
    elif prefix.endswith(("/", os.sep)):
        dir_part = prefix
        base_part = ""
        list_prefix = prefix
    else:
        sep_index = max(prefix.rfind("/"), prefix.rfind(os.sep))
        if sep_index >= 0:
            dir_part = prefix[: sep_index + 1]
            base_part = prefix[sep_index + 1 :]
            list_prefix = dir_part
        else:
            dir_part = ""
            base_part = prefix
            list_prefix = ""

    expanded_dir = os.path.expanduser(dir_part) if dir_part else "."
    if not os.path.isabs(expanded_dir):
        expanded_dir = os.path.join(request.cwd or os.getcwd(), expanded_dir)
    list_path = expanded_dir if dir_part else expanded_dir

    show_hidden = base_part.startswith(".") if glob_hidden is None else glob_hidden
    try:
        with os.scandir(list_path) as entries:
            dir_entries = sorted(entries, key=lambda entry: entry.name.casefold())
    except OSError:
        return []

    results: list[CompletionCandidate] = []
    for entry in dir_entries:
        name = entry.name
        if not show_hidden and _is_hidden_name(name) and not base_part.startswith("."):
            continue
        if base_part and not name.startswith(base_part):
            if os.name == "nt":
                if not name.casefold().startswith(base_part.casefold()):
                    continue
            else:
                continue
        try:
            is_dir = entry.is_dir(follow_symlinks=True)
            is_file = entry.is_file(follow_symlinks=True)
        except OSError:
            continue
        if is_dir and not directories:
            continue
        if is_file and not files:
            continue
        if not is_dir and not is_file:
            continue
        value = list_prefix + name
        if is_dir:
            value += "/"
        description_text = ""
        if description:
            description_text = "directory" if is_dir else "file"
        elif request.kind in ("dir", "directory", "directories") and is_dir:
            description_text = "directory"
        results.append(
            CompletionCandidate(
                value=value,
                description=description_text,
                kind="directory" if is_dir else "file",
                nospace=is_dir,
            )
        )
    return results


def _model_roots(request: CompletionRequest, extra_roots: Iterable[str] | None = None) -> list[Path]:
    roots: list[Path] = []
    if extra_roots:
        for value in extra_roots:
            if value:
                roots.append(Path(os.path.expanduser(str(value))))
    for env_name in ("QWAN_MODELS_DIR", "QWAN_MODEL_DIR", "QWAN_MODEL_PATH"):
        env_value = os.environ.get(env_name)
        if not env_value:
            continue
        if env_name == "QWAN_MODEL_PATH":
            parts = env_value.split(os.pathsep)
        else:
            parts = [env_value]
        for part in parts:
            if part:
                roots.append(Path(os.path.expanduser(part)))
    cwd = Path(request.cwd or os.getcwd())
    roots.extend(
        [
            cwd / "models",
            cwd / ".qwan" / "models",
            cwd / "model",
            Path.home() / ".qwan" / "models",
        ]
    )

    unique: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        try:
            key = str(root.resolve())
        except OSError:
            key = str(root)
        if key in seen:
            continue
        seen.add(key)
        if root.is_dir():
            unique.append(root)
    return unique


def discover_model_names(
    request: CompletionRequest,
    *,
    roots: Iterable[str] | None = None,
    max_depth: int = 4,
    limit: int = 500,
) -> list[CompletionCandidate]:
    """Discover local model artifacts under configured and project roots."""
    cwd = Path(request.cwd or os.getcwd())
    try:
        cwd_resolved = cwd.resolve()
    except OSError:
        cwd_resolved = cwd
    seen: set[str] = set()
    results: list[CompletionCandidate] = []
    for root in _model_roots(request, roots):
        root_depth = len(root.parts)
        for current, dirnames, filenames in os.walk(root, followlinks=False):
            current_path = Path(current)
            depth = len(current_path.parts) - root_depth
            if depth >= max_depth:
                dirnames[:] = []
            dirnames[:] = [
                name
                for name in dirnames
                if not _is_hidden_name(name) and name not in ("dataset", "datasets", "build", "compiled")
            ]
            lower_files = {name.lower() for name in filenames}
            marker = any(name in lower_files for name in MODEL_MARKERS)
            for filename in sorted(filenames):
                if _is_hidden_name(filename):
                    continue
                suffix = Path(filename).suffix.lower()
                if suffix not in MODEL_EXTENSIONS and not marker:
                    continue
                path = current_path / filename
                try:
                    resolved = path.resolve()
                except OSError:
                    resolved = path
                try:
                    value = str(resolved.relative_to(cwd_resolved))
                except ValueError:
                    try:
                        value = str(path.relative_to(cwd))
                    except ValueError:
                        value = str(path)
                if value.startswith("." + os.sep):
                    value = value[2:]
                if value in seen:
                    continue
                seen.add(value)
                results.append(
                    CompletionCandidate(
                        value=value,
                        description="local model",
                        kind="model",
                    )
                )
                if len(results) >= limit:
                    results.sort(key=lambda candidate: candidate.sort_key)
                    return results
    results.sort(key=lambda candidate: candidate.sort_key)
    return results


def _schema_keys_from_file(path: Path) -> list[tuple[str, str]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    found: list[tuple[str, str]] = []

    def visit(node: Any, prefix: str = "") -> None:
        if isinstance(node, Mapping):
            props = node.get("properties")
            if isinstance(props, Mapping):
                for key, value in props.items():
                    dotted = f"{prefix}.{key}" if prefix else str(key)
                    description = ""
                    if isinstance(value, Mapping):
                        description = str(value.get("description", "") or value.get("title", "") or "")
                    found.append((dotted, description or "config key"))
                    visit(value, dotted)
            for key, value in node.items():
                if key not in ("properties",):
                    continue
                visit(value, prefix)
        elif isinstance(node, list):
            for value in node:
                visit(value, prefix)

    visit(data)
    return found


def load_config_keys(request: CompletionRequest, extra_keys: Iterable[Any] | None = None) -> list[CompletionCandidate]:
    entries: dict[str, str] = {key: description for key, description in DEFAULT_CONFIG_KEYS}
    cwd = Path(request.cwd or os.getcwd())
    for relative in (".qwan/config.schema.json", "config/config.schema.json", "qwan.config.schema.json"):
        for key, description in _schema_keys_from_file(cwd / relative):
            entries[key] = description
    if extra_keys:
        for item in extra_keys:
            if isinstance(item, (tuple, list)) and len(item) >= 2:
                entries[str(item[0])] = str(item[1])
            elif isinstance(item, Mapping):
                for key, value in item.items():
                    entries[str(key)] = str(value or "config key")
            else:
                entries[str(item)] = "config key"
    results: list[CompletionCandidate] = []
    for key in sorted(entries):
        results.append(
            CompletionCandidate(
                value=key,
                description=entries[key] or "config key",
                kind="config_key",
            )
        )
    return results


def _theme_items_from_candidate(value: Any) -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    if isinstance(value, str):
        items.append((value, "theme"))
    elif isinstance(value, Mapping):
        for key, item in value.items():
            if isinstance(item, Mapping):
                description = str(item.get("description", "") or item.get("label", "") or "theme")
            else:
                description = str(getattr(item, "description", "") or getattr(item, "label", "") or "theme")
            items.append((str(key), description))
    elif isinstance(value, (list, tuple, set)):
            elif isinstance(item, (list, tuple)) and len(item) >= 2 and isinstance(item[0], str):
                items.append((item[0], str(item[1]) or "theme"))
            elif isinstance(item, (list, tuple)) and item and isinstance(item[0], str):
                items.append((item[0], "theme"))
            elif isinstance(item, (list, tuple, set)):
                for sub in item:
                    if isinstance(sub, str):
                        items.append((sub, "theme"))
                    else:
                        name = getattr(sub, "name", None) or getattr(sub, "id", None)
                        if name:
                            description = str(getattr(sub, "description", "") or "theme")
                            items.append((str(name), description))
    return items


def discover_themes(extra_themes: Iterable[Any] | None = None) -> list[CompletionCandidate]:
    """Discover available TUI themes, probing the design package when present."""
    entries: dict[str, str] = {name: description for name, description in DEFAULT_THEMES}
    for module_name in ("design.themes", "design.themes.registry", "design.themes.builtin"):
        module = sys.modules.get(module_name)
        if module is None:
            try:
                __import__(module_name)
                module = sys.modules.get(module_name)
            except Exception:
                module = None
        if module is None:
            continue
        for attr in ("THEMES", "BUILTIN_THEMES", "DEFAULT_THEMES", "registry", "REGISTRY"):
            if not hasattr(module, attr):
                continue
            value = getattr(module, attr)
            if callable(value) and attr.lower() == "registry":
                try:
                    value = value()
                except Exception:
                    continue
            for name, description in _theme_items_from_candidate(value):
                if name:
                    entries[name] = description
        for func_name in ("list_themes", "available_themes", "get_themes", "theme_names"):
            func = getattr(module, func_name, None)
            if callable(func):
                try:
                    value = func()
                except Exception:
                    continue
                for name, description in _theme_items_from_candidate(value):
                    if name:
                        entries[name] = description
    if extra_themes:
        for name, description in _theme_items_from_candidate(list(extra_themes)):
            entries[name] = description
    results = [
        CompletionCandidate(value=name, description=description, kind="theme")
        for name, description in entries.items()
    ]
    results.sort(key=lambda candidate: candidate.sort_key)
    return results


def complete_commands_provider(request: CompletionRequest) -> list[CompletionCandidate]:
    spec = request.spec
    if spec is None:
        return []
    if request.command is not None:
        commands = list(request.command.subcommands.values())
    else:
        commands = list(spec.commands.values())
    return [
        CompletionCandidate(
            value=command.name,
            description=command.description,
            kind="command",
        )
        for command in sorted(commands, key=lambda item: item.name.casefold())
        if not command.hidden
    ]


def complete_flags_provider(request: CompletionRequest) -> list[CompletionCandidate]:
    results: list[CompletionCandidate] = []
    spec = request.spec
    if spec is not None:
        for option in spec.global_options:
            if not option.hidden:
                results.append(
                    CompletionCandidate(
                        value=option.name,
                        description=option.description,
                        kind="flag",
                    )
                )
    if request.command is not None:
        for option in request.command.options:
            if not option.hidden:
                results.append(
                    CompletionCandidate(
                        value=option.name,
                        description=option.description,
                        kind="flag",
                    )
                )
    return results


def complete_choices_provider(request: CompletionRequest) -> list[CompletionCandidate]:
    choices: tuple[str, ...] = ()
    if request.option is not None:
        choices = request.option.choices
    elif request.argument is not None:
        choices = request.argument.choices
    description = ""
    if request.option is not None:
        description = request.option.description
    elif request.argument is not None:
        description = request.argument.description
    return [
        CompletionCandidate(value=choice, description=description, kind="choice")
        for choice in choices
    ]


class ProviderRegistry:
    """Registry of dynamic completion providers keyed by value kind."""

    def __init__(self) -> None:
        self._providers: dict[str, Provider] = {}
        self._aliases: dict[str, str] = {
            "model": "model",
            "models": "model",
            "path": "path",
            "paths": "path",
            "file": "file",
            "files": "file",
            "dir": "directory",
            "dirs": "directory",
            "directory": "directory",
            "directories": "directory",
            "config": "config_key",
            "config-key": "config_key",
            "config_key": "config_key",
            "config-keys": "config_key",
            "config_keys": "config_key",
            "theme": "theme",
            "themes": "theme",
            "command": "command",
            "commands": "command",
            "subcommand": "command",
            "subcommands": "command",
            "flag": "flag",
            "flags": "flag",
            "option": "flag",
            "options": "flag",
            "choice": "choice",
            "choices": "choice",
            "value": "value",
        }
        self.register("model", self._complete_models)
        self.register("path", self._complete_path)
        self.register("file", self._complete_file)
        self.register("directory", self._complete_directory)
        self.register("config_key", self._complete_config_key)
        self.register("theme", self._complete_theme)
        self.register("command", complete_commands_provider)
        self.register("flag", complete_flags_provider)
        self.register("choice", complete_choices_provider)
        self.register("value", lambda request: [])
        self.model_roots: tuple[str, ...] | None = None
        self.extra_config_keys: tuple[Any, ...] | None = None
        self.extra_themes: tuple[Any, ...] | None = None

    def register(self, kind: str, provider: Provider, *, aliases: Iterable[str] = ()) -> None:
        canonical = self._aliases.get(kind.lower(), kind.lower())
        self._providers[canonical] = provider
        self._aliases[kind.lower()] = canonical
        for alias in aliases:
            self._aliases[str(alias).lower()] = canonical

    def canonical_kind(self, kind: str) -> str:
        lowered = (kind or "value").lower()
        return self._aliases.get(lowered, lowered)

    def provider_for(self, kind: str) -> Provider | None:
        canonical = self.canonical_kind(kind)
        return self._providers.get(canonical)

    def complete(self, kind: str, request: CompletionRequest) -> list[CompletionCandidate]:
        provider = self.provider_for(kind)
        if provider is None:
            return []
        try:
            items = provider(request)
        except Exception:
            return []
        if items is None:
            return []
        return coerce_candidates(items, kind=request.kind or kind)

    def _complete_models(self, request: CompletionRequest) -> list[CompletionCandidate]:
        return discover_model_names(request, roots=self.model_roots)

    def _complete_path(self, request: CompletionRequest) -> list[CompletionCandidate]:
        return complete_paths(request)

    def _complete_file(self, request: CompletionRequest) -> list[CompletionCandidate]:
        return complete_paths(request, files=True, directories=False)

    def _complete_directory(self, request: CompletionRequest) -> list[CompletionCandidate]:
        return complete_paths(request, files=False, directories=True)

    def _complete_config_key(self, request: CompletionRequest) -> list[CompletionCandidate]:
        return load_config_keys(request, extra_keys=self.extra_config_keys)

    def _complete_theme(self, request: CompletionRequest) -> list[CompletionCandidate]:
        return discover_themes(self.extra_themes)


DEFAULT_PROVIDERS = ProviderRegistry()
