"""Traceback extraction, repetition folding and library-frame collapsing."""

from __future__ import annotations

import os
import sys
import traceback
from dataclasses import dataclass, field
from types import TracebackType
from typing import Iterable, Optional, Sequence, Union


DEFAULT_LIBRARY_MARKERS = (
    "/site-packages/",
    "/dist-packages/",
    "/lib/python",
    "/lib64/python",
    "\\site-packages\\",
    "\\dist-packages\\",
    "\\Lib\\",
)

_INTERNAL_MARKERS = (
    "/shell/errors/",
    "\\shell\\errors\\",
)


@dataclass(frozen=True)
class Frame:
    filename: str
    lineno: int
    function: str
    line: str = ""

    @property
    def is_library(self) -> bool:
        return is_library_frame(self)

    @property
    def is_internal(self) -> bool:
        return any(marker in self.filename for marker in _INTERNAL_MARKERS)

    @property
    def location(self) -> str:
        return f"{self.filename}:{self.lineno}"

    def to_dict(self) -> dict[str, object]:
        return {
            "file": self.filename,
            "line": self.lineno,
            "function": self.function,
            "source": self.line,
        }


@dataclass(frozen=True)
class StackFold:
    count: int
    description: str

    def to_dict(self) -> dict[str, object]:
        return {"folded": self.count, "description": self.description}


@dataclass
class CollapsedStack:
    items: list[Union[Frame, StackFold]] = field(default_factory=list)
    total_frames: int = 0
    shown_frames: int = 0

    @property
    def hidden_frames(self) -> int:
        return max(0, self.total_frames - self.shown_frames)

    def render_lines(self, *, max_width: Optional[int] = None) -> list[str]:
        lines: list[str] = []
        for item in self.items:
            if isinstance(item, StackFold):
                lines.append(f"  ... {item.description}")
                continue
            line = f"  at {item.filename}:{item.lineno} in {item.function}"
            if item.line:
                snippet = item.line.strip()
                if max_width is not None and len(snippet) > max_width:
                    snippet = snippet[: max(0, max_width - 1)] + "…"
                line += f"  [{snippet}]"
            lines.append(line)
        return lines


@dataclass
class StackTraceData:
    exception_type: str
    message: str
    frames: list[Frame] = field(default_factory=list)
    chain: list["StackTraceData"] = field(default_factory=list)
    module: str = ""

    def collapsed(
        self,
        *,
        max_frames: int = 10,
        hide_library: bool = True,
        fold_repetitions: bool = True,
        hide_internal: bool = False,
        library_prefixes: Optional[Sequence[str]] = None,
    ) -> CollapsedStack:
        return collapse_frames(
            self.frames,
            max_frames=max_frames,
            hide_library=hide_library,
            fold_repetitions=fold_repetitions,
            hide_internal=hide_internal,
            library_prefixes=library_prefixes,
        )

    def render_plain(
        self,
        *,
        max_frames: int = 10,
        hide_library: bool = True,
        fold_repetitions: bool = True,
        hide_internal: bool = False,
        show_chain: bool = True,
    ) -> str:
        lines = self._header_lines()
        collapsed = self.collapsed(
            max_frames=max_frames,
            hide_library=hide_library,
            fold_repetitions=fold_repetitions,
            hide_internal=hide_internal,
        )
        lines.extend(collapsed.render_lines())
        if show_chain:
            for cause in self.chain:
                lines.append("")
                lines.append(f"During handling of: {cause.exception_type}: {cause.message}")
                lines.extend(cause.render_plain(
                    max_frames=max_frames,
                    hide_library=hide_library,
                    fold_repetitions=fold_repetitions,
                    hide_internal=hide_internal,
                    show_chain=False,
                ))
        return "\n".join(lines)

    def _header_lines(self) -> list[str]:
        name = f"{self.module}.{self.exception_type}" if self.module and self.module != "builtins" else self.exception_type
        return [f"{name}: {self.message}"]

    def to_dict(self) -> dict[str, object]:
        return {
            "exception_type": self.exception_type,
            "message": self.message,
            "frames": [frame.to_dict() for frame in self.frames],
            "chain": [item.to_dict() for item in self.chain],
        }


def is_library_frame(frame: Frame, prefixes: Optional[Sequence[str]] = None) -> bool:
    markers = tuple(prefixes) if prefixes else DEFAULT_LIBRARY_MARKERS
    filename = frame.filename.replace("\\", "/")
    for marker in markers:
        normalized = marker.replace("\\", "/")
        if normalized and normalized in filename:
            return True
    if filename.startswith("<") and filename.endswith(">"):
        return True
    return False


def frames_from_traceback(
    tb: Optional[TracebackType],
    *,
    include_internal: bool = True,
) -> list[Frame]:
    frames: list[Frame] = []
    if tb is None:
        return frames
    try:
        summary = traceback.extract_tb(tb)
    except Exception:
        return frames
    for item in summary:
        frame = Frame(
            filename=item.filename,
            lineno=int(item.lineno or 0),
            function=item.name or "<module>",
            line=item.line or "",
        )
        if not include_internal and frame.is_internal:
            continue
        frames.append(frame)
    return frames


