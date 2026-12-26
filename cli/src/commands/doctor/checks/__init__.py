"""Built-in doctor checks and their registration."""

from __future__ import annotations

from ..models import Severity
from ..registry import CheckRegistry

from .configuration import (
    check_config_files,
    check_config_permissions,
    check_env_vars,
)
from .install import (
    check_disk_space,
    check_install_health,
    check_network_optional,
    check_path_environment,
)
from .native import check_model_dirs, check_native_binaries
from .precedence import (
    check_binary_precedence,
    check_config_precedence,
    check_env_precedence,
)
from .python_env import (
    check_python_version,
    check_rich,
    check_textual,
    check_toml_parser,
)
from .qbin import check_qbin_integrity
from .selfcheck import check_framework
from .terminal import check_terminal_capabilities


def register_builtin_checks(registry: CheckRegistry) -> CheckRegistry:
    """Register every built-in check with deterministic ordering."""

    entries = [
        # id, fn, title, category, order, tags, description
        (
            "python.version",
            check_python_version,
            "Python version",
            "runtime",
            10,
            ("runtime",),
            "Interpreter version and minimum supported Python version",
        ),
        (
            "deps.rich",
            check_rich,
            "Rich availability",
            "dependencies",
            20,
            ("deps", "output"),
            "Rich availability for structured plain output",
        ),
        (
            "deps.textual",
            check_textual,
            "Textual availability",
            "dependencies",
            30,
            ("deps", "tui"),
            "Textual availability for the interactive doctor TUI",
        ),
        (
            "deps.toml",
            check_toml_parser,
            "TOML parser availability",
            "dependencies",
            40,
            ("deps", "config"),
            "tomllib/tomli availability for configuration parsing",
        ),
        (
            "terminal.capabilities",
            check_terminal_capabilities,
            "Terminal capabilities",
            "terminal",
            50,
            ("terminal", "ui"),
            "Color, unicode, truecolor, and TERM capability detection",
        ),
        (
            "config.files",
            check_config_files,
            "Configuration files",
            "configuration",
            60,
            ("config",),
            "Config file discovery, TOML parsing, and key validation",
        ),
        (
            "config.permissions",
            check_config_permissions,
            "Configuration permissions",
            "configuration",
            70,
            ("config", "security"),
            "Read/write permissions and world-writable config detection",
        ),
        (
            "env.vars",
            check_env_vars,
            "Environment variables",
            "configuration",
            80,
            ("env", "config"),
            "QWAN_* and color-related environment variable validation",
        ),
        (
            "binaries.native",
            check_native_binaries,
            "Native binaries",
            "native",
            90,
            ("binaries", "native"),
            "Discovery and validation of qwan-compile, qwan-run, and qwan-train",
        ),
        (
            "models.dirs",
            check_model_dirs,
            "Model directories",
            "models",
            100,
            ("models",),
            "Model directory presence, readability, and contents",
        ),
        (
            "qbin.integrity",
            check_qbin_integrity,
            "qbin integrity",
            "models",
            110,
            ("qbin", "models", "integrity"),
            "Structural and checksum validation of discovered qbin v2 files",
        ),
        (
            "install.health",
            check_install_health,
            "Install health",
            "install",
            120,
            ("install",),
            "Source/installed layout, headers, library, and console entry point",
        ),
        (
            "path.environment",
            check_path_environment,
            "PATH environment",
            "install",
            130,
            ("install", "path"),
            "PATH well-formedness and qwan executable resolution",
        ),
        (
            "disk.space",
            check_disk_space,
            "Disk space",
            "resources",
            140,
            ("resources", "disk"),
            "Free space and writability for workspace, home, temp, and model dirs",
        ),
        (
            "network.optional",
            check_network_optional,
            "Network (optional)",
            "network",
            150,
            ("network", "optional"),
            "Opt-in loopback-only network sanity check",
        ),
        (
            "precedence.binary",
            check_binary_precedence,
            "Binary resolution precedence",
            "precedence",
            160,
            ("precedence", "binaries"),
            "Detect shadowed qwan binaries across QWAN_BIN_DIR, PATH, and repo build",
        ),
        (
            "precedence.config",
            check_config_precedence,
            "Configuration precedence",
            "precedence",
            170,
            ("precedence", "config"),
            "Detect conflicts across explicit, project, repo, user config and env",
        ),
        (
            "precedence.env",
            check_env_precedence,
            "Environment precedence",
            "precedence",
            180,
            ("precedence", "env"),
            "Detect conflicting environment overrides",
        ),
        (
            "doctor.framework",
            check_framework,
            "Doctor framework self-check",
            "framework",
            190,
            ("framework",),
            "Verify registry integrity, CRC32C self-test, precedence, and serialization",
        ),
    ]
    for check_id, fn, title, category, order, tags, description in entries:
        registry.register(
            check_id,
            fn,
            title=title,
            category=category,
            description=description,
            order=order,
            tags=tags,
            default_severity=Severity.FAIL,
        )
    return registry


__all__ = ["register_builtin_checks"]
