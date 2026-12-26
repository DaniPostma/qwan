"""Safe removal of QWAN-managed marker blocks from shell startup files.

Only text between paired marker lines is removed. Everything else in the
user's shell profile is preserved byte-for-byte (apart from atomic rewrite
mechanics). Unbalanced markers are never guessed at: they are reported and left
untouched so the user can inspect them.
"""

from __future__ import annotations

import os
import re
import stat
import tempfile
from typing import Iterable

CANONICAL_START = "# >>> qwan >>>"
CANONICAL_END = "# <<< qwan <<<"

_START_RE = re.compile(r"^\s*#\s*>>>\s*qwan(?:\s+([A-Za-z0-9_.-]+))?\s*>>>\s*$", re.IGNORECASE)
_END_RE = re.compile(r"^\s*#\s*<<<\s*qwan(?:\s+([A-Za-z0-9_.-]+))?\s*<<<\s*$", re.IGNORECASE)

# Marker pairs used by QWAN installers across shell snippets. The generic
# `qwan` tag covers all of these; explicit pairs are kept for convenience.
DEFAULT_MARKER_PAIRS: tuple[tuple[str, str], ...] = (
    (CANONICAL_START, CANONICAL_END),
    ("# >>> qwan initialize >>>", "# <<< qwan initialize <<<"),
    ("# >>> qwan init >>>", "# <<< qwan init <<<"),
    ("# >>> qwan path >>>", "# <<< qwan path <<<"),
    ("# >>> qwan shell >>>", "# <<< qwan shell <<<"),
    ("# >>> qwan completions >>>", "# <<< qwan completions <<<"),
)


def has_qwan_marker(text: str) -> bool:
    for line in text.splitlines():
        if _START_RE.match(line) or _END_RE.match(line):
            return True
    return False


def _match_marker(line: str, custom_pairs: Iterable[tuple[str, str]]) -> tuple[str, str, str] | None:
    """Return ``('start'|'end', tag, marker)`` if *line* is a marker line."""

    stripped = line.strip()
    for start, end in custom_pairs:
        if stripped == start.strip():
            return ("start", start.strip(), start.strip())
        if stripped == end.strip():
            return ("end", start.strip(), end.strip())
    match = _START_RE.match(line)
    if match:
        tag = (match.group(1) or "").lower()
        return ("start", tag, stripped)
    match = _END_RE.match(line)
    if match:
        tag = (match.group(1) or "").lower()
        return ("end", tag, stripped)
    return None


