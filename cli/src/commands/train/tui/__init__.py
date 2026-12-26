"""QWAN ``qwan train`` live TUI dashboard package.

Main integration entry points::

    from commands.train.tui import launch_train_tui, create_train_app

    launch_train_tui(config=run_config)                  # demo data
    launch_train_tui(config=run_config, controller=trainer)  # native backend

See :mod:`commands.train.tui.app` for the full launch API and
:class:`QueueFeed` for feeding live training events from a backend thread.
"""

from __future__ import annotations

from .app import (
    TrainTUIApp,
    create_train_app,
    launch_train_tui,
    launch_train_tui_async,
)
from .charts import (
    render_chart_lines,
    render_sparkline_text,
    series_color,
    sparkline,
)
from .feed import (
    DemoFeed,
    QueueFeed,
    TrainController,
    TrainingFeed,
    LAYER_NAMES,
)
from .models import (
    CheckpointInfo,
    DEFAULT_SERIES,
    LayerMetric,
    LogEntry,
    LogLevel,
    MetricPoint,
    RunConfig,
    RunState,
    RunStatus,
    SeriesSpec,
    ThroughputStats,
    TrainEvent,
    coerce_config,
)
from .palette import (
    CommandPaletteScreen,
    HelpScreen,
    PaletteCommand,
)
from .series import SeriesStore
from .store import TrainStore
from .theme import (
    DARK,
    DEFAULT_THEME,
    HIGH_CONTRAST,
    LIGHT,
    QWAN,
    THEMES,
    Theme,
    get_theme,
    next_theme,
    theme_from_mapping,
    theme_names,
)
from .widgets import (
    ChartWidget,
    CheckpointWidget,
    FooterWidget,
    HeaderWidget,
    LayerTableWidget,
    LogView,
    ProgressWidget,
    StatusWidget,
    ThroughputWidget,
)

__version__ = "1.0.0"

__all__ = [
    # application / integration API
    "TrainTUIApp",
    "create_train_app",
    "launch_train_tui",
    "launch_train_tui_async",
    # data model
    "RunStatus",
    "LogLevel",
    "MetricPoint",
    "SeriesSpec",
    "DEFAULT_SERIES",
    "RunConfig",
    "RunState",
    "LayerMetric",
    "CheckpointInfo",
    "LogEntry",
    "ThroughputStats",
    "TrainEvent",
    "coerce_config",
    # feeds / store
    "TrainingFeed",
    "TrainController",
    "DemoFeed",
    "QueueFeed",
    "LAYER_NAMES",
    "SeriesStore",
    "TrainStore",
    # widgets
    "HeaderWidget",
    "StatusWidget",
    "ChartWidget",
    "ProgressWidget",
    "ThroughputWidget",
    "LayerTableWidget",
    "CheckpointWidget",
    "LogView",
    "FooterWidget",
    # palette / themes / charts
    "PaletteCommand",
    "CommandPaletteScreen",
    "HelpScreen",
    "Theme",
    "DARK",
    "LIGHT",
    "HIGH_CONTRAST",
    "QWAN",
    "THEMES",
    "DEFAULT_THEME",
    "get_theme",
    "next_theme",
    "theme_names",
    "theme_from_mapping",
    "render_chart_lines",
    "render_sparkline_text",
    "sparkline",
    "series_color",
    "__version__",
]