def frames_from_current_stack(
    *,
    skip: int = 0,
    limit: Optional[int] = None,
    include_internal: bool = True,
) -> list[Frame]:
    raw = traceback.extract_stack()
    if skip:
        raw = raw[: max(0, len(raw) - skip)]
    if limit is not None:
        raw = raw[-limit:]
    frames: list[Frame] = []
    for item in raw:
        frame = Frame(
            filename=item.filename,
            lineno=int(item.lineno or 0),
            function=item.name or "<module>",
            line=item.line or "",
        )
        if not include_internal and frame.is_internal:
            continue
        frames.append(frame)
    return frames


def stacktrace_from_exception(
    exc: BaseException,
    *,
    tb: Optional[TracebackType] = None,
    include_chain: bool = True,
    include_internal: bool = True,
) -> StackTraceData:
    """Extract a structured stack trace from an exception and its cause chain."""
    active_tb = tb if tb is not None else exc.__traceback__
    data = StackTraceData(
        exception_type=type(exc).__name__,
        message=str(exc),
        frames=frames_from_traceback(active_tb, include_internal=include_internal),
        module=type(exc).__module__,
    )
    if include_chain:
        seen = {id(exc)}
        cursor = exc.__cause__ or exc.__context__
        depth = 0
        while cursor is not None and id(cursor) not in seen and depth < 5:
            seen.add(id(cursor))
            data.chain.append(
                stacktrace_from_exception(
                    cursor,
                    include_chain=False,
                    include_internal=include_internal,
                )
            )
            cursor = cursor.__cause__ or cursor.__context__
            depth += 1
    return data


def stacktrace_from_text(text: str, *, exception_type: str = "Exception", message: str = "") -> StackTraceData:
    """Parse a standard Python traceback string into structured frames.

    Useful when an exception occurred in a worker process and only its text
    was returned to the CLI.
    """
    lines = text.replace("\r\n", "\n").split("\n")
    frames: list[Frame] = []
    last_message = message
    for line in lines:
        stripped = line.strip()
        if stripped.startswith('File "') and '", line ' in stripped:
            try:
                filename_part, rest = stripped.split('File "', 1)[1].split('", line ', 1)
                lineno_part, func_part = rest.split(", in ", 1)
                frame = Frame(
                    filename=filename_part,
                    lineno=int(lineno_part.strip()),
                    function=func_part.strip(),
                    line="",
                )
                frames.append(frame)
            except (ValueError, IndexError):
                continue
        elif stripped and not stripped.startswith(("Traceback", "File ", "during handling", "The above")):
            if not line.startswith(" "):
                last_message = stripped
    # Attach the source line that follows each File entry when present.
    source_iter = iter(lines)
    source_lines = list(source_iter)
    frame_index = 0
    for idx, line in enumerate(source_lines):
        if line.strip().startswith('File "') and frame_index < len(frames):
            if idx + 1 < len(source_lines):
                candidate = source_lines[idx + 1].strip()
                if candidate and not candidate.startswith('File "') and not candidate.startswith("Traceback"):
                    existing = frames[frame_index]
                    frames[frame_index] = Frame(
                        filename=existing.filename,
                        lineno=existing.lineno,
                        function=existing.function,
                        line=candidate,
                    )
            frame_index += 1
    final_type = exception_type
    final_message = last_message or message
    if ":" in final_message and not message:
        possible_type, possible_msg = final_message.split(":", 1)
        if possible_type.strip().replace("_", "").isalnum() and " " not in possible_type.strip():
            final_type = possible_type.strip()
            final_message = possible_msg.strip()
    return StackTraceData(exception_type=final_type, message=final_message, frames=frames)


def _collapse_repetitions(frames: Sequence[Frame], *, max_run: int = 2) -> list[Union[Frame, StackFold]]:
    """Fold long runs of the same recursive function or exact same line."""
    result: list[Union[Frame, StackFold]] = []
    index = 0
    total = len(frames)
    while index < total:
        frame = frames[index]
        # Exact identical-frame runs first.
        run_end = index + 1
        while (
            run_end < total
            and frames[run_end].filename == frame.filename
            and frames[run_end].lineno == frame.lineno
            and frames[run_end].function == frame.function
        ):
            run_end += 1
        run_length = run_end - index
        if run_length > max_run + 1:
            result.append(frame)
            result.append(StackFold(run_length - 2, f"previous frame repeated {run_length - 2} more times"))
            result.append(frames[run_end - 1])
            index = run_end
            continue
        # Recursive calls into the same function across neighbouring lines.
        func_end = index + 1
        while (
            func_end < total
            and frames[func_end].filename == frame.filename
            and frames[func_end].function == frame.function
        ):
            func_end += 1
        func_length = func_end - index
        if func_length > max_run + 1:
            result.append(frame)
            result.append(StackFold(func_length - 2, f"recursive calls to {frame.function} repeated {func_length - 2} more times"))
            result.append(frames[func_end - 1])
            index = func_end
            continue
        result.append(frame)
        index += 1
    return result


