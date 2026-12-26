"""Self-checks for the doctor framework itself."""

from __future__ import annotations

from ..crc import crc32c, self_test
from ..models import CheckContext, CheckResult, FixSuggestion, Severity
from ..registry import get_registry
from .common import make_result


def check_framework(ctx: CheckContext) -> CheckResult:
    registry = get_registry()
    specs = registry.specs()
    ids = [spec.id for spec in specs]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    details = [
        f"registry: {registry.name} ({len(specs)} checks in {len(registry.categories())} categories)",
        f"categories: {', '.join(registry.categories())}",
        f"ordering: sorted by (order, id); first={specs[0].id if specs else 'n/a'} "
        f"last={specs[-1].id if specs else 'n/a'}",
    ]
    problems: list[str] = []
    if not specs:
        problems.append("registry contains no checks")
    if duplicates:
        problems.append(f"duplicate check ids: {', '.join(duplicates)}")
    if not self_test():
        problems.append(f"CRC32C self-test failed (got 0x{crc32c(b'123456789'):08x}, expected 0xe3069283)")
    else:
        details.append("CRC32C vector ok (CRC32C('123456789') == 0xE3069283)")
    precedence_ok = (
        Severity.most_severe([Severity.PASS, Severity.WARN]) is Severity.WARN
        and Severity.most_severe([Severity.WARN, Severity.FAIL]) is Severity.FAIL
        and Severity.most_severe([Severity.SKIP, Severity.PASS]) is Severity.PASS
    )
    details.append(f"severity precedence fail>warn>pass>skip: {'ok' if precedence_ok else 'BROKEN'}")
    if not precedence_ok:
        problems.append("severity precedence resolution is broken")
    # Verify JSON export contract round-trips structurally.
    try:
        from ..models import DoctorReport

        sample = DoctorReport(results=[])
        data = sample.to_dict()
        if data.get("schema") != "qwan.doctor.report.v1" or "exit_code" not in data:
            problems.append("report schema serialization mismatch")
        details.append("report serialization schema ok (qwan.doctor.report.v1)")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"report serialization failed: {exc}")

    data = {
        "check_count": len(specs),
        "categories": registry.categories(),
        "crc_self_test": self_test(),
        "precedence_ok": precedence_ok,
        "fix_suggestion_shape": FixSuggestion(
            id="self-check", title="t", description="d"
        ).to_dict()["safety"],
    }
    if problems:
        return make_result(
            Severity.FAIL,
            problems[0],
            details=details + problems,
            data=data,
        )
    return make_result(
        Severity.PASS,
        f"Doctor framework healthy ({len(specs)} checks registered)",
        details=details,
        data=data,
    )
