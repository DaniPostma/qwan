"""QWAN ``config`` command package.

Public entry points::

    from commands.config import run, main
    exit_code = run(["get", "chat.temperature", "--json"])

    # or attach to an existing argparse subparsers object:
    from commands.config import add_config_parser
    parser = add_config_parser(subparsers)

Modules:

* :mod:`.schema` — registry, types/defaults/choices/env mapping, validation.
* :mod:`.paths` — platform/project/user/system path discovery.
* :mod:`.layered` — layer resolution and precedence traces.
* :mod:`.io` — TOML/JSON parsing, canonical writing, atomic save, comments.
* :mod:`.operations` — get/set/unset/list/validate/diff/edit backends.
* :mod:`.output` — JSON, plain, and Rich renderers.
* :mod:`.tui` — custom Textual editor with schema hints/diagnostics/diff.
* :mod:`.cli` — argparse wiring and dispatch.
"""

from __future__ import annotations

from .cli import (
    EPILOG,
    PROG,
    add_config_parser,
    build_parser,
    main,
    register,
    run,
)
from .errors import (
    ConfigError,
    ConfigIOError,
    ConfigKeyError,
    ConfigParseError,
    ConfigTuiError,
    ConfigValidationError,
    Diagnostic,
)
from .io import (
    ConfigDocument,
    apply_key_changes,
    atomic_write_text,
    read_config_document,
    render_document,
    render_json_document,
    render_toml_document,
)
from .layered import ConfigLoader, Contribution, Resolution, ResolvedValue
from .operations import (
    diff_configs,
    edit_target,
    get_value,
    list_profiles,
    list_values,
    schema_info,
    set_value,
    unset_value,
    validate_config,
)
from .paths import (
    FILE_LAYERS,
    LAYERS,
    SCOPES,
    ConfigPaths,
    discover_paths,
    find_project_config,
    infer_format,
    system_config_path,
    user_config_path,
)
from .schema import (
    DEFAULT_SCHEMA,
    ConfigSchema,
    FieldSpec,
    SectionSpec,
    build_default_schema,
    get_schema,
)
from .tui import run_editor, tui_available
from .output import OutputView, emit, emit_error

__version__ = "1.0.0"
COMMAND = "config"

__all__ = [
    "COMMAND",
    "ConfigDocument",
    "ConfigError",
    "ConfigIOError",
    "ConfigKeyError",
    "ConfigLoader",
    "ConfigParseError",
    "ConfigPaths",
    "ConfigSchema",
    "ConfigTuiError",
    "ConfigValidationError",
    "Contribution",
    "DEFAULT_SCHEMA",
    "Diagnostic",
    "EPILOG",
    "FILE_LAYERS",
    "FieldSpec",
    "LAYERS",
    "OutputView",
    "PROG",
    "Resolution",
    "ResolvedValue",
    "SCOPES",
    "SectionSpec",
    "add_config_parser",
    "__version__",
    "apply_key_changes",
    "atomic_write_text",
    "build_default_schema",
    "build_parser",
    "diff_configs",
    "discover_paths",
    "edit_target",
    "emit",
    "emit_error",
    "find_project_config",
    "get_schema",
    "get_value",
    "infer_format",
    "list_profiles",
    "list_values",
    "main",
    "read_config_document",
    "register",
    "render_document",
    "render_json_document",
    "render_toml_document",
    "run",
    "run_editor",
    "schema_info",
    "set_value",
    "system_config_path",
    "tui_available",
    "unset_value",
    "user_config_path",
    "validate_config",
]
