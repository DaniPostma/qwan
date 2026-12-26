"""Self-contained byte-level tokenizer fallback for the serve API.

The full compiled tokenizer lives inside a ``.qbin`` artifact and is exposed
through a runtime adapter when available.  This module implements the fixed
v2 token layout (12 specials, bytes 12..267) plus the normalization, special
matching, BOS/EOS, and truncation rules from ``docs/spec/tokenizer.md``.  It is
deterministic, lossless in raw-byte mode, and never contacts an external
service.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple


SPECIAL_TOKEN_NAMES: Tuple[str, ...] = (
    "pad",
    "unk",
    "bos",
    "eos",
    "sep",
    "mask",
    "user",
    "assistant",
    "system",
    "tool",
    "think_open",
    "think_close",
)

SPECIAL_TOKEN_LITERALS: Tuple[str, ...] = (
    "<pad>",
    "<unk>",
    "<bos>",
    "<eos>",
    "<sep>",
    "<mask>",
    "<user>",
    "<assistant>",
    "<system>",
    "<tool>",
    "\x3cthink\x3e",
    "\x3c/think\x3e",
)

SPECIAL_COUNT = 12
BYTE_TOKEN_OFFSET = 12
BYTE_TOKEN_END = 268
BASE_VOCAB_SIZE = 268
BOS_ID = 2
EOS_ID = 3
PAD_ID = 0
UNK_ID = 1


@dataclass(frozen=True)
class TokenPiece:
    id: int
    kind: str  # "special" or "byte"
    text: str
    byte: Optional[int] = None
    name: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "text": self.text,
        }
        if self.byte is not None:
            data["byte"] = self.byte
        if self.name is not None:
            data["name"] = self.name
        return data


def _display_byte(value: int) -> str:
    if value == 9:
        return "\\t"
    if value == 10:
        return "\\n"
    if value == 13:
        return "\\r"
    if 32 <= value < 127:
        return chr(value)
    return f"\\x{value:02x}"


class ByteTokenizer:
    """Byte-fallback tokenizer implementing the fixed 12-special v2 layout."""

    vocab_size = BASE_VOCAB_SIZE
    special_count = SPECIAL_COUNT
    byte_offset = BYTE_TOKEN_OFFSET
    byte_end = BYTE_TOKEN_END
    default_mode = "bytes"

    def __init__(self, *, parse_special_default: bool = True) -> None:
        self.parse_special_default = bool(parse_special_default)
        # Sort by descending literal byte length, then ascending token ID.
        entries: List[Tuple[bytes, int, str, str]] = []
        for idx, literal in enumerate(SPECIAL_TOKEN_LITERALS):
            entries.append((literal.encode("utf-8"), idx, SPECIAL_TOKEN_NAMES[idx], literal))
        entries.sort(key=lambda item: (-len(item[0]), item[1]))
        self._specials: Tuple[Tuple[bytes, int, str, str], ...] = tuple(entries)

    # ---------------------------------------------------------------- helpers
    def special_literals(self) -> Dict[int, str]:
        return {idx: literal for idx, literal in enumerate(SPECIAL_TOKEN_LITERALS)}

    def special_names(self) -> Dict[int, str]:
        return {idx: name for idx, name in enumerate(SPECIAL_TOKEN_NAMES)}

    def _normalize_span(self, raw: bytes) -> bytes:
        text = raw.decode("utf-8", errors="replace")
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        text = unicodedata.normalize("NFKC", text)
        return text.encode("utf-8")

    def _segments(self, raw: bytes, parse_special: bool) -> List[Tuple[str, Any]]:
        """Split raw bytes into ("special", id) and ("text", bytes) segments."""
        if not parse_special:
            return [("text", raw)] if raw else []
        segments: List[Tuple[str, Any]] = []
        position = 0
        length = len(raw)
        text_start = 0
        while position < length:
            matched: Optional[Tuple[int, bytes, int, str, str]] = None
            for literal_bytes, token_id, name, literal in self._specials:
                if raw.startswith(literal_bytes, position):
                    matched = (token_id, literal_bytes, token_id, name, literal)
                    break
            if matched is None:
                position += 1
                continue
            token_id, literal_bytes, _, _, _ = matched
            if position > text_start:
                segments.append(("text", raw[text_start:position]))
            segments.append(("special", token_id))
            position += len(literal_bytes)
            text_start = position
        if text_start < length:
            segments.append(("text", raw[text_start:]))
        return segments

    def _byte_pieces(self, data: bytes) -> List[TokenPiece]:
        pieces: List[TokenPiece] = []
        for value in data:
            token_id = BYTE_TOKEN_OFFSET + value
            pieces.append(
                TokenPiece(
                    id=token_id,
                    kind="byte",
                    text=_display_byte(value),
                    byte=value,
                )
            )
        return pieces

    def _special_piece(self, token_id: int) -> TokenPiece:
        if 0 <= token_id < SPECIAL_COUNT:
            return TokenPiece(
                id=token_id,
                kind="special",
                text=SPECIAL_TOKEN_LITERALS[token_id],
                name=SPECIAL_TOKEN_NAMES[token_id],
            )
        raise ValueError(f"unknown special token id: {token_id}")

    # ------------------------------------------------------------------- encode
    def encode(
        self,
        text: str,
        *,
        mode: str = "unigram",
        parse_special: Optional[bool] = None,
        add_bos: bool = False,
        add_eos: bool = False,
        raw_bytes: bool = False,
        max_tokens: int = 0,
    ) -> Dict[str, Any]:
        if not isinstance(text, str):
            raise TypeError("text must be a string")
        requested_mode = (mode or "unigram").strip().lower()
        if requested_mode not in ("unigram", "bpe", "bytes", "raw"):
            raise ValueError("mode must be one of: unigram, bpe, bytes, raw")
        use_raw = bool(raw_bytes) or requested_mode == "raw"
        parse = self.parse_special_default if parse_special is None else bool(parse_special)
        if requested_mode in ("unigram", "bpe"):
            effective_mode = "bytes"
            fallback = True
        elif requested_mode == "raw":
            effective_mode = "bytes"
            fallback = False
        else:
            effective_mode = "bytes"
            fallback = False

        raw = text.encode("utf-8", errors="replace")
        pieces: List[TokenPiece] = []
        for kind, value in self._segments(raw, parse_special=parse):
            if kind == "special":
                pieces.append(self._special_piece(int(value)))
            else:
                data = value if use_raw else self._normalize_span(value)
                pieces.extend(self._byte_pieces(data))

        if add_bos and (not pieces or pieces[0].id != BOS_ID):
            pieces.insert(0, self._special_piece(BOS_ID))
        if add_eos and (not pieces or pieces[-1].id != EOS_ID):
            pieces.append(self._special_piece(EOS_ID))
        if max_tokens and max_tokens > 0 and len(pieces) > max_tokens:
            pieces = pieces[: int(max_tokens)]

        ids = [piece.id for piece in pieces]
        return {
            "ids": ids,
            "token_ids": list(ids),
            "tokens": [piece.text for piece in pieces],
            "pieces": [piece.to_dict() for piece in pieces],
            "count": len(ids),
            "mode": effective_mode,
            "requested_mode": requested_mode,
            "fallback": fallback,
            "raw_bytes": use_raw,
            "parse_special": parse,
            "vocab_size": self.vocab_size,
            "special_count": self.special_count,
        }

    # ------------------------------------------------------------------- decode
    def decode_bytes(self, ids: Sequence[int], *, emit_special: bool = True) -> bytes:
        chunks: List[bytes] = []
        for raw_id in ids:
            if isinstance(raw_id, bool):
                raise ValueError("token ids must be integers")
            try:
                token_id = int(raw_id)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"invalid token id: {raw_id!r}") from exc
            if token_id < 0:
                raise ValueError(f"unknown token id: {token_id}")
            if token_id < SPECIAL_COUNT:
                if emit_special:
                    chunks.append(SPECIAL_TOKEN_LITERALS[token_id].encode("utf-8"))
            elif token_id < BYTE_TOKEN_END:
                chunks.append(bytes([token_id - BYTE_TOKEN_OFFSET]))
            else:
                raise ValueError(f"unknown token id: {token_id}")
        return b"".join(chunks)

    def decode(
        self,
        ids: Sequence[int],
        *,
        emit_special: bool = True,
        decode_utf8: bool = True,
    ) -> str | bytes:
        raw = self.decode_bytes(ids, emit_special=emit_special)
        if decode_utf8:
            return raw.decode("utf-8", errors="replace")
        return raw


__all__ = [
    "BASE_VOCAB_SIZE",
    "BOS_ID",
    "BYTE_TOKEN_END",
    "BYTE_TOKEN_OFFSET",
    "ByteTokenizer",
    "EOS_ID",
    "PAD_ID",
    "SPECIAL_COUNT",
    "SPECIAL_TOKEN_LITERALS",
    "SPECIAL_TOKEN_NAMES",
    "TokenPiece",
    "UNK_ID",
]
