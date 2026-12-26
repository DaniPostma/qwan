"""Standalone Textual app + CLI entry point for the training dashboard."""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any, Sequence

from textual.app import App

from .adapters import JSONLTrainerAdapter, MockTrainerFeed
from .render import render_text_dashboard_plain
from .screen import TrainScreen
from .snapshot import build_snapshot, dumps_strict
from .store import RunStore


class TrainDashboardApp(App):
    """Standalone application wrapping :class:`TrainScreen`."""

    TITLE = "QWAN Studio \u2014 Training Dashboard"
    CSS = """
    Screen {
        background: $surface;
        color: $text;
    }
    """

    def __init__(
        self,
        store: RunStore | None = None,
        *,
        hooks: Any = None,
        feed: MockTrainerFeed | None = None,
        adapter: Any = None,
        auto_tick: bool = True,
        tick_seconds: float = 0.9,
        steps_per_tick: int = 8,
        snapshot_path: str | None = None,
        unicode: bool = True,
        chart_scale: str = "linear",
        chart_height: int = 10,
    ) -> None:
        super().__init__()
        self._train_store = store
        self._train_screen = TrainScreen(
            store,
            hooks=hooks,
            feed=feed,
            adapter=adapter,
            auto_tick=auto_tick,
            tick_seconds=tick_seconds,
            steps_per_tick=steps_per_tick,
            snapshot_path=snapshot_path,
            unicode=unicode,
            chart_scale=chart_scale,
            chart_height=chart_height,
        )
        self.store = self._train_screen.store

    def on_mount(self) -> None:
        self.push_screen(self._train_screen)


def run_standalone(**kwargs: Any) -> Any:
    """Create and run the standalone training dashboard app."""
    app = TrainDashboardApp(**kwargs)
    app.run()
    return app


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qwan-studio-train",
        description="QWAN Studio training dashboard TUI (deterministic demo feed or local JSONL trainer metrics).",
    )
    parser.add_argument("--no-demo", action="store_true", help="start without seeded demo runs")
    parser.add_argument("--jsonl", metavar="PATH", help="tail a JSONL trainer metrics file")
    parser.add_argument("--snapshot", metavar="PATH", help="where the Export action writes snapshot JSON")
    parser.add_argument("--no-tick", action="store_true", help="do not advance the deterministic demo simulation")
    parser.add_argument("--tick-seconds", type=float, default=0.9, help="demo feed interval in seconds")
    parser.add_argument("--steps-per-tick", type=int, default=8, help="minimum demo optimizer steps per tick")
    parser.add_argument("--scale", choices=("linear", "log"), default="linear", help="chart y-axis scale")
    parser.add_argument("--chart-height", type=int, default=10, help="loss chart height in rows")
    parser.add_argument("--ascii", action="store_true", help="use ASCII glyphs instead of Unicode blocks")
    parser.add_argument("--plain", action="store_true", help="print a non-interactive plain-text dashboard and exit")
    parser.add_argument("--snapshot-json", action="store_true", help="with --plain, print snapshot JSON instead")
    parser.add_argument("--width", type=int, default=120, help="width for --plain output")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    store = RunStore(seed_demo=not args.no_demo)
    adapter = None
    if args.jsonl:
        adapter = JSONLTrainerAdapter(args.jsonl, store, from_start=True)
        adapter.poll()
    snapshot_path = args.snapshot or os.environ.get("QWAN_TRAIN_SNAPSHOT")
    if snapshot_path and store.export_path is None:
        store.export_path = snapshot_path

    if args.plain:
        if args.snapshot:
            store.export_snapshot(args.snapshot)
        if args.snapshot_json:
            payload = build_snapshot(store)
            sys.stdout.write(dumps_strict(payload, indent=2) + "\n")
            return 0
        text = render_text_dashboard_plain(
            store,
            width=args.width,
            chart_height=args.chart_height,
            scale=args.scale,
            unicode=not args.ascii,
        )
        sys.stdout.write(text)
        return 0

    app = TrainDashboardApp(
        store=store,
        adapter=adapter,
        auto_tick=not args.no_tick,
        tick_seconds=args.tick_seconds,
        steps_per_tick=args.steps_per_tick,
        snapshot_path=snapshot_path,
        unicode=not args.ascii,
        chart_scale=args.scale,
        chart_height=args.chart_height,
    )
    app.run()
    return 0
