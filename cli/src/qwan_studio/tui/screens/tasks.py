"""Task screens (Train, Scrape, Compile): centered forms with a CLI fallback.

These screens are thin TUI clients: they send an action through
``StudioClient.invoke`` when a daemon client supports it, and otherwise show
the exact CLI command to run. The form fields and CLI template live in
``TASK_SPECS`` so new actions need only one more entry.
"""

from __future__ import annotations

from dataclasses import dataclass

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Button, Input, Static

from qwan_studio.client.protocol import StudioClient
from qwan_studio.tui.screens import BaseScreen


@dataclass(frozen=True)
class TaskSpec:
    screen_id: str
    title: str
    subtitle: str
    submit_label: str
    action: str
    fields: tuple[tuple[str, str, str], ...]  # (key, label, placeholder)
    cli_template: str


TASK_SPECS: dict[str, TaskSpec] = {
    "train": TaskSpec(
        screen_id="train",
        title="TRAIN",
        subtitle="Teach QWAN Studio a new subject. Training runs in rounds.",
        submit_label="▶  Start training",
        action="train.start",
        fields=(("subject", "Subject", "e.g. quantum computing"),),
        cli_template='qwan-studio train "{subject}" --loop 3',
    ),
    "scrape": TaskSpec(
        screen_id="scrape",
        title="SCRAPE",
        subtitle="Collect web pages into the dataset, then compile a new bank.",
        submit_label="▶  Start scraping",
        action="scrape.start",
        fields=(
            ("url", "URL", "https://example.com/docs"),
            ("depth", "Depth", "1"),
        ),
        cli_template='qwan-studio scrape "{url}" --depth {depth} --train',
    ),
    "compile": TaskSpec(
        screen_id="compile",
        title="COMPILE",
        subtitle="Build a .qbin bank from the dataset in this workspace.",
        submit_label="▶  Compile bank",
        action="compile.start",
        fields=(
            ("dataset", "Dataset", "dataset"),
            ("out", "Output", "compiled/qwan.qbin"),
        ),
        cli_template="qwan-studio compile --dataset {dataset} --out {out}",
    ),
}


class TaskScreen(BaseScreen):
    """Base form screen; subclasses set SCREEN_ID and SPEC."""

    SCREEN_ID = "task"
    SPEC: TaskSpec | None = None
    HINTS = ["Tab Field", "⏎ Submit", "Esc Back", "^Q Quit"]

    def __init__(self, client: StudioClient, state) -> None:
        super().__init__(client, state)
        if self.SPEC is None:
            raise RuntimeError("TaskScreen needs a SPEC")

    def content(self) -> ComposeResult:
        spec = self.SPEC
        assert spec is not None
        with Vertical(id="task"):
            with Vertical(id="task-card", classes="panel"):
                title = Text(justify="center")
                title.append(spec.title, style="bold #F2C94C")
                yield Static(title, id="task-title", classes="task-title")
                sub = Text(justify="center")
                sub.append(spec.subtitle, style="#B9C6C4")
                yield Static(sub, id="task-subtitle", classes="task-subtitle")
                for key, label, placeholder in spec.fields:
                    lbl = Text()
                    lbl.append(label, style="bold #3FC7C1")
                    yield Static(lbl, classes="task-label")
                    yield Input(placeholder=placeholder, id=f"task-field-{key}")
                yield Button(spec.submit_label, id="task-submit",
                             classes="mc-btn -green big-btn")
                yield Static("", id="task-result", classes="task-result")

    async def on_mount(self) -> None:
        spec = self.SPEC
        assert spec is not None
        self._show_result("", kind="info")
        first = f"#task-field-{spec.fields[0][0]}" if spec.fields else "#task-submit"
        try:
            self.query_one(first, Input).focus()
        except Exception:
            try:
                self.query_one("#task-submit", Button).focus()
            except Exception:
                pass

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.run_worker(self._submit(), exclusive=False)

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        if (event.button.id or "") == "task-submit":
            await self._submit()

    def _values(self) -> dict[str, str]:
        spec = self.SPEC
        assert spec is not None
        values: dict[str, str] = {}
        for key, _label, placeholder in spec.fields:
            try:
                val = self.query_one(f"#task-field-{key}", Input).value.strip()
            except Exception:
                val = ""
            values[key] = val or placeholder
        return values

    def _cli_line(self, values: dict[str, str]) -> str:
        spec = self.SPEC
        assert spec is not None
        line = spec.cli_template
        for key, value in values.items():
            line = line.replace("{" + key + "}", value)
        return line

    def _show_result(self, message: str, *, kind: str = "info") -> None:
        colors = {"info": "#8A9795", "ok": "#78D69B", "error": "#F0807B"}
        t = Text(justify="center")
        if message:
            t.append(message, style=colors.get(kind, "#8A9795"))
        try:
            self.query_one("#task-result", Static).update(t)
        except Exception:
            pass

    async def _submit(self) -> None:
        spec = self.SPEC
        assert spec is not None
        values = self._values()
        invoke = getattr(self.client, "invoke", None)
        if invoke is not None:
            try:
                result = await invoke(spec.action, values)
            except Exception as exc:  # noqa: BLE001
                self._show_result(str(exc), kind="error")
                return
            if result is not None:
                self._show_result(f"Started: {result}", kind="ok")
                return
        cli = self._cli_line(values)
        self._show_result(
            f"No engine connected — run this command:\n{cli}",
            kind="info",
        )


class TrainScreen(TaskScreen):
    SCREEN_ID = "train"
    SPEC = TASK_SPECS["train"]


class ScrapeScreen(TaskScreen):
    SCREEN_ID = "scrape"
    SPEC = TASK_SPECS["scrape"]


class CompileScreen(TaskScreen):
    SCREEN_ID = "compile"
    SPEC = TASK_SPECS["compile"]