def find_qwan_blocks(
    text: str, custom_pairs: Iterable[tuple[str, str]] = ()
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Locate paired marker blocks and unbalanced marker lines.

    Returns ``(blocks, unbalanced)`` where each block/line uses 1-based line
    numbers. Balanced blocks are non-overlapping.
    """

    pairs = list(custom_pairs)
    lines = text.splitlines(keepends=True)
    blocks: list[dict[str, object]] = []
    unbalanced: list[dict[str, object]] = []
    i = 0
    while i < len(lines):
        marker = _match_marker(lines[i], pairs)
        if marker is None or marker[0] != "start":
            if marker is not None and marker[0] == "end":
                unbalanced.append(
                    {
                        "line": i + 1,
                        "kind": "end",
                        "marker": marker[2],
                        "text": lines[i].rstrip("\r\n"),
                    }
                )
            i += 1
            continue
        start_tag = marker[1]
        start_text = marker[2]
        end_index: int | None = None
        j = i + 1
        while j < len(lines):
            end_marker = _match_marker(lines[j], pairs)
            if end_marker is not None and end_marker[0] == "end":
                if end_marker[1] == start_tag:
                    end_index = j
                    break
                # A different marker type starts before this one closed:
                # the original start marker is unbalanced.
                if end_marker[0] == "end":
                    break
            j += 1
        if end_index is None:
            unbalanced.append(
                {
                    "line": i + 1,
                    "kind": "start",
                    "marker": start_text,
                    "text": lines[i].rstrip("\r\n"),
                }
            )
            i += 1
            continue
        blocks.append(
            {
                "start_line": i + 1,
                "end_line": end_index + 1,
                "start_marker": start_text,
                "end_marker": lines[end_index].strip(),
                "tag": start_tag,
                "line_count": end_index - i + 1,
            }
        )
        i = end_index + 1
    return blocks, unbalanced


def strip_qwan_blocks(
    text: str, custom_pairs: Iterable[tuple[str, str]] = ()
) -> tuple[str, list[dict[str, object]], list[dict[str, object]]]:
    """Remove balanced QWAN marker blocks, returning new text and metadata."""

    blocks, unbalanced = find_qwan_blocks(text, custom_pairs)
    if not blocks:
        return text, blocks, unbalanced

    lines = text.splitlines(keepends=True)
    removed = [False] * len(lines)
    for block in blocks:
        start = int(block["start_line"]) - 1
        end = int(block["end_line"]) - 1
        for index in range(start, end + 1):
            removed[index] = True

    # Drop one redundant blank line that directly followed a removed block
    # when the line before the block was also blank. This avoids leaving
    # double blank lines in common `~/.bashrc` layouts without rewriting
    # unrelated content.
    for block in blocks:
        start = int(block["start_line"]) - 1
        end = int(block["end_line"]) - 1
        prev_index = start - 1
        next_index = end + 1
        if (
            prev_index >= 0
            and next_index < len(lines)
            and not removed[prev_index]
            and not removed[next_index]
            and lines[prev_index].strip() == ""
            and lines[next_index].strip() == ""
            and lines[next_index].endswith(("\n", "\r"))
        ):
            removed[next_index] = True

    kept = [line for index, line in enumerate(lines) if not removed[index]]
    return "".join(kept), blocks, unbalanced


def read_text_for_edit(path: str) -> str:
    with open(path, "r", encoding="utf-8", errors="surrogateescape", newline="") as handle:
        return handle.read()


def atomic_write_text(path: str, text: str) -> None:
    """Atomically replace *path* with *text*, preserving mode and ownership."""

    directory = os.path.dirname(path) or "."
    try:
        original_stat = os.stat(path)
    except OSError:
        original_stat = None
    fd, temp_path = tempfile.mkstemp(prefix=".qwan-uninstall-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(
            fd, "w", encoding="utf-8", errors="surrogateescape", newline=""
        ) as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if original_stat is not None:
            try:
                os.chmod(temp_path, stat.S_IMODE(original_stat.st_mode))
            except OSError:
                pass
            try:
                if os.geteuid() == 0:
                    os.chown(temp_path, original_stat.st_uid, original_stat.st_gid)
            except (AttributeError, OSError, PermissionError):
                pass
        os.replace(temp_path, path)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def remove_qwan_blocks_from_file(
    path: str,
    custom_pairs: Iterable[tuple[str, str]] = (),
    *,
    dry_run: bool = False,
) -> dict[str, object]:
    """Edit one shell rc file in place. Returns a structured result dict."""

    result: dict[str, object] = {
        "path": path,
        "blocks_removed": 0,
        "blocks": [],
        "unbalanced": [],
        "changed": False,
        "error": None,
    }
    try:
        original = read_text_for_edit(path)
    except FileNotFoundError:
        result["error"] = None
        result["missing"] = True
        return result
    except OSError as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        return result

    new_text, blocks, unbalanced = strip_qwan_blocks(original, custom_pairs)
    result["blocks"] = blocks
    result["unbalanced"] = unbalanced
    if unbalanced:
        result["error"] = f"{len(unbalanced)} unbalanced QWAN marker line(s) left untouched"
    if new_text == original:
        return result
    result["changed"] = True
    result["blocks_removed"] = len(blocks)
    if dry_run:
        return result
    try:
        atomic_write_text(path, new_text)
    except OSError as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["changed"] = False
    return result
