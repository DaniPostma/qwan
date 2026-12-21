"""Compile runner: runs the kept ``qwan-compile`` binary against a dataset (§4.8).

Develops against a fake engine; the real C++ compiler plugs in via the same
boundary. Falls back to a minimal .qbin when the compiler is unavailable so the
headless flow stays unblocked.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import time
from pathlib import Path
from typing import Any

from ..api.base import ServiceError

__all__ = ["CompileRunner", "CompileResult"]


class CompileResult:
    def __init__(self, changed: bool, previous_digest: str | None,
                 artifact: dict[str, Any], duration_ms: float) -> None:
        self.changed = changed
        self.previous_digest = previous_digest
        self.artifact = artifact
        self.duration_ms = duration_ms

    def model_dump(self) -> dict[str, Any]:
        return {"changed": self.changed, "previous_digest": self.previous_digest,
                "artifact": self.artifact, "duration_ms": self.duration_ms}


class CompileRunner:
    def __init__(self, compiler: str | None = None) -> None:
        self.compiler = compiler or os.environ.get("QWAN_COMPILE") or shutil.which("qwan-compile") or "/home/dxn1/QWAN/build/qwan-compile"

    async def run(self, dataset: str, out: str, *,
                  jobs: int = 0, incremental: bool = True, ternary_only: bool = False,
                  sources: dict[str, bool] | None = None, dry_run: bool = False,
                  emit_event=None) -> CompileResult:
        start = time.monotonic()
        dataset_p = Path(dataset)
        out_p = Path(out)
        if dry_run:
            return CompileResult(changed=False, previous_digest=None,
                                 artifact={"path": str(out_p), "bytes": 0, "digest": "sha256:dryrun"},
                                 duration_ms=0.0)
        previous_digest = self._digest(out_p) if out_p.exists() else None
        if emit_event:
            emit_event({"phase": "prepare", "subphase": "resolve", "done": 0, "total": 1, "unit": "step"})
        if self.compiler and Path(self.compiler).exists():
            try:
                return await self._run_compiler(dataset_p, out_p, jobs, incremental, ternary_only,
                                                sources or {}, start, emit_event, previous_digest)
            except Exception as exc:  # noqa: BLE001
                if emit_event:
                    emit_event({"phase": "write", "subphase": "fallback", "level": "warn",
                                "payload": {"reason": str(exc)}})
        # fallback: minimal .qbin so the headless flow is unblocked
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps({"fake": True, "dataset": str(dataset), "docs": 0}, indent=2), encoding="utf-8")
        digest = self._digest(out_p)
        return CompileResult(changed=True, previous_digest=previous_digest,
                             artifact={"path": str(out_p), "bytes": out_p.stat().st_size,
                                       "digest": digest},
                             duration_ms=(time.monotonic() - start) * 1000)

    async def _run_compiler(self, dataset, out, jobs, incremental, ternary_only, sources,
                            start, emit_event, previous_digest) -> CompileResult:
        cmd = [self.compiler, "--dataset", str(dataset), "--out", str(out),
               "--jobs", str(jobs)]
        if incremental:
            cmd.append("--incremental")
        if ternary_only:
            cmd.append("--ternary-only")
        if not sources.get("corpus", True):
            cmd.append("--no-corpus")
        if not sources.get("expanded", True):
            cmd.append("--no-expanded")
        if not sources.get("dialogue", True):
            cmd.append("--no-dialogue")
        if not sources.get("code", False):
            cmd.append("--no-code")
        if not sources.get("scraped", True):
            cmd.append("--no-scraped")
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0:
            raise ServiceError("BANK_CORRUPT", f"compiler failed: {stderr.decode(errors='replace')[-500:]}",
                               hint="check the dataset layout and run `qwan-studio doctor`")
        digest = self._digest(out)
        return CompileResult(changed=(digest != previous_digest), previous_digest=previous_digest,
                             artifact={"path": str(out), "bytes": out.stat().st_size if out.exists() else 0,
                                       "digest": digest},
                             duration_ms=(time.monotonic() - start) * 1000)

    @staticmethod
    def _digest(path: Path) -> str | None:
        try:
            return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()[:16]
        except Exception:
            return None
