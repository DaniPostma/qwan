"""Deterministic palette fixtures for visual gates and plain fallback checks.

Each fixture builds an isolated controller with history persistence disabled
and without touching the filesystem or terminal, then drives it into the named
state.  Rendering the fixture at a given width/height yields deterministic
output for A49/A50 evidence and inspection.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from .controller import PaletteController
from .enablement import EnablementContext
from .history import CommandHistory
from .integration import SimplePaletteContext
from .models import PaletteCommand, PaletteState
from .preview import PreviewContent, build_preview
from .render import format_palette_plain

FIXTURE_NAMES: tuple[str, ...] = (
    "default",
    "query",
    "retrieval",
    "no-matches",
    "loading",
    "error",
    "disabled",
    "destructive",
    "arguments",
    "plugin",
    "narrow",
    "ascii",
)


@dataclass
class PaletteFixture:
    name: str
    controller: PaletteController
    state: PaletteState
    preview: PreviewContent

    def render(self, *, width: int = 80, height: int = 24, ascii_only: Optional[bool] = None) -> str:
        use_ascii = self.name == "ascii" if ascii_only is None else ascii_only
        return format_palette_plain(
            self.state,
            self.preview,
            width=width,
            height=height,
            ascii_only=use_ascii,
        )


def _new_controller() -> PaletteController:
    context = SimplePaletteContext()
    history = CommandHistory(enabled=False)
    return PaletteController(context, history=history)


def build_fixture(name: str) -> PaletteFixture:
    """Build a named deterministic palette fixture."""

    fixture_name = str(name).strip().lower()
    if fixture_name not in FIXTURE_NAMES:
        raise ValueError(
            f"unknown palette fixture {name!r}; expected one of {', '.join(FIXTURE_NAMES)}"
        )
    controller = _new_controller()
    controller.open()

    if fixture_name == "default":
        pass
    elif fixture_name == "query":
        controller.set_query("index")
    elif fixture_name == "retrieval":
        controller.set_scope("Retrieval")
        controller.set_query("index")
    elif fixture_name == "no-matches":
        controller.set_query("zzzzzz")
    elif fixture_name == "loading":
        controller.set_plugin_loading(True, "Loading commands from plugin notes…")
    elif fixture_name == "error":
        controller.fail("Index rebuild failed: index is locked by another job", code="E_INDEX_LOCKED")
        controller.set_query("rebuild")
    elif fixture_name == "disabled":
        controller.apply_state(EnablementContext(project_open=False))
        controller.set_query("build index")
    elif fixture_name == "destructive":
        controller.set_query("settings reset")
        controller.execute_selected()
    elif fixture_name == "arguments":
        controller.set_query("add source")
        controller.execute_selected()
    elif fixture_name == "plugin":

        def _run(ctx: Any, values: Any) -> Any:
            return "ran notes command"

        plugin_command = PaletteCommand(
            id="notes:open-notes",
            title="Notes: Open project notes",
            group="Plugins",
            description="Open notes stored with the local project.",
            keys=("Ctrl-N",),
            keywords=("notes", "markdown"),
            aliases=("notes.open",),
            execute=_run,
            source="plugin",
            plugin="notes",
            cli_hint="qwan notes open",
        )
        controller.register_plugin_commands("notes", [plugin_command])
        controller.set_query("notes")
    elif fixture_name == "narrow":
        controller.set_query("retrieval")
    elif fixture_name == "ascii":
        controller.set_query("retrieval")

    controller.model.select_index(0)
    state = controller.state
    preview = controller.preview()
    return PaletteFixture(
        name=fixture_name,
        controller=controller,
        state=state,
        preview=preview,
    )


def render_fixture(
    name: str,
    *,
    width: int = 80,
    height: int = 24,
    ascii_only: Optional[bool] = None,
) -> str:
    fixture = build_fixture(name)
    if fixture.name == "narrow":
        width = 48
        height = 16
    return fixture.render(width=width, height=height, ascii_only=ascii_only)


def fixture_state_matrix() -> dict[str, dict[str, Any]]:
    """Summarize states covered by fixtures for gate checklists."""

    out: dict[str, dict[str, Any]] = {}
    for name in FIXTURE_NAMES:
        fixture = build_fixture(name)
        state = fixture.state
        out[name] = {
            "open": state.open,
            "loading": state.loading,
            "error": state.error,
            "error_code": state.error_code,
            "matches": len(state.matches),
            "confirm": state.confirm.title if state.confirm is not None else "",
            "argument_prompt": state.argument_prompt.title if state.argument_prompt is not None else "",
            "inline_help": state.inline_help,
        }
    return out


__all__ = [
    "FIXTURE_NAMES",
    "PaletteFixture",
    "build_fixture",
    "fixture_state_matrix",
    "render_fixture",
]
