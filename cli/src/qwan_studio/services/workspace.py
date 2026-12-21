"""Workspace service (§4.8 workspace)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel

from ..api.base import ServiceError
from ..store.database import Store

__all__ = ["WorkspaceRequest", "WorkspaceService"]


class WorkspaceRequest(BaseModel):
    dir: str | None = None
    name: str | None = None
    bank: str | None = None
    dataset: str | None = None
    sample: bool = False
    no_bank: bool = False


class WorkspaceService:
    def __init__(self, store: Store | None = None) -> None:
        self.store = store

    def init(self, req: WorkspaceRequest) -> dict[str, Any]:
        import shutil
        from ..store.repositories import Repository
        target = Path(req.dir or ".").resolve()
        qwan_dir = target / ".qwan"
        if (qwan_dir / "config.toml").exists():
            raise ServiceError("WORKSPACE_EXISTS", f"workspace already exists at {target}",
                               hint=f"cd {target} or choose another directory")
        for sub in ("", "replays", "runs", "trash", "logs"):
            (qwan_dir / sub).mkdir(parents=True, exist_ok=True)

        dataset_dir = Path(req.dataset).resolve() if req.dataset else target / "dataset"
        dataset_dir.mkdir(parents=True, exist_ok=True)
        copied = 0
        if req.sample and not any(p.is_file() for p in dataset_dir.rglob("*")):
            sample_roots = [
                Path(__file__).resolve().parent.parent / "data" / "sample-corpus",
                Path(__file__).resolve().parent.parent.parent.parent / "data" / "sample-corpus",
            ]
            for src in sample_roots:
                if src.is_dir():
                    dest = dataset_dir / "corpus"
                    dest.mkdir(parents=True, exist_ok=True)
                    for f in sorted(src.iterdir()):
                        if f.is_file():
                            shutil.copy2(f, dest / f.name)
                            copied += 1
                    break

        documents = sum(1 for p in dataset_dir.rglob("*") if p.is_file())
        bank_rel = req.bank or "compiled/qwan.qbin"
        bank_path = Path(bank_rel)
        if not bank_path.is_absolute():
            bank_path = (target / bank_path).resolve()
        bank_info = None
        needs_compile = False
        next_cmds: list[str] = []
        if not req.no_bank:
            if bank_path.exists():
                bank_info = {"path": str(bank_path), "bytes": bank_path.stat().st_size}
                next_cmds.append('qwan-studio ask "What is this bank about?"')
            elif documents:
                needs_compile = True
                next_cmds.append(f"qwan-studio compile {dataset_dir} --out {bank_path}")
        if not next_cmds:
            next_cmds.append("qwan-studio dataset add <file>")

        config_text = (
            "[workspace]\n"
            f"name = {req.name or target.name!r}\n"
            f"bank = {str(bank_path)!r}\n"
            f"dataset = {str(dataset_dir)!r}\n"
        )
        (qwan_dir / "config.toml").write_text(config_text, encoding="utf-8")
        result: dict[str, Any] = {
            "created": True, "workspace": str(target),
            "config": str(qwan_dir / "config.toml"),
            "dataset": {"path": str(dataset_dir), "documents": documents,
                        "sample_copied": copied},
            "bank": bank_info,
            "needs_compile": needs_compile,
            "next": next_cmds,
        }
        if self.store is not None:
            repo = Repository(self.store)
            ws_id = "ws_" + __import__("hashlib").sha256(str(target).encode()).hexdigest()[:10]
            repo.upsert_workspace(ws_id, str(target), name=req.name or target.name,
                                  bank_path=str(bank_path) if bank_info else req.bank,
                                  dataset_path=str(dataset_dir))
        return result

    def status(self, workspace: str) -> dict[str, Any]:
        target = Path(workspace).resolve()
        qwan_dir = target / ".qwan"
        bank = target / "compiled" / "qwan.qbin"
        return {
            "workspace": str(target),
            "has_config": (qwan_dir / "config.toml").exists(),
            "has_bank": bank.exists(),
            "bank_path": str(bank),
            "bank_exists": bank.exists(),
        }
