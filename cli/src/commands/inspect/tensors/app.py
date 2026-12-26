"""Full-screen Textual tensor viewer for qbin v2 files.

Run with ``qwan inspect tensors <file> --tui`` or
``python -m commands.inspect.tensors <file> --tui``.

The UI keeps the tensor directory in a searchable/filterable table and shows
descriptor metadata, statistics, sparkline, color-gradient heatmap, histogram,
dequantized samples, raw bit/hex views, plus export and compare controls.
"""

from __future__ import annotations

import os
from typing import Any, List, Optional

from rich import box
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Select, Static

from .errors import QbinError, render_error_plain
from .qbin import QbinFile, TensorView, parse_qbin_file
from .render import (
    build_bits_table,
    build_compare_renderable,
    build_error_renderable,
    build_heatmap_text,
    build_hex_table,
    build_histogram_text,
    build_samples_table,
    build_stats_table,
    build_tensor_info_table,
)
from .stats import (
    compare_tensors,
    export_tensor_csv,
    export_tensor_json,
    format_bytes,
    format_int,
    heatmap_preview,
    sample_values,
    slice_count,
    sparkline,
    tensor_histogram,
    tensor_stats,
)

DTYPE_OPTIONS = [
    ("All dtypes", "all"),
    ("f32", "f32"),
    ("f16", "f16"),
    ("i8", "i8"),
    ("i4", "i4"),
    ("i32", "i32"),
    ("u8", "u8"),
]
QUANT_OPTIONS = [
    ("All quantization", "all"),
    ("none", "none"),
    ("per-tensor", "per-tensor"),
    ("per-channel", "per-channel"),
    ("per-group", "per-group"),
]


