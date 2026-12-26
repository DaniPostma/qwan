"""Standalone demo entry point: ``python -m commands.train.tui``."""

from __future__ import annotations

import argparse
import sys

from .app import launch_train_tui
from .models import RunConfig
from .theme import theme_names


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="qwan-train-tui-demo",
        description="Run the QWAN training dashboard TUI with deterministic demo data.",
    )
    parser.add_argument("--run-name", default="demo-tiny-lm", help="displayed run name")
    parser.add_argument("--model-name", default="qwan-tiny-64m", help="displayed model name")
    parser.add_argument("--steps", type=int, default=1200, help="demo training steps")
    parser.add_argument("--epochs", type=int, default=3, help="demo epochs")
    parser.add_argument("--seed", type=int, default=42, help="demo data seed")
    parser.add_argument("--steps-per-second", type=float, default=12.0, help="demo step rate")
    parser.add_argument("--theme", default="dark", choices=theme_names(), help="dashboard theme")
    parser.add_argument("--interval", type=float, default=0.25, help="UI poll interval seconds")
    args = parser.parse_args(argv)

    config = RunConfig(
        run_name=args.run_name,
        model_name=args.model_name,
        max_steps=max(10, args.steps),
        epochs=max(1, args.epochs),
        seed=args.seed,
    )
    launch_train_tui(
        config=config,
        theme=args.theme,
        poll_interval=max(0.05, args.interval),
        demo_steps=config.max_steps,
        demo_seed=args.seed,
        steps_per_second=args.steps_per_second,
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
