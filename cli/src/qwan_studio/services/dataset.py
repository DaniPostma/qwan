"""Dataset service: local ingest, teach, dedup, validate, review, note (§4.8).

Works directly on the on-disk dataset layout understood by the kept C++
compiler: documents live under ``<workspace>/dataset/scraped/docs/<id>.json``
and are indexed by ``scraped/manifest.jsonl``. No network access is performed.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from ..api.base import ServiceError

__all__ = ["DatasetRequest", "DatasetService"]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class DatasetRequest(BaseModel):
    items: list[str] = Field(default_factory=list)
    subject: str | None = None
    dry_run: bool = False
    no_compile: bool = False
    tags: list[str] = Field(default_factory=list)


class DatasetService:
    def __init__(self, workspace: str | Path = ".", store=None) -> None:
        self.workspace = Path(workspace).resolve()
        self.store = store

    # -- paths ---------------------------------------------------------
    @property
    def dataset_dir(self) -> Path:
        return self.workspace / "dataset"

    @property
    def docs_dir(self) -> Path:
        return self.dataset_dir / "scraped" / "docs"

    @property
    def manifest_path(self) -> Path:
        return self.dataset_dir / "scraped" / "manifest.jsonl"

    @property
    def seen_path(self) -> Path:
        return self.dataset_dir / "scraped" / "seen.json"

    # -- manifest helpers ---------------------------------------------
    def _read_manifest(self, dataset: Path | None = None) -> list[dict[str, Any]]:
        root = dataset or self.dataset_dir
        path = root / "scraped" / "manifest.jsonl"
        if not path.exists():
            return []
        out: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict):
                out.append(row)
        return out

    def _write_manifest(self, rows: list[dict[str, Any]], root: Path | None = None) -> None:
        base = root or self.dataset_dir
        path = base / "scraped" / "manifest.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".jsonl.tmp")
        tmp.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
        tmp.replace(path)

    def _update_seen(self, doc_id: str, sha: str) -> None:
        data: dict[str, Any] = {}
        if self.seen_path.exists():
            try:
                data = json.loads(self.seen_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                data = {}
        data[sha] = {"id": doc_id, "seen_at": _now()}
        self.seen_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.seen_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(self.seen_path)

    def _upsert_record(self, record: dict[str, Any]) -> bool:
        """Insert or replace a manifest row by id/sha. Returns True if replaced."""
        rows = self._read_manifest()
        replaced = False
        for i, row in enumerate(rows):
            if row.get("id") == record["id"] or row.get("sha256") == record["sha256"]:
                record.setdefault("added_at", row.get("added_at") or _now())
                rows[i] = record
                replaced = True
                break
        if not replaced:
            rows.append(record)
        self._write_manifest(rows)
        return replaced

    def _write_doc(self, payload: dict[str, Any], doc_id: str, sha: str, *,
                   kind: str, subject: str | None, source: str | None,
                   tags: list[str] | None = None, dry_run: bool = False) -> dict[str, Any]:
        rel = f"scraped/docs/{doc_id}.json"
        target = self.dataset_dir / rel
        blob = json.dumps(payload, indent=2, sort_keys=True) + "\n"
        result = {
            "id": doc_id, "path": str(target), "relative_path": rel,
            "sha256": sha, "bytes": len(blob.encode("utf-8")), "kind": kind,
            "dry_run": dry_run, "replaced": False,
        }
        if dry_run:
            return result
        self.docs_dir.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(blob, encoding="utf-8")
        tmp.replace(target)
        record = {
            "id": doc_id, "path": rel, "sha256": sha, "bytes": result["bytes"],
            "kind": kind, "status": "inbox", "subject": subject, "source": source,
            "license": None, "tags": list(tags or []), "added_at": _now(),
        }
        result["replaced"] = self._upsert_record(record)
        self._update_seen(doc_id, sha)
        return result

    # -- add -----------------------------------------------------------
    def add(self, req: DatasetRequest) -> dict[str, Any]:
        added: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        planned: list[dict[str, Any]] = []
        for item in req.items:
            if item.startswith(("http://", "https://")):
                if req.dry_run:
                    planned.append({"item": item, "kind": "url", "subject": req.subject})
                    continue
                raise ServiceError(
                    "CAPABILITY_GAP",
                    "URL scraping is not available in this build",
                    hint="download the page locally and run `qwan-studio dataset add <file>`",
                )
            path = Path(item)
            if not path.exists():
                raise ServiceError("INVALID_PARAMS", f"no such file or directory: {item}",
                                   hint="check the path or pass `-` for stdin")
            files = [path] if path.is_file() else sorted(
                p for p in path.rglob("*") if p.is_file() and p.suffix.lower() in
                (".md", ".txt", ".rst", ".json", ".py", ".c", ".cpp", ".h", ".hpp", ".js", ".ts", ".java"))
            for f in files:
                try:
                    text = f.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError) as exc:
                    skipped.append({"item": str(f), "reason": str(exc)})
                    continue
                if not text.strip():
                    skipped.append({"item": str(f), "reason": "empty file"})
                    continue
                added.append(self._ingest_text(text, title=f.stem, source=str(f),
                                               subject=req.subject, kind="document",
                                               tags=req.tags, dry_run=req.dry_run))
        count = len(added) + len(planned)
        return {"schema_version": 1, "kind": "dataset.add.result", "status": "ok",
                "dry_run": req.dry_run, "added": added + planned, "planned": planned,
                "skipped": skipped, "count": count, "would_add": count if req.dry_run else None}

    def add_text(self, text: str, *, title: str = "stdin", subject: str | None = None,
                 tags: list[str] | None = None, dry_run: bool = False,
                 source: str | None = None) -> dict[str, Any]:
        """Ingest a document supplied on stdin (``dataset add -``)."""
        if not text.strip():
            raise ServiceError("INVALID_PARAMS", "stdin is empty",
                               hint="pipe a document into `qwan-studio dataset add -`")
        return self._ingest_text(text, title=title, source=source or "stdin",
                                 subject=subject, kind="document", tags=tags,
                                 dry_run=dry_run)

    # -- teach ---------------------------------------------------------
    def teach(self, *, question: str | None = None, answer: str | None = None,
              title: str | None = None, text: str | None = None,
              source_url: str | None = None, subject: str | None = None,
              tags: list[str] | None = None, dry_run: bool = False) -> dict[str, Any]:
        if question or answer:
            if not (question and answer):
                raise ServiceError("INVALID_PARAMS", "teach requires both --question and --answer",
                                   hint="provide both, or use --title/--text for a document")
            body = f"question: {question}\nanswer: {answer}\n"
            payload = {
                "id": "", "kind": "qa", "title": title or question,
                "question": question, "answer": answer,
                "messages": [
                    {"role": "user", "content": question},
                    {"role": "assistant", "content": answer},
                ],
                "source": source_url or "taught", "subject": subject,
            }
            result = self._ingest_payload(payload, body, source=source_url or "taught",
                                          subject=subject, kind="qa", dry_run=dry_run,
                                          prefix="qa", tags=tags)
        elif title or text:
            if not (title and text):
                raise ServiceError("INVALID_PARAMS", "teach document requires both --title and --text",
                                   hint="provide both, or use --file")
            payload = {
                "id": "", "kind": "document", "title": title,
                "question": title, "answer": text,
                "messages": [
                    {"role": "user", "content": title},
                    {"role": "assistant", "content": text},
                ],
                "source": source_url or "taught", "subject": subject,
            }
            result = self._ingest_payload(payload, title + "\n" + text,
                                          source=source_url or "taught", subject=subject,
                                          kind="document", dry_run=dry_run, prefix="doc", tags=tags)
        else:
            raise ServiceError("INVALID_PARAMS", "nothing to teach",
                               hint="pass --question/--answer or --title/--text")
        result["schema_version"] = 1
        result["kind"] = "dataset.teach.result"
        result["status"] = "ok"
        return result

    def _ingest_text(self, text: str, *, title: str, source: str | None,
                     subject: str | None, kind: str, tags: list[str] | None,
                     dry_run: bool) -> dict[str, Any]:
        payload = {
            "id": "", "kind": kind, "title": title, "question": title, "answer": text,
            "messages": [{"role": "user", "content": title},
                         {"role": "assistant", "content": text}],
            "source": source, "subject": subject,
        }
        return self._ingest_payload(payload, text, source=source, subject=subject,
                                    kind=kind, dry_run=dry_run, prefix="doc", tags=tags)

    def _ingest_payload(self, payload: dict[str, Any], body_for_hash: str, *,
                        source: str | None, subject: str | None, kind: str,
                        dry_run: bool, prefix: str,
                        tags: list[str] | None) -> dict[str, Any]:
        sha = hashlib.sha256(body_for_hash.encode("utf-8")).hexdigest()
        doc_id = f"{prefix}_{sha[:12]}"
        payload["id"] = doc_id
        if subject:
            payload["subject"] = subject
        return self._write_doc(payload, doc_id, sha, kind=kind, subject=subject,
                               source=source, tags=tags, dry_run=dry_run)

    # -- dedup ---------------------------------------------------------
    def dedup(self, *, dry_run: bool = False, dataset: str | None = None) -> dict[str, Any]:
        root = Path(dataset).resolve() if dataset else self.dataset_dir
        rows = self._read_manifest(root)
        seen_sha: dict[str, dict[str, Any]] = {}
        kept: list[dict[str, Any]] = []
        duplicates: list[dict[str, Any]] = []
        for row in rows:
            sha = row.get("sha256")
            if sha and sha in seen_sha:
                duplicates.append(row)
            else:
                if sha:
                    seen_sha[sha] = row
                kept.append(row)
        reclaimed = 0
        removed_paths: list[str] = []
        trash = self.workspace / ".qwan" / "trash"
        for row in duplicates:
            rel = row.get("path") or ""
            p = root / rel
            if p.exists():
                reclaimed += p.stat().st_size
                removed_paths.append(str(p))
                if not dry_run:
                    trash.mkdir(parents=True, exist_ok=True)
                    dest = trash / f"{int(time.time())}_{p.name}"
                    try:
                        shutil.move(str(p), str(dest))
                    except OSError:
                        p.unlink(missing_ok=True)
        if not dry_run and duplicates:
            self._write_manifest(kept, root)
        return {"schema_version": 1, "kind": "dataset.dedup.result", "status": "ok",
                "dry_run": dry_run, "removed": len(duplicates),
                "reclaimed_bytes": reclaimed, "removed_paths": removed_paths,
                "tombstones": str(trash) if duplicates else None}

    # -- validate ------------------------------------------------------
    def validate(self, *, dataset: str | None = None, strict: bool = False) -> dict[str, Any]:
        root = Path(dataset).resolve() if dataset else self.dataset_dir
        errors: list[str] = []
        warnings: list[str] = []
        docs_dir = root / "scraped" / "docs"
        if not root.exists():
            errors.append(f"dataset directory does not exist: {root}")
        rows = self._read_manifest(root)
        ids: set[str] = set()
        shas: set[str] = set()
        for row in rows:
            rid = row.get("id")
            if not rid:
                errors.append("manifest record without id")
                continue
            if rid in ids:
                errors.append(f"duplicate id in manifest: {rid}")
            ids.add(rid)
            sha = row.get("sha256")
            if sha:
                if sha in shas:
                    warnings.append(f"duplicate sha256 in manifest: {sha}")
                shas.add(sha)
            rel = row.get("path")
            if rel and not (root / rel).exists():
                errors.append(f"missing file for record {rid}: {rel}")
            if row.get("kind") == "qa" and not (row.get("status") in ("inbox", "accepted", "rejected")):
                warnings.append(f"record {rid} has unknown status {row.get('status')!r}")
        doc_count = 0
        if docs_dir.exists():
            for p in sorted(docs_dir.glob("*.json")):
                doc_count += 1
                try:
                    obj = json.loads(p.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError) as exc:
                    errors.append(f"invalid JSON in {p.name}: {exc}")
                    continue
                if not isinstance(obj, dict):
                    errors.append(f"{p.name}: expected a JSON object")
                    continue
                if obj.get("kind") in ("qa", "question") and not obj.get("answer"):
                    errors.append(f"{p.name}: QA record missing answer")
                if not obj.get("kind"):
                    warnings.append(f"{p.name}: missing kind")
        ok = not errors and not (strict and warnings)
        return {"schema_version": 1, "kind": "dataset.validate.result", "status": "ok",
                "ok": ok, "strict": strict, "records": len(rows), "documents": doc_count,
                "errors": errors, "warnings": warnings, "dataset": str(root)}

    # -- review --------------------------------------------------------
    def review(self, *, list_inbox: bool = False, accept: str | None = None,
               reject: str | None = None, reason: str | None = None) -> dict[str, Any]:
        rows = self._read_manifest()
        if accept and reject:
            raise ServiceError("INVALID_PARAMS", "pass only one of --accept or --reject",
                               hint="choose one record action")
        target_id = accept or reject
        if target_id:
            if reject and not reason:
                raise ServiceError("INVALID_PARAMS", "rejecting a record requires --reason",
                                   hint="pass --reason TEXT")
            for row in rows:
                if row.get("id") == target_id:
                    row["status"] = "accepted" if accept else "rejected"
                    row["reason"] = reason if reject else None
                    row["reviewed_at"] = _now()
                    self._write_manifest(rows)
                    return {"schema_version": 1, "kind": "dataset.review.result",
                            "status": "ok", "updated": row}
            raise ServiceError("PROOF_NOT_FOUND", f"no dataset record {target_id}",
                               hint="run `qwan-studio dataset review --list`")
        if list_inbox:
            inbox = [r for r in rows if r.get("status") == "inbox"]
        else:
            inbox = rows
        return {"schema_version": 1, "kind": "dataset.review.result", "status": "ok",
                "records": inbox, "count": len(inbox)}

    # -- note ----------------------------------------------------------
    def note(self, text: str, *, tags: list[str] | None = None,
             read_only: bool = False) -> dict[str, Any]:
        if read_only:
            raise ServiceError("READ_ONLY_BLOCKED", "cannot write a note in read-only mode",
                               hint="re-run without --read-only")
        if not text.strip():
            raise ServiceError("INVALID_PARAMS", "note text is empty", hint="pass some text")
        scratch = self.workspace / ".qwan" / "scratch.md"
        scratch.parent.mkdir(parents=True, exist_ok=True)
        ts = _now()
        tag_str = (" [" + ", ".join(tags) + "]") if tags else ""
        note_id = "note_" + hashlib.sha256((ts + text).encode()).hexdigest()[:10]
        prefix = ""
        if not scratch.exists():
            prefix = "# Workspace notes\n\n"
        with scratch.open("a", encoding="utf-8") as f:
            f.write(f"{prefix}- {ts}{tag_str} ({note_id}) {text.strip()}\n")
        return {"schema_version": 1, "kind": "dataset.note.result", "status": "ok",
                "id": note_id, "path": str(scratch)}
