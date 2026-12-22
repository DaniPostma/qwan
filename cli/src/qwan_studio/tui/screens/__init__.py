"""Screens: one Screen subclass per §8.1 screen. Each declares SCREEN_ID, toolbar
commands, a data loader, focus order and bindings; layout lives in compose() +
screen-local CSS. Screens receive view-models from the client and never format
engine JSON.
"""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widget import Widget
from textual.widgets import Static, Button

from qwan_studio.client.protocol import StudioClient
from qwan_studio.tui.messages import CommandInvoked
from qwan_studio.tui.shell import (
    AppShell, TitleBar, Breadcrumb, TabStrip, Toolbar,
    InspectorRail, StatusBar, HintBar,
)
from qwan_studio.tui.widgets import EmptyState, Skeleton, ErrorCard


class BaseScreen(Screen):
    SCREEN_ID = "base"
    TOOLBAR_COMMANDS: list[str] = []
    BINDINGS = []
    AUTO_FOCUS = None

    def __init__(self, client: StudioClient, state) -> None:
        super().__init__()
        self.client = client
        self.state = state

    async def on_screen_resume(self) -> None:
        app = getattr(self, "app", None)
        if app is not None and hasattr(app, "state"):
            app.state.screen_id = self.SCREEN_ID
            app.state.tabs = [{"id": self.SCREEN_ID,
                               "name": self.SCREEN_ID.title(), "dirty": False}]
            app._refresh_shell()

    def focus_self_nav(self) -> None:
        """Give keyboard focus to this screen's tab in the top navigation."""
        try:
            self.query_one(f"#nav-{self.SCREEN_ID}").focus()
        except Exception:
            pass

    def content(self) -> ComposeResult:
        if False:  # pragma: no cover - default empty content
            yield

    def compose(self) -> ComposeResult:
        with AppShell(self.state):
            yield TitleBar(id="titlebar")
            yield Static("", classes="hairline")
            yield Breadcrumb(id="breadcrumb")
            yield Toolbar(active=self.state.screen_id)
            yield Static("", classes="hairline")
            with Vertical(id="content"):
                yield from self.content()
                yield Vertical(id="view")
            yield StatusBar(id="statusbar")
            yield HintBar(id="hintbar")

    def set_state(self, state: str, vm=None, error: str | None = None) -> None:
        view = self.query_one("#view", Vertical)
        view.remove_children()
        if state == "loading":
            view.mount(Skeleton(count=3))
        elif state == "error":
            view.mount(ErrorCard(title="Error", code="ERR_001", summary=error or "Failed"))
        elif state == "empty":
            view.mount(EmptyState(headline="No activity yet.",
                                  action="Start with a question"))
        elif state == "populated" and vm is not None:
            view.mount(self.populate_widget(vm))
        else:
            view.mount(Static(""))

    def populate_widget(self, vm) -> Widget:  # type: ignore[name-defined]
        return Static(repr(vm))

    async def _load(self, coro):
        self.set_state("loading")
        try:
            vm = await coro
            self.set_state("populated", vm)
        except Exception as exc:  # noqa: BLE001
            self.set_state("error", error=str(exc))


class QuickActions(Horizontal):
    """Row of clickable action buttons used by empty states."""

    def __init__(self, actions: list[tuple[str, str, str]] | None = None) -> None:
        super().__init__(classes="chips-row")
        self.actions = actions or [
            ("Ask a question", "goto-ask", "chip"),
            ("Verify certificate", "goto-verify", "chip"),
        ]

    def compose(self) -> ComposeResult:
        for label, bid, classes in self.actions:
            yield Button(label, id=bid, classes=classes)


class CenterState(Vertical):
    """A fill-height panel body that centres a stack of state widgets."""

    def __init__(self, *widgets: Widget) -> None:
        super().__init__(classes="state-center")
        self._widgets = widgets

    def compose(self) -> ComposeResult:
        yield from self._widgets


def screen_for(screen_id: str, client: StudioClient, state):
    return {
        "home": HomeScreen, "ask": AskScreen, "proof": ProofScreen,
        "diff": DiffScreen, "bank": BankScreen, "verify": VerifyScreen,
        "preferences": PreferencesScreen, "help": HelpScreen,
        "train": TrainScreen, "scrape": ScrapeScreen, "compile": CompileScreen,
        "dataset": DatasetScreen, "runs": RunsScreen, "eval": EvalScreen,
    }[screen_id](client, state)


from qwan_studio.tui.screens.ask import AskScreen  # noqa: E402
from qwan_studio.tui.screens.bank import BankScreen  # noqa: E402
from qwan_studio.tui.screens.diff import DiffScreen  # noqa: E402
from qwan_studio.tui.screens.help import HelpScreen  # noqa: E402
from qwan_studio.tui.screens.home import HomeScreen  # noqa: E402
from qwan_studio.tui.screens.preferences import PreferencesScreen  # noqa: E402
from qwan_studio.tui.screens.proof import ProofScreen  # noqa: E402
from qwan_studio.tui.screens.verify import VerifyScreen  # noqa: E402
from qwan_studio.tui.screens.tasks import (  # noqa: E402
    CompileScreen, ScrapeScreen, TrainScreen,
)
from qwan_studio.tui.screens.operational import (  # noqa: E402
    DatasetScreen, RunsScreen, EvalScreen,
)
