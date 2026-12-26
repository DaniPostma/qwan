"""Integrity verification for QWPACK bundles and detached signatures."""

from __future__ import annotations

import os
from pathlib import Path

from .errors import (
    BundleFormatError,
    IntegrityError,
    PackError,
    SignatureError,
)
from .format import iter_entry_data, read_bundle_info
from .models import BundleInfo, VerifyIssue, VerifyReport
from .signing import SignatureProvider, verify_bundle_file


def verify_bundle(
    bundle_path: str | os.PathLike[str],
    *,
    signature_path: str | os.PathLike[str] | None = None,
    provider: SignatureProvider | None = None,
    verify_payload: bool = True,
    progress: object | None = None,
) -> VerifyReport:
    """Verify container framing, manifest, payload checksums, and signature.

    Structural container errors become error issues rather than exceptions so
    ``qwan pack verify --json`` always returns a structured report. Signature
    failures are also reported as issues.
    """
    bundle_str = str(bundle_path)
    issues: list[VerifyIssue] = []
    try:
        info: BundleInfo = read_bundle_info(bundle_path)
    except PackError as exc:
        issues.append(VerifyIssue(severity="error", code=exc.code, message=exc.message))
        return VerifyReport(
            bundle_path=bundle_str,
            ok=False,
            issues=issues,
        )

    header_dict = info.header.to_dict()
    manifest = info.manifest
    task_id = None
    if progress is not None:
        task_id = progress.add_task(
            "Verifying payload", total=max(1, info.header.payload_size)
        )

    entries_checked = 0
    bytes_checked = 0
    if verify_payload:
        try:
            with Path(info.path).open("rb") as handle:
                for entry in info.entries:
                    try:
                        for _chunk in iter_entry_data(handle, info.header, entry, verify=True):
                            pass
                        entries_checked += 1
                        bytes_checked += entry.size
                    except (IntegrityError, BundleFormatError) as exc:
                        issues.append(
                            VerifyIssue(
                                severity="error",
                                code=exc.code,
                                message=exc.message,
                                entry=entry.path,
                            )
                        )
                    if progress is not None and task_id is not None:
                        progress.update(
                            task_id,
                            advance=entry.compressed_size,
                            description=f"Verifying {entry.path}",
                        )
        except OSError as exc:
            issues.append(
                VerifyIssue(
                    severity="error",
                    code="QWAN_PACK_IO",
                    message=f"Cannot read bundle payload: {exc}",
                )
            )
        if progress is not None and task_id is not None:
            progress.finish_task(task_id)

    signature_report = None
    if signature_path is not None or provider is not None:
        if provider is None:
            issues.append(
                VerifyIssue(
                    severity="error",
                    code="QWAN_PACK_SIGNATURE",
                    message=(
                        "A signature file was supplied but no signature provider/key "
                        "was configured"
                    ),
                )
            )
        else:
            try:
                signature_report = verify_bundle_file(
                    bundle_path, signature_path, provider
                ).to_dict()
            except SignatureError as exc:
                issues.append(
                    VerifyIssue(
                        severity="error",
                        code=exc.code,
                        message=exc.message,
                    )
                )

    return VerifyReport(
        bundle_path=bundle_str,
        ok=not issues,
        header=header_dict,
        manifest=manifest,
        entries_checked=entries_checked,
        bytes_checked=bytes_checked,
        signature=signature_report,
        issues=issues,
        entries=info.entries,
    )


def verify_bundle_or_raise(
    bundle_path: str | os.PathLike[str],
    *,
    signature_path: str | os.PathLike[str] | None = None,
    provider: SignatureProvider | None = None,
    progress: object | None = None,
) -> VerifyReport:
    report = verify_bundle(
        bundle_path,
        signature_path=signature_path,
        provider=provider,
        progress=progress,
    )
    if not report.ok:
        first = report.issues[0] if report.issues else None
        if first is not None and first.code == IntegrityError.code:
            raise IntegrityError(
                first.message,
                details={
                    "entry": first.entry,
                    "issues": [issue.to_dict() for issue in report.issues],
                },
            )
        if first is not None and first.code == SignatureError.code:
            raise SignatureError(
                first.message,
                details={"issues": [issue.to_dict() for issue in report.issues]},
            )
        message = first.message if first else "Bundle verification failed"
        code = first.code if first else IntegrityError.code
        raise BundleFormatError(
            message,
            details={
                "code": code,
                "issues": [issue.to_dict() for issue in report.issues],
            },
        )
    return report
