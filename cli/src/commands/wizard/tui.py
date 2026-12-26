"""Interactive Textual first-open wizard.

Textual is imported lazily inside :func:`run_tui` so importing this module (or
running non-interactive commands) works without the optional UI stack. The
wizard collects project location, template preset, name/description, README and
metadata toggles, then delegates to :func:`commands.wizard.flow.first_open`.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Optional

from project import TuiUnavailableError, normalize_template, template_ids
from project.templates import TEMPLATES

from .flow import FirstOpenOptions, FirstOpenOutcome, first_open


def tui_available() -> bool:
    try:
        import textual  # noqa: F401
    except Exception:
        return False
    return True


def run_tui(
    initial: FirstOpenOptions,
    *,
    execute: Optional[Callable[[FirstOpenOptions], FirstOpenOutcome]] = None,
) -> Optional[FirstOpenOutcome]:
    """Launch the full-screen Textual wizard and return its outcome."""
    try:
        from textual.app import App, ComposeResult
        from textual.containers import Horizontal, VerticalScroll
        from textual.widgets import Button, Checkbox, Footer, Header, Input, Select, Static
    except Exception as exc:  # pragma: no cover - depends on optional package
        raise TuiUnavailableError(
            "Textual is required for the full-screen wizard",
            hint="install textual or run with --no-tui / --plain / --json",
        ) from exc

    def _escape(value: Any) -> str:
        try:
            from rich.markup import escape

            return escape(str(value))
        except Exception:
            return str(value)

    try:
        canonical_template = normalize_template(initial.template)
    except Exception:
        canonical_template = "chat"
    normalised_initial = replace(initial, template=canonical_template)
    runner = execute or first_open
    template_options = [
        (f"{TEMPLATES[tid].title} ({tid})", tid) for tid in template_ids()
    ]

    class WizardApp(App[Optional[FirstOpenOutcome]]):
        CSS = """
        Screen { layout: vertical; }
        #body { padding: 1 2; height: 1fr; }
        #title { text-style: bold; margin-bottom: 1; }
        #help { color: $text-muted; margin-bottom: 1; }
        .field-label { margin-top: 1; color: $text-muted; }
        #buttons { height: auto; margin-top: 2; }
        #buttons Button { margin-right: 1; }
        #status { margin-top: 1; }
        """
        BINDINGS = [("escape", "cancel", "Cancel")]

        def __init__(
            self,
            wizard_initial: FirstOpenOptions,
            wizard_runner: Callable[[FirstOpenOptions], FirstOpenOutcome],
        ) -> None:
            super().__init__()
            self._wizard_initial = wizard_initial
            self._wizard_runner = wizard_runner
            self.outcome: Optional[FirstOpenOutcome] = None

        def compose(self) -> ComposeResult:
            yield Header()
            with VerticalScroll(id="body"):
                yield Static("QWAN first-open project wizard", id="title")
                yield Static(
                    "Choose a template preset and project location. "
                    "Generated files are written atomically.",
                    id="help",
                )
                yield Static("Project directory", classes="field-label")
                yield Input(
                    value=self._wizard_initial.path or ".",
                    placeholder="./my-project or . for current directory",
                    id="path",
                )
                yield Static("Template preset", classes="field-label")
                yield Select(
                    options=template_options,
                    value=self._wizard_initial.template,
                    allow_blank=False,
                    id="template",
                )
                yield Static("Project name", classes="field-label")
                yield Input(
                    value=self._wizard_initial.name or "",
                    placeholder="derived from directory name",
                    id="name",
                )
                yield Static("Description", classes="field-label")
                yield Input(
                    value=self._wizard_initial.description or "",
                    placeholder="optional short project summary",
                    id="description",
                )
                yield Checkbox(
                    "Create README.md",
                    value=self._wizard_initial.include_readme,
                    id="readme",
                )
                yield Checkbox(
                    "Create .qwan/project.json metadata",
                    value=self._wizard_initial.include_metadata,
                    id="metadata",
                )
                yield Checkbox(
                    "Overwrite generated files if the project exists",
                    value=self._wizard_initial.force,
                    id="force",
                )
                with Horizontal(id="buttons"):
                    yield Button("Create project", variant="primary", id="create")
                    yield Button("Open existing", id="open")
                    yield Button("Cancel", id="cancel")
                yield Static("", id="status")
            yield Footer()

        def on_mount(self) -> None:
            try:
                self.query_one("#path", Input).focus()
            except Exception:
                pass

        def _selected_template(self) -> str:
            try:
                value = self.query_one("#template", Select).value
                if isinstance(value, str) and value in TEMPLATES:
                    return value
            except Exception:
                pass
            return self._wizard_initial.template

        def _build_options(self, mode: str) -> FirstOpenOptions:
            path_value = self.query_one("#path", Input).value.strip() or "."
            name_value = self.query_one("#name", Input).value.strip() or None
            description_value = self.query_one("#description", Input).value.strip() or None
            readme = bool(self.query_one("#readme", Checkbox).value)
            metadata = bool(self.query_one("#metadata", Checkbox).value)
            force = bool(self.query_one("#force", Checkbox).value)
            return replace(
                self._wizard_initial,
                path=path_value,
                template=self._selected_template(),
                name=name_value,
                description=description_value,
                include_readme=readme,
                include_metadata=metadata,
                force=force,
                mode=mode,
            )

        async def on_button_pressed(self, event: Any) -> None:
            button_id = getattr(event.button, "id", None)
            if button_id == "cancel":
                self.exit(None)
                return
            if button_id not in ("create", "open"):
                return
            mode = "create" if button_id == "create" else "open"
            status = self.query_one("#status", Static)
            try:
                options = self._build_options(mode)
            except Exception as exc:
                status.update(f"[red]{_escape(exc)}[/red]")
                return
            status.update("Working…")
            try:
                outcome = self._wizard_runner(options)
            except Exception as exc:
                message = getattr(exc, "message", str(exc))
                code = getattr(exc, "code", "E_ERROR")
                hint = getattr(exc, "hint", None)
                rendered = f"[{code}] {message}"
                if hint:
                    rendered += f" (hint: {hint})"
                status.update(f"[red]{_escape(rendered)}[/red]")
                return
            self.outcome = outcome
            self.exit(outcome)

        def action_cancel(self) -> None:
            self.exit(None)

    app = WizardApp(normalised_initial, runner)
    return app.run()
