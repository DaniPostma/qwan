"""Command modules registry."""

from . import ask_cmd
from . import bank_cmd
from . import compile_cmd
from . import config_cmd
from . import dataset_cmd
from . import init_cmd
from . import meta_cmd
from . import proof_cmd
from . import replay_cmd
from . import runs_cmd

__all__ = [
    "ask_cmd", "bank_cmd", "compile_cmd", "config_cmd", "dataset_cmd",
    "init_cmd", "meta_cmd", "proof_cmd", "replay_cmd", "runs_cmd",
]
