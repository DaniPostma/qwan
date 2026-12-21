"""Standalone ``qwan-verify`` CLI (engine-free).

Usage::

    qwan-verify <CERT> [--bank BANK] [--independent] [--check-signature] \
        [--format human|json|junit|sarif]

Depends on the standard library and Pydantic only; imports nothing from the
QWAN engine, daemon, or services.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pydantic import TypeAdapter

from .verifier import (
    CHECK_IDS,
    VerifyCertificate,
    VerifyResult,
    load_certificate,
)

__all__ = ["main", "build_parser", "render_human", "render_json", "render_junit", "render_sarif"]

EXIT_OK = 0
EXIT_INVALID = 4
EXIT_MISSING = 6
EXIT_USAGE = 2

FORMATS = ("human", "json", "junit", "sarif")

_CHECK_GLYPH = {
    ("pass", True): "✓",
    ("fail", False): "✕",
    ("not_present", True): "○",
    ("not_applicable", True): "—",
}


def _check_status(check) -> str:
    detail = check.detail or ""
    if detail == "not present":
        return "not_present"
    if detail == "not applicable (abstained certificate)":
        return "not_applicable"
    return "pass" if check.ok else "fail"


def _glyph(check) -> str:
    return _CHECK_GLYPH[(_check_status(check), check.ok)]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="qwan-verify",
        description="Independently verify a QWAN .qcert.json v2 certificate.",
    )
    p.add_argument("cert", help="Path to the .qcert.json certificate to verify.")
    p.add_argument("--bank", default=None, help="Path to the .qbin bank (bank_digest check).")
    p.add_argument(
        "--independent",
        action="store_true",
        default=True,
        help="Run the engine-free independent verifier (default).",
    )
    p.add_argument(
        "--no-independent",
        action="store_false",
        dest="independent",
        help=argparse.SUPPRESS,
    )
    p.add_argument(
        "--check-signature",
        action="store_true",
        default=False,
        help="Require/verify an Ed25519 signature (verified whenever one is present).",
    )
    p.add_argument(
        "--format",
        choices=FORMATS,
        default="human",
        help="Output format (default: human).",
    )
    p.add_argument(
        "--checks",
        default=None,
        help="Comma-separated subset of check ids to run (%s)." % ", ".join(CHECK_IDS),
    )
    return p


def render_human(result: VerifyResult) -> str:
    lines = []
    lines.append(f"qwan-verify · mode={result.mode} · proof_id={result.proof_id}")
    lines.append("")
    lines.append(f"{'Check':<14} {'Result':<8} {'Value':<20} {'Op Threshold'}  Detail")
    lines.append("-" * 78)
    for check in result.checks:
        status = _check_status(check)
        glyph = _glyph(check)
        if check.ok:
            value = check.value if check.value not in (None, "—") else "—"
            threshold = check.threshold if check.threshold not in (None, "—") else "—"
        else:
            value = check.value if check.value is not None else "—"
            threshold = check.threshold if check.threshold is not None else "—"
        op = check.op or ""
        lines.append(
            f"{check.id:<14} {glyph:<8} {str(value):<20} {op} {threshold}  {check.detail or ''}"
        )
    lines.append("")
    verdict = "VERIFIED" if result.ok else "INVALID"
    if result.reason_code:
        verdict += f" ({result.reason_code})"
    lines.append(f"Verdict: {verdict}")
    lines.append(f"Checks: {sum(1 for c in result.checks if c.ok)}/{len(result.checks)} passed  "
                 f"elapsed: {result.elapsed_ms:.1f} ms")
    return "\n".join(lines) + "\n"


def render_json(result: VerifyResult) -> str:
    envelope = {
        "schema_version": 1,
        "kind": "proof.verify.result",
        "ok": result.ok,
        "reason_code": result.reason_code,
        "mode": result.mode,
        "checks": [
            {
                "id": c.id,
                "ok": c.ok,
                "value": c.value,
                "threshold": c.threshold,
                "op": c.op,
                "detail": c.detail,
            }
            for c in result.checks
        ],
        "verified_at": result.verified_at,
        "elapsed_ms": result.elapsed_ms,
        "proof_id": result.proof_id,
    }
    return json.dumps(envelope, indent=2) + "\n"


def _junit_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def render_junit(result: VerifyResult) -> str:
    failures = [c for c in result.checks if not c.ok]
    tests = len(result.checks)
    errors = 0
    elapsed_s = result.elapsed_ms / 1000.0
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<testsuite name="qwan_verify" tests="{tests}" failures="{len(failures)}" '
        f"errors=\"{errors}\" time=\"{elapsed_s:.6f}\" "
        f'timestamp="{_junit_escape(result.verified_at)}" mode="{_junit_escape(result.mode)}" '
        f'proof_id="{_junit_escape(str(result.proof_id))}" reason_code="{_junit_escape(str(result.reason_code))}">',
        f'  <properties><property name="ok" value="{result.ok}"/></properties>',
    ]
    for c in result.checks:
        status = _check_status(c)
        if status == "not_applicable":
            # Not applicable checks are skipped, not failures.
            parts.append(
                f'  <testcase name="{_junit_escape(c.id)}" classname="qwan_verify" '
                f'time="0.0" skipped="true">{_junit_escape(str(c.detail) or "")}</testcase>'
            )
            continue
        failure = ""
        if not c.ok:
            failure = (
                f'<failure message="{_junit_escape(c.detail or c.id)}" '
                f'type="{_junit_escape(_reason_code(c.id))}">'
                f"{_junit_escape(str(c.detail) or '')}</failure>"
            )
        parts.append(
            f'  <testcase name="{_junit_escape(c.id)}" classname="qwan_verify" time="0.0">{failure}</testcase>'
        )
    parts.append("</testsuite>")
    return "\n".join(parts) + "\n"


def _reason_code(check_id: str) -> str:
    mapping = {
        "schema": "CERT_SCHEMA_UNSUPPORTED",
        "digest": "DIGEST_MISMATCH",
        "references": "REFERENCE_UNRESOLVED",
        "acyclic": "CYCLE_DETECTED",
        "rules": "RULE_NOT_FOUND",
        "provenance": "PROVENANCE_MISMATCH",
        "energy": "ENERGY_GATE_VIOLATED",
        "spectral_gap": "SPECTRAL_GAP_VIOLATED",
        "bank_digest": "BANK_DIGEST_MISMATCH",
        "signature": "SIGNATURE_INVALID",
    }
    return mapping.get(check_id, "CHECK_FAILED")


def render_sarif(result: VerifyResult) -> str:
    results = []
    for c in result.checks:
        if c.ok:
            continue
        results.append(
            {
                "ruleId": _reason_code(c.id),
                "level": "error",
                "message": {"text": c.detail or c.id},
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": {"uri": str(result.proof_id or "certificate")},
                            "region": {"startLine": 1, "snippet": {"text": c.id}},
                        }
                    }
                ],
            }
        )
    report = {
        "$schema": "https://docs.oasis-open.org/sarif/sarif-2.1.0/csd-02/schema-schema.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {"driver": {"name": "qwan-verify", "version": "1.0.0"}},
                "invocations": [
                    {
                        "executionSuccessful": result.ok,
                        "exitCode": EXIT_OK if result.ok else EXIT_INVALID,
                    }
                ],
                "results": results,
            }
        ],
    }
    return json.dumps(report, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.format not in FORMATS:
        parser.error(f"unknown format: {args.format}")

    cert_path = Path(args.cert)
    if not cert_path.is_file():
        # Missing certificate file -> exit 6.
        msg = f"qwan-verify: certificate not found: {cert_path}\n"
        sys.stderr.write(msg)
        return EXIT_MISSING

    bank_path = Path(args.bank) if args.bank else None
    if bank_path is not None and not bank_path.is_file():
        sys.stderr.write(f"qwan-verify: bank not found: {bank_path}\n")
        return EXIT_MISSING

    check_subset = None
    if args.checks:
        check_subset = [c.strip() for c in args.checks.split(",") if c.strip()]
        unknown = [c for c in check_subset if c not in CHECK_IDS]
        if unknown:
            sys.stderr.write(f"qwan-verify: unknown check id(s): {', '.join(unknown)}\n")
            return EXIT_USAGE

    try:
        result = VerifyCertificate(
            cert=cert_path,
            bank_path=bank_path,
            mode="independent" if args.independent else "engine",
            checks=check_subset,
        )
    except FileNotFoundError as exc:
        sys.stderr.write(f"qwan-verify: {exc}\n")
        return EXIT_MISSING
    except Exception as exc:  # malformed certificate -> exit 4
        sys.stderr.write(f"qwan-verify: malformed certificate: {exc}\n")
        return EXIT_INVALID

    if args.format == "human":
        sys.stdout.write(render_human(result))
    elif args.format == "json":
        sys.stdout.write(render_json(result))
    elif args.format == "junit":
        sys.stdout.write(render_junit(result))
    elif args.format == "sarif":
        sys.stdout.write(render_sarif(result))

    return EXIT_OK if result.ok else EXIT_INVALID


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
