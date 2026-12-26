"""QWAN shell completion subsystem.

Public API
----------

* Specification model: :class:`CompletionSpec`, :class:`CommandSpec`,
  :class:`OptionSpec`, :class:`ArgumentSpec`, :class:`CompletionCandidate`.
* Engine: :class:`CompletionEngine` and :func:`complete`.
* Providers: :class:`ProviderRegistry`, :func:`discover_model_names`,
  :func:`discover_themes`, :func:`load_config_keys`, :func:`complete_paths`.
* Shell generators: :func:`generate_script`, :func:`generate_bash`,
  :func:`generate_zsh`, :func:`generate_fish`, :func:`generate_powershell`.
* Installer / command handler: :func:`init_completions`,
  :func:`run_completions_command`, :func:`install_rc_block`.
* Registry integration: :class:`CommandRegistry`, :func:`spec_from_registry`.
* Caching: :class:`CompletionCache`, :class:`TTLCache`.
"""

from __future__ import annotations

from .builtins import build_default_spec
from .cache import (
    DEFAULT_CACHE,
    CacheStats,
    CompletionCache,
    TTLCache,
    digest_spec,
)
from .callback import run_completion_callback
from .engine import CompletionEngine, complete
from .generators import (
    complete_script,
    completion_file_name,
    generate_all,
    generate_bash,
    generate_fish,
    generate_powershell,
    generate_script,
    generate_zsh,
    write_script,
)
from .installer import (
    InitResult,
    MARKER_END,
    MARKER_START,
    completion_script_path,
    detect_shell,
    init_completions,
    install_rc_block,
    rc_snippet,
    run_completions_command,
    shell_rc_path,
    source_snippet,
)
from .model import (
    ArgumentSpec,
    CommandSpec,
    CompletionCandidate,
    CompletionContext,
    CompletionRequest,
    CompletionResult,
    CompletionSpec,
    OptionSpec,
    coerce_candidates,
)
from .providers import (
    DEFAULT_CONFIG_KEYS,
    DEFAULT_PROVIDERS,
    DEFAULT_THEMES,
    ProviderRegistry,
    complete_paths,
    discover_model_names,
    discover_themes,
    load_config_keys,
)
from .quoting import (
    QuotingError,
    format_candidate_line,
    normalize_shell,
    parse_candidate_line,
    quote_bash,
    quote_fish,
    quote_for_shell,
    quote_posix,
    quote_powershell,
    quote_zsh,
    sanitize_description,
)
from .registry import (
    CommandRegistry,
    command_spec_from_object,
    merge_specs,
    spec_from_registry,
)

__version__ = "1.0.0"

__all__ = [
    "ArgumentSpec",
    "CacheStats",
    "CommandRegistry",
    "CommandSpec",
    "CompletionCandidate",
    "CompletionCache",
    "CompletionContext",
    "CompletionEngine",
    "CompletionRequest",
    "CompletionResult",
    "CompletionSpec",
    "DEFAULT_CACHE",
    "DEFAULT_CONFIG_KEYS",
    "DEFAULT_PROVIDERS",
    "DEFAULT_THEMES",
    "InitResult",
    "MARKER_END",
    "MARKER_START",
    "OptionSpec",
    "ProviderRegistry",
    "QuotingError",
    "TTLCache",
    "build_default_spec",
    "coerce_candidates",
    "command_spec_from_object",
    "complete",
    "complete_paths",
    "complete_script",
    "completion_file_name",
    "completion_script_path",
    "detect_shell",
    "digest_spec",
    "discover_model_names",
    "discover_themes",
    "format_candidate_line",
    "generate_all",
    "generate_bash",
    "generate_fish",
    "generate_powershell",
    "generate_script",
    "generate_zsh",
    "init_completions",
    "install_rc_block",
    "load_config_keys",
    "merge_specs",
    "normalize_shell",
    "parse_candidate_line",
    "quote_bash",
    "quote_fish",
    "quote_for_shell",
    "quote_posix",
    "quote_powershell",
    "quote_zsh",
    "rc_snippet",
    "run_completion_callback",
    "run_completions_command",
    "sanitize_description",
    "shell_rc_path",
    "source_snippet",
    "spec_from_registry",
    "write_script",
]
