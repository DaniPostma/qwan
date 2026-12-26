"""Studio modal, dialog, wizard, sheet, and overlay system.

This package replaces the Run 3 single-file ``studio.shell.modals`` module
while preserving its public API (``ModalButton``, ``ModalSpec``,
``ModalState``, ``ModalOutcome``, ``ModalManager``, and the spec factories).
Run 4 adds:

* layered overlay management and z-order (:mod:`.overlay`, :mod:`.stack`);
* focus trapping, focus save/restore, and keyboard/mouse normalization
  (:mod:`.focus`, :mod:`.input`, :mod:`.escape`);
* confirmation and prompt dialogs with busy/error/inline-help states
  (:mod:`.confirm`, :mod:`.prompt`);
* a multi-step wizard shell with validation and a step rail (:mod:`.wizard`);
* sheet and drawer controllers with resize, scrolling, and focus restore
  (:mod:`.sheet`);
* best-effort backdrop treatment across render tiers (:mod:`.backdrop`);
* pure-stdlib layout geometry (:mod:`.layout`) and a deterministic plain /
  16-color cell renderer (:mod:`.render`).

Everything here imports using only the Python standard library; Rich and
Textual integration stays in the existing shell integration layer.
"""

from __future__ import annotations

from .backdrop import (
    BackdropSpec,
    BackdropTreatment,
    RenderTier,
    apply_backdrop_rows,
    resolve_backdrop,
    scrim_cells,
    scrim_spans,
)
from .confirm import ConfirmDialog, combine_consequence, reversibility_note
from .escape import (
    EscapeAction,
    EscapeContext,
    EscapeDecision,
    EscapeRouter,
    resolve_back_key,
    resolve_backdrop_click,
    resolve_escape,
    resolve_interrupt,
)
from .focus import (
    FocusMemory,
    FocusRestore,
    FocusRestoreResult,
    FocusSnapshot,
    FocusTarget,
    FocusTrap,
    modal_targets,
)
from .input import (
    HitKind,
    HitResult,
    KeyEvent,
    KeyResult,
    MouseButton,
    MouseEvent,
    MouseResult,
    filter_items,
    geometry_hit,
    key_event,
    mouse_event,
    normalize_button,
    normalize_key,
    sheet_hit,
)
from .layout import (
    ModalGeometry,
    OverlayRect,
    cell_width,
    modal_body_geometry,
    modal_layout,
    modal_rect,
    point_in,
    sheet_rect,
    wrap_line_count,
)
from .manager import ModalManager
from .models import (
    BackdropMode,
    DialogStatus,
    ModalButton,
    ModalKind,
    ModalOutcome,
    ModalSpec,
    ModalState,
    OverlayLayer,
    confirm_spec,
    error_spec,
    help_spec,
    input_spec,
    notifications_spec,
    onboarding_spec,
)
from .overlay import OverlayEntry, OverlayManager
from .prompt import PromptDialog, PromptModel
from .render import (
    ANSI16_PALETTE,
    ASCII_GLYPHS,
    UNICODE_GLYPHS,
    Ansi16Style,
    Cell,
    CellBuffer,
    Glyphs,
    RenderResult,
    glyphs_for,
    render_modal,
    render_overlay,
    render_sheet,
    render_wizard,
    resolve_ascii,
    strip_ansi,
)
from .sheet import (
    DrawerSide,
    SheetController,
    SheetMode,
    SheetSide,
    SheetSpec,
    SheetState,
    close_rect,
    normalize_mode,
    normalize_side,
    sheet_close_rect,
)
from .stack import (
    ModalFrame,
    ModalStack,
    backdrop_for_spec,
    make_frame,
    targets_for_spec,
)
from .wizard import (
    WizardController,
    WizardField,
    WizardSpec,
    WizardState,
    WizardStep,
    onboarding_wizard,
    wizard_spec,
)

__all__ = [
    # Models and legacy-compatible API
    "BackdropMode",
    "DialogStatus",
    "ModalButton",
    "ModalKind",
    "ModalOutcome",
    "ModalSpec",
    "ModalState",
    "OverlayLayer",
    "confirm_spec",
    "error_spec",
    "help_spec",
    "input_spec",
    "notifications_spec",
    "onboarding_spec",
    # Manager, overlay, stack
    "ModalManager",
    "ModalFrame",
    "ModalStack",
    "OverlayEntry",
    "OverlayManager",
    "backdrop_for_spec",
    "make_frame",
    "targets_for_spec",
    # Focus, input, escape
    "EscapeAction",
    "EscapeContext",
    "EscapeDecision",
    "EscapeRouter",
    "FocusMemory",
    "FocusRestore",
    "FocusRestoreResult",
    "FocusSnapshot",
    "FocusTarget",
    "FocusTrap",
    "HitKind",
    "HitResult",
    "KeyEvent",
    "KeyResult",
    "MouseButton",
    "MouseEvent",
    "MouseResult",
    "filter_items",
    "geometry_hit",
    "key_event",
    "modal_targets",
    "mouse_event",
    "normalize_button",
    "normalize_key",
    "resolve_back_key",
    "resolve_backdrop_click",
    "resolve_escape",
    "resolve_interrupt",
    "sheet_hit",
    # Dialogs and patterns
    "ConfirmDialog",
    "PromptDialog",
    "PromptModel",
    "DrawerSide",
    "SheetController",
    "SheetMode",
    "SheetSide",
    "SheetSpec",
    "SheetState",
    "WizardController",
    "WizardField",
    "WizardSpec",
    "WizardState",
    "WizardStep",
    "close_rect",
    "combine_consequence",
    "normalize_mode",
    "normalize_side",
    "onboarding_wizard",
    "reversibility_note",
    "sheet_close_rect",
    "wizard_spec",
    # Backdrop, layout, renderer
    "ANSI16_PALETTE",
    "ASCII_GLYPHS",
    "UNICODE_GLYPHS",
    "Ansi16Style",
    "BackdropSpec",
    "BackdropTreatment",
    "Cell",
    "CellBuffer",
    "Glyphs",
    "ModalGeometry",
    "OverlayRect",
    "RenderResult",
    "RenderTier",
    "apply_backdrop_rows",
    "cell_width",
    "glyphs_for",
    "modal_body_geometry",
    "modal_layout",
    "modal_rect",
    "point_in",
    "render_modal",
    "render_overlay",
    "render_sheet",
    "render_wizard",
    "resolve_ascii",
    "resolve_backdrop",
    "scrim_cells",
    "scrim_spans",
    "sheet_rect",
    "strip_ansi",
    "wrap_line_count",
]
