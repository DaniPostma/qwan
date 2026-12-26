"""Manifest feed abstraction and parsing.

A feed is any callable/object that returns raw manifest JSON bytes plus a
source description. Concrete feeds cover local files, ``file://`` URLs, HTTP(S)
URLs, and in-memory payloads so tests and air-gapped installations can use the
same update pipeline.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Protocol, Tuple, runtime_checkable

from .errors import FeedUnavailableError, ManifestError
from .models import UpdateManifest
from .util import utc_now

MAX_MANIFEST_BYTES = 16 * 1024 * 1024


@dataclass(frozen=True)
class FeedResult:
    data: bytes
    source: str
    fetched_at: str = ""


@runtime_checkable
class ManifestFeed(Protocol):
    """Protocol implemented by all release manifest sources."""

    def fetch(self) -> FeedResult: ...

    def describe(self) -> str: ...


class LocalManifestFeed:
    """Read a manifest from a filesystem path (optionally ``file://`` URL)."""

    def __init__(self, path: "str | Path") -> None:
        self.path = Path(path).expanduser()

    @classmethod
    def from_location(cls, location: "str | Path") -> "LocalManifestFeed":
        text = str(location)
        parsed = urllib.parse.urlparse(text)
        if parsed.scheme == "file":
            raw_path = urllib.request.url2pathname(parsed.path)
            if parsed.netloc and parsed.netloc not in ("", "localhost"):
                raw_path = f"//{parsed.netloc}{raw_path}"
            return cls(Path(raw_path))
        if parsed.scheme and len(parsed.scheme) > 1:
            raise FeedUnavailableError(f"not a local manifest location: {text}")
        return cls(Path(text).expanduser())

    def describe(self) -> str:
        return str(self.path)

    def fetch(self) -> FeedResult:
        source = str(self.path)
        try:
            size = self.path.stat().st_size
        except FileNotFoundError as exc:
            raise FeedUnavailableError(
                f"update manifest not found: {self.path}",
                detail="set QWAN_UPDATE_FEED or pass --manifest-url",
            ) from exc
        except OSError as exc:
            raise FeedUnavailableError(
                f"cannot access update manifest {self.path}: {exc}"
            ) from exc
        if size > MAX_MANIFEST_BYTES:
            raise ManifestError(
                f"update manifest is too large ({size} bytes)"
            )
        try:
            data = self.path.read_bytes()
        except OSError as exc:
            raise FeedUnavailableError(
                f"cannot read update manifest {self.path}: {exc}"
            ) from exc
        return FeedResult(data=data, source=source, fetched_at=utc_now())


class HttpManifestFeed:
    """Fetch a manifest over HTTP(S) using the standard library only."""

    def __init__(
        self,
        url: str,
        *,
        timeout: float = 15.0,
        headers: Optional[Mapping[str, str]] = None,
        max_bytes: int = MAX_MANIFEST_BYTES,
    ) -> None:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            raise FeedUnavailableError(f"unsupported manifest URL scheme: {url}")
        self.url = url
        self.timeout = timeout
        self.headers = {
            "User-Agent": "qwan-updater/1",
            "Accept": "application/json",
            **dict(headers or {}),
        }
        self.max_bytes = max_bytes

    def describe(self) -> str:
        return self.url

    def fetch(self) -> FeedResult:
        request = urllib.request.Request(self.url, headers=self.headers, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                status = getattr(response, "status", 200)
                if status and status >= 400:
                    raise FeedUnavailableError(
                        f"manifest feed returned HTTP {status}: {self.url}"
                    )
                length_header = response.headers.get("Content-Length")
                if length_header:
                    try:
                        if int(length_header) > self.max_bytes:
                            raise ManifestError(
                                f"update manifest is too large ({length_header} bytes)"
                            )
                    except ValueError:
                        pass
                chunks = []
                total = 0
                while True:
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > self.max_bytes:
                        raise ManifestError(
                            f"update manifest exceeds {self.max_bytes} bytes"
                        )
                    chunks.append(chunk)
                data = b"".join(chunks)
        except urllib.error.HTTPError as exc:
            raise FeedUnavailableError(
                f"manifest feed returned HTTP {exc.code}: {self.url}",
                detail=str(exc.reason),
            ) from exc
        except urllib.error.URLError as exc:
            raise FeedUnavailableError(
                f"cannot reach manifest feed {self.url}: {exc.reason}"
            ) from exc
        except TimeoutError as exc:
            raise FeedUnavailableError(
                f"manifest feed timed out after {self.timeout:g}s: {self.url}"
            ) from exc
        except ManifestError:
            raise
        except OSError as exc:
            raise FeedUnavailableError(
                f"cannot read manifest feed {self.url}: {exc}"
            ) from exc
        return FeedResult(data=data, source=self.url, fetched_at=utc_now())


class StaticManifestFeed:
    """In-memory manifest payload, e.g. for tests or embedded installation."""

    def __init__(self, data: "bytes | str | Mapping[str, Any]", source: str = "memory") -> None:
        if isinstance(data, Mapping):
            self.data = json.dumps(data).encode("utf-8")
        elif isinstance(data, str):
            self.data = data.encode("utf-8")
        else:
            self.data = bytes(data)
        self.source = source

    def describe(self) -> str:
        return self.source

    def fetch(self) -> FeedResult:
        return FeedResult(data=self.data, source=self.source, fetched_at=utc_now())


class CallableManifestFeed:
    """Adapt a zero-argument callable returning bytes/str/dict into a feed."""

    def __init__(
        self,
        callback: Callable[[], "bytes | str | Mapping[str, Any] | Tuple[bytes, str]"],
        source: str = "callable",
    ) -> None:
        self.callback = callback
        self.source = source

    def describe(self) -> str:
        return self.source

    def fetch(self) -> FeedResult:
        try:
            value = self.callback()
        except FeedUnavailableError:
            raise
        except Exception as exc:
            raise FeedUnavailableError(
                f"manifest feed {self.source} failed: {exc}"
            ) from exc
        source = self.source
        if isinstance(value, tuple) and len(value) == 2:
            value, source = value
        if isinstance(value, Mapping):
            data = json.dumps(value).encode("utf-8")
        elif isinstance(value, str):
            data = value.encode("utf-8")
        else:
            data = bytes(value)
        return FeedResult(data=data, source=str(source), fetched_at=utc_now())


def feed_from_location(location: "str | Path") -> ManifestFeed:
    """Create the right feed for a path, ``file://`` URL, or HTTP(S) URL."""

    text = str(location)
    parsed = urllib.parse.urlparse(text)
    if parsed.scheme in {"http", "https"}:
        return HttpManifestFeed(text)
    return LocalManifestFeed.from_location(text)


def parse_manifest(
    data: "bytes | str | Mapping[str, Any]",
    *,
    source: str = "",
) -> UpdateManifest:
    if isinstance(data, Mapping):
        return UpdateManifest.from_dict(data, source=source)
    if isinstance(data, (bytes, bytearray)):
        try:
            text = bytes(data).decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ManifestError(f"manifest from {source or 'feed'} is not valid UTF-8") from exc
    elif isinstance(data, str):
        text = data.lstrip("\ufeff")
    else:
        raise ManifestError("manifest payload must be bytes, str, or an object")
    try:
        parsed = json.loads(text)
    except ValueError as exc:
        raise ManifestError(
            f"invalid manifest JSON from {source or 'feed'}: {exc}"
        ) from exc
    if not isinstance(parsed, Mapping):
        raise ManifestError("manifest root must be a JSON object")
    return UpdateManifest.from_dict(parsed, source=source)


def fetch_manifest(feed: ManifestFeed) -> Tuple[UpdateManifest, FeedResult]:
    result = feed.fetch()
    manifest = parse_manifest(result.data, source=result.source)
    return manifest, result


def load_manifest(location: "str | Path") -> Tuple[UpdateManifest, FeedResult]:
    return fetch_manifest(feed_from_location(location))
