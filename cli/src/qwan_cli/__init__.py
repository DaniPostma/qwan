"""QWAN CLI composition package.

The landed feature packages live as top-level packages beside ``qwan_cli``
under ``cli/src`` (``design``, ``shell``, ``commands``, ``studio``,
``platform`` and ``project``) rather than under a ``qwan_cli`` subtree.  This
package is the reserved composition shim and console-script entry point.

Importing this package stays deliberately lightweight: it only exposes version
metadata and, when running from the source tree, appends the shared ``cli/src``
directory to ``sys.path`` so the top-level feature packages are importable.
The path is appended (not prepended) to keep the standard library ahead of the
project's ``platform`` package, which intentionally has the same name as the
stdlib ``platform`` module.  Editable-install path hooks can still place
``cli/src`` earlier in ``sys.path``; consumers must therefore avoid importing
the stdlib ``platform`` module once that layout is active, or use the landed
``platform`` package deliberately.
"""

from __future__ import annotations

import sys
from pathlib import Path

from .version import __version__

__all__ = ["__version__"]


def _ensure_feature_packages_importable() -> None:
    src_root = Path(__file__).resolve().parent.parent
    if not any(
        (src_root / name).is_dir()
        for name in ("design", "shell", "commands", "studio", "platform", "project")
    ):
        return
    root_text = str(src_root)
    if root_text not in sys.path:
        sys.path.append(root_text)


_ensure_feature_packages_importable()
