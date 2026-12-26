"""Run 3 A38: QWAN Studio project home view package.

Public integration surface
--------------------------

* Models / discovery (stdlib only):
  :class:`ProjectViewModel`, :class:`ProjectSnapshot`, :class:`ProjectRoot`,
  :func:`discover_project_root`, :func:`build_project_snapshot`,
  :func:`build_quick_actions`, :class:`PollingFileWatcher`,
  :class:`JobStatusHooks`, :class:`WatchHooks`.
* Config editing: :class:`QwanJsonDocument`, :func:`load_project_config`,
  :func:`apply_config_edit`, :class:`ConfigEditError`.
* Renderers: :func:`render_project_plain`, :func:`render_project_rich`,
  :func:`render_project_json`, :func:`build_project_payload`.
* Textual UI (resolved lazily so importing works without Textual):
  :class:`ProjectHomeView`, :class:`ProjectHomeScreen`,
  :class:`ProjectHomeApp`, :func:`create_view`, :func:`build_view`,
  :func:`make_view`, :func:`create_studio_view`, :class:`StudioView`.
* Standalone CLI: :func:`main` / ``python -m studio.views.project``.
"""

from __future__ import annotations

from typing import Any

from .actions import (
    CommandContract,
    CommandExecutionError,
    CommandResult,
    CommandRunner,
    QuickAction,
    action_by_id,
    build_quick_actions,
)
from .config import (
    ConfigEditError,
    QwanJsonDocument,
    apply_config_edit,
    dependency_values,
    format_value,
    load_project_config,
    parse_literal,
    validate_against_schema,
)
from .discovery import (
    build_filetree,
    build_project_snapshot,
    collect_adapters,
    collect_activity,
    collect_corpus_stats,
    collect_index_status,
    collect_jobs,
    collect_models,
    collect_traces,
    discover_project_root,
    find_file_node,
    iter_file_nodes,
)
from .hooks import JobStatusHooks, JobTransition, WatchHooks
from .models import (
    ACTIVE_JOB_STATES,
    DEFAULT_PROJECT_CONFIG,
    LEGACY_PROJECT_CONFIG,
    PROJECT_MARKERS,
    TERMINAL_JOB_STATES,
    AdapterEntry,
    ActivityEntry,
    ConfigFieldSummary,
    ConfigSummary,
    CorpusStats,
    DatasetSummary,
    FileNode,
    FileSignature,
    IndexStatus,
    JobState,
    JobStatus,
    ModelEntry,
    ProjectRoot,
    ProjectSnapshot,
    ProjectStatus,
    TraceEntry,
    flatten_tree_count,
    human_size,
    human_timestamp,
    normalize_job_state,
    parse_timestamp,
)
from .render import (
    build_project_payload,
    markup_actions_panel,
    markup_activity_panel,
    markup_adapters_panel,
    markup_config_panel,
    markup_corpus_panel,
    markup_header,
    markup_index_panel,
    markup_jobs_panel,
    markup_logs_panel,
    markup_models_panel,
    markup_preview_panel,
    markup_traces_panel,
    markup_tree_panel,
    render_actions_plain,
    render_activity_plain,
    render_adapters_plain,
    render_config_plain,
    render_corpus_plain,
    render_header_plain,
    render_index_plain,
    render_jobs_plain,
    render_models_plain,
    render_project_json,
    render_project_plain,
    render_project_rich,
    render_traces_plain,
    render_tree_plain,
)
from .state import ActionOutcome, FilePreview, ProjectViewModel
from .watcher import (
    DEFAULT_IGNORED_DIRS,
    ChangeKind,
    FileWatcher,
    PollingFileWatcher,
    WatchEvent,
    diff_signatures,
    make_watcher,
)

__version__ = "1.0.0"

#: Symbols served lazily from :mod:`studio.views.project.view` on first access.
_UI_EXPORTS = frozenset(
    {
        "PROJECT_CSS",
        "TEXTUAL_AVAILABLE",
        "ActionPromptScreen",
        "ProjectHomeApp",
        "ProjectHomeScreen",
        "ProjectHomeView",
        "StudioView",
        "build_view",
        "create_studio_view",
        "create_view",
        "make_view",
        "run_standalone",
        "studio_view",
    }
)


def __getattr__(name: str) -> Any:
    if name in _UI_EXPORTS:
        from . import view as _view

        value = getattr(_view, name)
        globals()[name] = value
        return value
    if name == "main":
        from .app import main

        globals()[name] = main
        return main
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_UI_EXPORTS) | {"main"})


__all__ = [
    "ACTIVE_JOB_STATES",
    "DEFAULT_IGNORED_DIRS",
    "DEFAULT_PROJECT_CONFIG",
    "LEGACY_PROJECT_CONFIG",
    "PROJECT_MARKERS",
    "PROJECT_CSS",
    "TERMINAL_JOB_STATES",
    "TEXTUAL_AVAILABLE",
    "ActionOutcome",
    "ActionPromptScreen",
    "ActivityEntry",
    "AdapterEntry",
    "ChangeKind",
    "CommandContract",
    "CommandExecutionError",
    "CommandResult",
    "CommandRunner",
    "ConfigEditError",
    "ConfigFieldSummary",
    "ConfigSummary",
    "CorpusStats",
    "DatasetSummary",
    "FileNode",
    "FilePreview",
    "FileSignature",
    "FileWatcher",
    "IndexStatus",
    "JobState",
    "JobStatus",
    "JobStatusHooks",
    "JobTransition",
    "ModelEntry",
    "PollingFileWatcher",
    "ProjectHomeApp",
    "ProjectHomeScreen",
    "ProjectHomeView",
    "ProjectRoot",
    "ProjectSnapshot",
    "ProjectStatus",
    "ProjectViewModel",
    "QwanJsonDocument",
    "QuickAction",
    "StudioView",
    "TraceEntry",
    "WatchEvent",
    "WatchHooks",
    "__version__",
    "action_by_id",
    "apply_config_edit",
    "build_filetree",
    "build_project_payload",
    "build_project_snapshot",
    "build_quick_actions",
    "build_view",
    "collect_activity",
    "collect_adapters",
    "collect_corpus_stats",
    "collect_index_status",
    "collect_jobs",
    "collect_models",
    "collect_traces",
    "create_studio_view",
    "create_view",
    "dependency_values",
    "diff_signatures",
    "discover_project_root",
    "find_file_node",
    "flatten_tree_count",
    "format_value",
    "human_size",
    "human_timestamp",
    "iter_file_nodes",
    "load_project_config",
    "main",
    "make_view",
    "make_watcher",
    "markup_actions_panel",
    "markup_activity_panel",
    "markup_adapters_panel",
    "markup_config_panel",
    "markup_corpus_panel",
    "markup_header",
    "markup_index_panel",
    "markup_jobs_panel",
    "markup_logs_panel",
    "markup_models_panel",
    "markup_preview_panel",
    "markup_traces_panel",
    "markup_tree_panel",
    "normalize_job_state",
    "parse_literal",
    "parse_timestamp",
    "render_actions_plain",
    "render_activity_plain",
    "render_adapters_plain",
    "render_config_plain",
    "render_corpus_plain",
    "render_header_plain",
    "render_index_plain",
    "render_jobs_plain",
    "render_models_plain",
    "render_project_json",
    "render_project_plain",
    "render_project_rich",
    "render_traces_plain",
    "render_tree_plain",
    "run_standalone",
    "studio_view",
    "validate_against_schema",
]