class TensorInspectorApp(App):
    """Textual application for browsing tensors in a qbin v2 bank."""

    TITLE = "QWAN Inspect Tensors"
    SUB_TITLE = "qbin v2 tensor viewer"
    CSS = """
    Screen {
        layout: vertical;
    }
    #filter-bar {
        height: auto;
        padding: 0 1;
    }
    #filter-bar Input {
        width: 1fr;
    }
    #filter-bar Select {
        width: 20;
    }
    #filter-count {
        width: auto;
        padding: 0 1;
        content-align: center middle;
    }
    #main {
        height: 1fr;
    }
    #left-pane {
        width: 40%;
        min-width: 34;
        border: round $primary;
    }
    #tensor-table {
        height: 1fr;
    }
    #tensor-list-info {
        height: auto;
        padding: 0 1;
    }
    #detail-scroll {
        width: 1fr;
        border: round $secondary;
        padding: 0 1;
    }
    #detail-scroll Static {
        height: auto;
        margin-bottom: 1;
    }
    #error-panel {
        display: none;
    }
    #bottom-bar {
        height: auto;
        padding: 0 1;
    }
    #bottom-bar Input {
        width: 1fr;
    }
    #bottom-bar Button {
        margin: 0 1;
    }
    #status-label {
        width: auto;
        padding: 0 1;
        content-align: center middle;
    }
    """

    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("f", "focus_search", "Search"),
        Binding("a", "prev_slice", "Prev slice"),
        Binding("d", "next_slice", "Next slice"),
        Binding("w", "prev_samples", "Prev page"),
        Binding("s", "next_samples", "Next page"),
        Binding("p", "prev_hex", "Hex -"),
        Binding("n", "next_hex", "Hex +"),
        Binding("b", "toggle_bits", "Bits"),
        Binding("x", "toggle_hex", "Hex"),
        Binding("c", "focus_compare", "Compare"),
        Binding("e", "export_json", "Export JSON"),
        Binding("r", "reload", "Reload"),
    ]

    def __init__(self, path: str, verify_crc: bool = True,
                 stats_budget: int = 20_000) -> None:
        super().__init__()
        self.path = os.fspath(path)
        self.verify_crc = verify_crc
        self.stats_budget = stats_budget
        self.qbin: Optional[QbinFile] = None
        self._filtered: List[TensorView] = []
        self._selected_index: Optional[int] = None
        self._applying_filters = False
        self.sample_page = 12
        self.sample_start = 0
        self.slice_index = 0
        self.hex_offset = 0
        self.hex_page = 128
        self.show_bits = True
        self.show_hex = True
        self._initialized = False

    # -- composition -------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="filter-bar"):
            yield Input(placeholder="Search tensors by name…", id="search")
            yield Select(DTYPE_OPTIONS, value="all", id="dtype-filter", allow_blank=False)
            yield Select(QUANT_OPTIONS, value="all", id="quant-filter", allow_blank=False)
            yield Label(Text(""), id="filter-count")
        with Horizontal(id="main"):
            with Vertical(id="left-pane"):
                yield DataTable(id="tensor-table", cursor_type="row", zebra_stripes=True)
                yield Static(Text(""), id="tensor-list-info")
            with VerticalScroll(id="detail-scroll"):
                yield Static(Text(""), id="error-panel")
                yield Static(Text("Select a tensor."), id="detail-title")
                yield Static(Text(""), id="detail-info")
                yield Static(Text(""), id="detail-stats")
                yield Static(Text(""), id="detail-spark")
                yield Static(Text(""), id="detail-heatmap")
                yield Static(Text(""), id="detail-hist")
                yield Static(Text(""), id="detail-samples")
                yield Static(Text(""), id="detail-bits")
                yield Static(Text(""), id="detail-hex")
                yield Static(Text(""), id="detail-compare")
        with Horizontal(id="bottom-bar"):
            yield Input(placeholder="Compare tensor name or #", id="compare-input")
            yield Button("Compare", id="compare-btn", variant="primary")
            yield Input(placeholder="Export path (default ./<tensor>.json)", id="export-path")
            yield Button("Export JSON", id="export-json-btn")
            yield Button("Export CSV", id="export-csv-btn")
            yield Label(Text(""), id="status-label")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#tensor-table", DataTable)
        table.add_columns("#", "Name", "Dtype", "Shape", "Quant", "Layout / flags")
        self._initialized = True
        self._load_qbin()

    # -- loading / filters -------------------------------------------------

    def _load_qbin(self) -> None:
        self._selected_index = None
        self.sample_start = 0
        self.slice_index = 0
        self.hex_offset = 0
        try:
            self.qbin = parse_qbin_file(self.path, verify_crc=self.verify_crc)
        except Exception as exc:
            self.qbin = None
            self._show_load_error(exc)
            return
        self._hide_load_error()
        self._reset_compare_panel()
        self._set_status(
            "Loaded %s — %d tensor%s" % (
                self.path, len(self.qbin.tensors),
                "" if len(self.qbin.tensors) == 1 else "s",
            )
        )
        self._apply_filters()

    def _show_load_error(self, exc: BaseException) -> None:
        self._filtered = []
        try:
            self.query_one("#tensor-table", DataTable).clear()
        except Exception:
            pass
        panel = self.query_one("#error-panel", Static)
        panel.styles.display = "block"
        panel.update(build_error_renderable(exc))
        self.query_one("#detail-title", Static).update(
            Text("Unable to open qbin file", style="bold red")
        )
        for widget_id in (
            "detail-info", "detail-stats", "detail-spark", "detail-heatmap",
            "detail-hist", "detail-samples", "detail-bits", "detail-hex",
        ):
            self.query_one("#" + widget_id, Static).update(Text(""))
        self.query_one("#tensor-list-info", Static).update(
            Text("Load failed; see error panel.", style="red")
        )
        self.query_one("#filter-count", Label).update(Text("0 tensors"))
        self._set_status("Failed to load qbin file")

    def _hide_load_error(self) -> None:
        panel = self.query_one("#error-panel", Static)
        panel.styles.display = "none"
        panel.update(Text(""))

    def _apply_filters(self) -> None:
        if not self._initialized or self.qbin is None:
            return
        table = self.query_one("#tensor-table", DataTable)
        search = self.query_one("#search", Input).value
        dtype_value = self.query_one("#dtype-filter", Select).value
        quant_value = self.query_one("#quant-filter", Select).value
        dtype = dtype_value if isinstance(dtype_value, str) and dtype_value != "all" else None
        quant = quant_value if isinstance(quant_value, str) and quant_value != "all" else None
        self._applying_filters = True
        try:
            try:
                views = self.qbin.search_tensors(query=search, dtype=dtype, quant=quant)
            except Exception as exc:
                views = []
                self.query_one("#tensor-list-info", Static).update(
                    build_error_renderable(exc)
                )
            table.clear()
            self._filtered = views
            for view in views:
                desc = view.descriptor
                flags = ",".join(desc.flag_labels) if desc.flag_labels else "-"
                table.add_row(
                    str(desc.index),
                    desc.name,
                    desc.dtype_name,
                    desc.shape_text,
                    desc.quant_name,
                    "%s / %s" % (desc.layout_name, flags),
                    key=str(desc.index),
                )
            self.query_one("#filter-count", Label).update(
                Text("%d / %d tensors" % (len(views), len(self.qbin.tensors)))
            )
            if not views:
                self._selected_index = None
                self._show_no_tensor(
                    "No tensors matched the current search/filter.",
                )
                return
            wanted = self._selected_index
            row_index = 0
            if wanted is not None:
                for index, view in enumerate(views):
                    if view.descriptor.index == wanted:
                        row_index = index
                        break
            target = views[row_index].descriptor.index
            try:
                table.move_cursor(row=row_index, animate=False)
            except TypeError:
                table.move_cursor(row=row_index)
            self._select_tensor(target, force=True)
        finally:
            self._applying_filters = False

    def _show_no_tensor(self, message: str) -> None:
        self.query_one("#detail-title", Static).update(Text(message, style="yellow"))
        for widget_id in (
            "detail-info", "detail-stats", "detail-spark", "detail-heatmap",
            "detail-hist", "detail-samples", "detail-bits", "detail-hex",
        ):
            self.query_one("#" + widget_id, Static).update(Text(""))
        self.query_one("#tensor-list-info", Static).update(Text(message))

    # -- events ------------------------------------------------------------

    def on_input_changed(self, event: Any) -> None:
        if getattr(getattr(event, "input", None), "id", None) == "search":
            self._apply_filters()

    def on_select_changed(self, event: Any) -> None:
        select = getattr(event, "select", None)
        if getattr(select, "id", None) in ("dtype-filter", "quant-filter"):
            self._apply_filters()

    def on_data_table_row_highlighted(self, event: Any) -> None:
        if self._applying_filters or self.qbin is None:
            return
        index: Optional[int] = None
        row_key = getattr(event, "row_key", None)
        value = getattr(row_key, "value", None)
        if value is not None:
            try:
                index = int(value)
            except (TypeError, ValueError):
                index = None
        if index is None:
            cursor_row = getattr(event, "cursor_row", None)
            if cursor_row is None:
                try:
                    cursor_row = self.query_one("#tensor-table", DataTable).cursor_row
                except Exception:
                    cursor_row = None
            if cursor_row is not None and 0 <= cursor_row < len(self._filtered):
                index = self._filtered[cursor_row].descriptor.index
        if index is not None and index != self._selected_index:
            self._select_tensor(index)

    def on_input_submitted(self, event: Any) -> None:
        input_id = getattr(getattr(event, "input", None), "id", None)
        if input_id == "compare-input":
            self._run_compare()
        elif input_id == "export-path":
            self._export("json")

    def on_button_pressed(self, event: Any) -> None:
        button_id = getattr(getattr(event, "button", None), "id", None)
        if button_id == "compare-btn":
            self._run_compare()
        elif button_id == "export-json-btn":
            self._export("json")
        elif button_id == "export-csv-btn":
            self._export("csv")

    # -- selection and detail ---------------------------------------------

    def _selected_view(self) -> Optional[TensorView]:
        if self.qbin is None or self._selected_index is None:
            return None
        try:
            return self.qbin.tensor_by_index(self._selected_index)
        except Exception:
            return None

    def _select_tensor(self, index: int, force: bool = False) -> None:
        if self.qbin is None:
            return
        if not force and index == self._selected_index:
            return
        try:
            view = self.qbin.tensor_by_index(index)
        except Exception as exc:
            self._set_status("Invalid tensor selection")
            self.query_one("#detail-title", Static).update(build_error_renderable(exc))
            return
        self._selected_index = index
        self.sample_start = 0
        self.slice_index = 0
        self.hex_offset = 0
        self._reset_compare_panel()
        self._refresh_detail(view)

    def _reset_compare_panel(self) -> None:
        self.query_one("#detail-compare", Static).update(
            Panel(
                Text(
                    "Select a tensor, then use the bottom bar to compare with "
                    "another tensor (name or #) or export the current tensor as "
                    "JSON/CSV. Keys: a/d slice, w/s sample page, p/n hex page, "
                    "b bits, x hex, c compare, e export JSON, r reload, q quit."
                ),
                title="Export / Compare",
                border_style="blue",
                box=box.ROUNDED,
            )
        )

    def _set_static(self, widget_id: str, renderable: Any) -> None:
        self.query_one("#" + widget_id, Static).update(renderable)

    def _refresh_detail(self, view: TensorView) -> None:
        desc = view.descriptor
        title = Text()
        title.append("Tensor %d — %s" % (desc.index, desc.name), style="bold cyan")
        title.append(
            "\n%s  %s  %s elements  %s  %s"
            % (
                desc.dtype_name, desc.shape_text, format_int(desc.numel),
                desc.quant_description, desc.layout_name,
            ),
            style="dim",
        )
        self._set_static("detail-title", title)

        panels = [
            ("detail-info", lambda: build_tensor_info_table(view)),
            (
                "detail-stats",
                lambda: build_stats_table(
                    tensor_stats(view, max_elements=self.stats_budget)
                ),
            ),
            ("detail-spark", lambda: self._build_spark_panel(view)),
            (
                "detail-heatmap",
                lambda: self._build_heatmap_panel(view),
            ),
            (
                "detail-hist",
                lambda: self._build_histogram_panel(view),
            ),
            ("detail-samples", lambda: self._build_samples(view)),
            ("detail-bits", lambda: self._build_bits(view)),
            ("detail-hex", lambda: self._build_hex(view)),
        ]
        for widget_id, builder in panels:
            try:
                self._set_static(widget_id, builder())
            except Exception as exc:
                self._set_static(widget_id, build_error_renderable(exc))
        self._apply_toggles()

    def _build_spark_panel(self, view: TensorView):
        desc = view.descriptor
        values = sample_values(
            view, 0, None, max_elements=min(512, max(1, desc.numel))
        )
        spark = sparkline(values, width=72)
        finite = []
        for value in values:
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            if number == number and number not in (float("inf"), float("-inf")):
                finite.append(number)
        text = Text()
        text.append(spark or "(no data)", style="bold magenta")
        if finite:
            text.append(
                "\nmin %.6g   max %.6g   sampled %d elements"
                % (min(finite), max(finite), len(values)),
                style="dim",
            )
        return Panel(text, title="Sparkline", border_style="magenta", box=box.ROUNDED)

    def _build_heatmap_panel(self, view: TensorView):
        desc = view.descriptor
        total = slice_count(desc)
        if total < 1:
            total = 1
        if self.slice_index < 0:
            self.slice_index = 0
        if self.slice_index >= total:
            self.slice_index = total - 1
        preview = heatmap_preview(
            view, max_rows=18, max_cols=48, slice_index=self.slice_index
        )
        return Panel(
            build_heatmap_text(preview),
            title="2D matrix preview (a/d slice)",
            border_style="green",
            box=box.ROUNDED,
        )

    def _build_histogram_panel(self, view: TensorView):
        hist = tensor_histogram(
            view, bins=32, max_elements=min(self.stats_budget, 20_000)
        )
        return Panel(
            build_histogram_text(hist, width=40, max_rows=16),
            title="Histogram",
            border_style="cyan",
            box=box.ROUNDED,
        )

    def _sample_window(self, view: TensorView):
        numel = view.descriptor.numel
        page = self.sample_page
        if numel <= 0:
            return 0, 0
        last_start = ((numel - 1) // page) * page
        if self.sample_start < 0:
            self.sample_start = 0
        if self.sample_start > last_start:
            self.sample_start = last_start
        count = min(page, numel - self.sample_start)
        return self.sample_start, count

    def _build_samples(self, view: TensorView):
        start, count = self._sample_window(view)
        return build_samples_table(view, start, count)

    def _build_bits(self, view: TensorView):
        start, count = self._sample_window(view)
        return build_bits_table(view, start, count)

    def _build_hex(self, view: TensorView):
        data_size = view.descriptor.data_size
        if self.hex_offset < 0:
            self.hex_offset = 0
        if self.hex_offset >= data_size:
            self.hex_offset = 0
        length = min(self.hex_page, data_size - self.hex_offset)
        return build_hex_table(view, self.hex_offset, length, 16)

    def _apply_toggles(self) -> None:
        try:
            self.query_one("#detail-bits", Static).styles.display = (
                "block" if self.show_bits else "none"
            )
            self.query_one("#detail-hex", Static).styles.display = (
                "block" if self.show_hex else "none"
            )
        except Exception:
            pass

    def _set_status(self, text: str) -> None:
        self.query_one("#status-label", Label).update(Text(text))

    # -- export / compare --------------------------------------------------

    def _run_compare(self) -> None:
        view = self._selected_view()
        if self.qbin is None or view is None:
            self._set_status("No tensor selected to compare")
            return
        target = self.query_one("#compare-input", Input).value.strip()
        if not target:
            self._set_static(
                "detail-compare",
                build_error_renderable(
                    QbinError("bad_argument", "enter a tensor name or index to compare with")
                ),
            )
            self._set_status("Compare needs a target tensor")
            return
        try:
            other = self.qbin.resolve_tensor(target)
            result = compare_tensors(
                view, other, max_elements=max(self.stats_budget * 5, 50_000),
                tolerance=1e-6, rel_tolerance=1e-5,
            )
            self._set_static("detail-compare", build_compare_renderable(result))
            self._set_status(
                "Compared %s vs %s: %s"
                % (
                    view.name, other.name,
                    "all close" if result.allclose else "%d mismatch%s" % (
                        result.mismatches, "" if result.mismatches == 1 else "es"
                    ),
                )
            )
        except Exception as exc:
            self._set_static("detail-compare", build_error_renderable(exc))
            self._set_status("Compare failed")

    def _export(self, fmt: str) -> None:
        view = self._selected_view()
        if view is None:
            self._set_status("No tensor selected to export")
            return
        raw_path = self.query_one("#export-path", Input).value.strip()
        if not raw_path:
            safe_name = "".join(
                ch if (ch.isalnum() or ch in "._-") else "_" for ch in view.name
            ) or "tensor"
            raw_path = os.path.join(".", "%s.%s" % (safe_name, fmt))
        try:
            if fmt == "json":
                content = export_tensor_json(
                    view, sample_limit=100_000, stats_max_elements=self.stats_budget
                )
            else:
                content = export_tensor_csv(view, sample_limit=100_000)
            with open(raw_path, "w", encoding="utf-8") as handle:
                handle.write(content)
        except Exception as exc:
            self._set_static("detail-compare", build_error_renderable(exc))
            self._set_status("Export failed: %s" % render_error_plain(exc))
            return
        size = len(content.encode("utf-8"))
        panel = Panel(
            Text(
                "Exported %s (%s, %s) to %s\nstats range/sample budget: %s"
                % (
                    view.name, view.descriptor.shape_text, format_bytes(size),
                    os.path.abspath(raw_path), format_int(self.stats_budget),
                )
            ),
            title="Export complete",
            border_style="green",
            box=box.ROUNDED,
        )
        self._set_static("detail-compare", panel)
        self._set_status("Exported %s (%s)" % (raw_path, format_bytes(size)))

    # -- actions -----------------------------------------------------------

    def action_focus_search(self) -> None:
        self.query_one("#search", Input).focus()

    def action_focus_compare(self) -> None:
        self.query_one("#compare-input", Input).focus()

    def _step_slice(self, delta: int) -> None:
        view = self._selected_view()
        if view is None:
            return
        total = slice_count(view.descriptor)
        if total <= 1:
            self._set_status("Tensor has no leading slice dimensions")
            return
        self.slice_index = (self.slice_index + delta) % total
        self._refresh_detail(view)
        self._set_status("Slice %d / %d" % (self.slice_index + 1, total))

    def action_prev_slice(self) -> None:
        self._step_slice(-1)

    def action_next_slice(self) -> None:
        self._step_slice(1)

    def _step_samples(self, delta: int) -> None:
        view = self._selected_view()
        if view is None:
            return
        numel = view.descriptor.numel
        page = self.sample_page
        last_start = ((max(1, numel) - 1) // page) * page
        new_start = self.sample_start + delta * page
        self.sample_start = max(0, min(last_start, new_start))
        self._refresh_detail(view)
        self._set_status(
            "Samples starting at %s / %s" % (
                format_int(self.sample_start), format_int(numel)
            )
        )

    def action_prev_samples(self) -> None:
        self._step_samples(-1)

    def action_next_samples(self) -> None:
        self._step_samples(1)

    def _step_hex(self, delta: int) -> None:
        view = self._selected_view()
        if view is None:
            return
        data_size = view.descriptor.data_size
        last_start = ((max(1, data_size) - 1) // self.hex_page) * self.hex_page
        self.hex_offset = max(
            0, min(last_start, self.hex_offset + delta * self.hex_page)
        )
        self._refresh_detail(view)
        self._set_status(
            "Hex offset 0x%X / 0x%X" % (self.hex_offset, data_size)
        )

    def action_prev_hex(self) -> None:
        self._step_hex(-1)

    def action_next_hex(self) -> None:
        self._step_hex(1)

    def action_toggle_bits(self) -> None:
        self.show_bits = not self.show_bits
        self._apply_toggles()
        self._set_status("Raw bits view %s" % ("shown" if self.show_bits else "hidden"))

    def action_toggle_hex(self) -> None:
        self.show_hex = not self.show_hex
        self._apply_toggles()
        self._set_status("Hexview %s" % ("shown" if self.show_hex else "hidden"))

    def action_export_json(self) -> None:
        self._export("json")

    def action_reload(self) -> None:
        self._load_qbin()


def run_tui(path: str, verify_crc: bool = True,
            stats_budget: int = 20_000) -> None:
    """Launch the full-screen Textual tensor inspector."""
    app = TensorInspectorApp(path, verify_crc=verify_crc, stats_budget=stats_budget)
    app.run()