def collapse_frames(
    frames: Sequence[Frame],
    *,
    max_frames: int = 10,
    hide_library: bool = True,
    fold_repetitions: bool = True,
    hide_internal: bool = False,
    library_prefixes: Optional[Sequence[str]] = None,
) -> CollapsedStack:
    """Collapse repeated/library frames and cap the visible frame count.

    The last frame (where the exception originated) is always retained when
    possible so the offending line stays visible.
    """
    total = len(frames)
    working: list[Frame] = list(frames)
    if hide_internal:
        working = [frame for frame in working if not frame.is_internal]
    if not working:
        return CollapsedStack(items=[], total_frames=total, shown_frames=0)

    # 1. Fold repetitions per contiguous run.
    if fold_repetitions:
        items: list[Union[Frame, StackFold]] = _collapse_repetitions(working)
    else:
        items = list(working)

    # 2. Collapse runs of library frames (never drop the final origin frame).
    if hide_library:
        collapsed: list[Union[Frame, StackFold]] = []
        library_run: list[Frame] = []
        for item in items:
            if isinstance(item, Frame) and item.is_library:
                library_run.append(item)
                continue
            if library_run:
                collapsed.extend(_fold_library_run(library_run))
                library_run = []
            collapsed.append(item)
        if library_run:
            collapsed.extend(_fold_library_run(library_run))
        items = collapsed

    # 3. Cap the number of visible frames, preserving first and last frames.
    visible_indices = [i for i, item in enumerate(items) if isinstance(item, Frame)]
    visible_count = len(visible_indices)
    shown_frames = visible_count
    if max_frames >= 0 and visible_count > max_frames:
        if max_frames == 0:
            items = [StackFold(visible_count, f"{visible_count} frames omitted")]
            shown_frames = 0
        else:
            head_count = max(1, max_frames // 2)
            tail_count = max(0, max_frames - head_count - 1)
            if tail_count == 0 and max_frames >= 2:
                head_count = max_frames - 1
                tail_count = 1
            keep_indices = set(visible_indices[:head_count] + visible_indices[len(visible_indices) - tail_count:])
            omitted = visible_count - len(keep_indices)
            new_items: list[Union[Frame, StackFold]] = []
            folded_placeholder = False
            for index, item in enumerate(items):
                if isinstance(item, Frame):
                    if index in keep_indices:
                        new_items.append(item)
                    elif not folded_placeholder:
                        new_items.append(StackFold(omitted, f"{omitted} frame(s) omitted"))
                        folded_placeholder = True
                else:
                    # Keep existing folds that sit between retained frames.
                    new_items.append(item)
            # Merge duplicate adjacent omission folds defensively.
            merged: list[Union[Frame, StackFold]] = []
            for item in new_items:
                if (
                    isinstance(item, StackFold)
                    and merged
                    and isinstance(merged[-1], StackFold)
                    and "omitted" in item.description
                    and "omitted" in merged[-1].description
                ):
                    merged[-1] = StackFold(
                        merged[-1].count + item.count,
                        f"{merged[-1].count + item.count} frame(s) omitted",
                    )
                else:
                    merged.append(item)
            items = merged
            shown_frames = len(keep_indices)

    return CollapsedStack(items=items, total_frames=total, shown_frames=shown_frames)


def _fold_library_run(run: list[Frame], keep_tail: int = 1) -> list[Union[Frame, StackFold]]:
    """Fold a run of library frames into a summary, keeping the last if tiny."""
    if len(run) <= 1:
        # Keep a lone library frame so the origin is never hidden entirely.
        return [run[0]] if run else []
    keep = min(keep_tail, len(run))
    head = run[:-keep] if keep else run
    tail = run[-keep:] if keep else []
    result: list[Union[Frame, StackFold]] = []
    if head:
        result.append(StackFold(len(head), f"{len(head)} library frame(s) omitted"))
    result.extend(tail)
    return result


def format_stack(
    stack: Union[StackTraceData, Sequence[Frame], TracebackType, None],
    *,
    max_frames: int = 10,
    hide_library: bool = True,
    fold_repetitions: bool = True,
) -> str:
    if stack is None:
        return ""
    if isinstance(stack, StackTraceData):
        return stack.render_plain(
            max_frames=max_frames,
            hide_library=hide_library,
            fold_repetitions=fold_repetitions,
        )
    if isinstance(stack, TracebackType):
        frames = frames_from_traceback(stack)
        collapsed = collapse_frames(frames, max_frames=max_frames, hide_library=hide_library, fold_repetitions=fold_repetitions)
        return "\n".join(collapsed.render_lines())
    collapsed = collapse_frames(list(stack), max_frames=max_frames, hide_library=hide_library, fold_repetitions=fold_repetitions)
    return "\n".join(collapsed.render_lines())


__all__ = [
    "DEFAULT_LIBRARY_MARKERS",
    "Frame",
    "StackFold",
    "CollapsedStack",
    "StackTraceData",
    "is_library_frame",
    "frames_from_traceback",
    "frames_from_current_stack",
    "stacktrace_from_exception",
    "stacktrace_from_text",
    "collapse_frames",
    "format_stack",
]
