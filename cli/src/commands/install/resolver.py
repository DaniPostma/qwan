"""Dependency resolution for QWAN installer components.

The resolver implements a small, predictable SemVer subset (numeric releases
plus optional pre-release suffixes) and constraints (``>=``, ``>``, ``<=``,
``<``, ``==``, ``!=``, ``~=``, ``^``, wildcards and ``*``).  Resolution is
deterministic and produces a dependency-first topological order.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import total_ordering
import re
from typing import Iterable, List, Optional, Sequence, Set, Tuple

from .models import PlanIssue, Resolution
from .paths import PlatformInfo, detect_platform
from .registry import ComponentRegistry

_VERSION_RE = re.compile(
    r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:[-+]([0-9A-Za-z.-]+))?$"
)
_CLAUSE_RE = re.compile(r"^(==|>=|<=|!=|~=|\^|>|<|=)?\s*v?([0-9A-Za-z.*+_-]+)$")


@total_ordering
@dataclass(frozen=True)
class Version:
    raw: str
    major: int
    minor: int
    patch: int
    prerelease: Tuple[Tuple[int, object], ...] = ()
    has_prerelease: bool = False

    @classmethod
    def parse(cls, value: str) -> "Version":
        text = str(value).strip()
        match = _VERSION_RE.match(text)
        if not match:
            raise ValueError(f"invalid version: {value!r}")
        major = int(match.group(1))
        minor = int(match.group(2) or 0)
        patch = int(match.group(3) or 0)
        suffix = match.group(4) or ""
        # Build metadata is ignored for ordering.
        core_suffix = suffix.split("+", 1)[0]
        tokens: List[Tuple[int, object]] = []
        has_pre = bool(core_suffix)
        if core_suffix:
            for part in core_suffix.split("."):
                if part.isdigit():
                    tokens.append((0, int(part)))
                else:
                    tokens.append((1, part))
        return cls(
            raw=text,
            major=major,
            minor=minor,
            patch=patch,
            prerelease=tuple(tokens),
            has_prerelease=has_pre,
        )

    def _key(self):
        # A release outranks any pre-release of the same numeric version.
        pre_rank = 0 if self.has_prerelease else 1
        return (self.major, self.minor, self.patch, pre_rank, self.prerelease)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self._key() == other._key()

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self._key() < other._key()

    def __hash__(self) -> int:
        return hash(self._key())

    def __str__(self) -> str:
        return self.raw


def parse_version(value: str) -> Version:
    return Version.parse(value)


@dataclass(frozen=True)
class ParsedClause:
    operator: str
    version: Optional[Version]
    wildcard: Optional[Tuple[int, int, int]] = None
    upper: Optional[Version] = None

    def matches(self, candidate: Version) -> bool:
        if self.operator == "*":
            return True
        if self.wildcard is not None:
            prefix = self.wildcard
            return (
                candidate.major == prefix[0]
                and (prefix[1] < 0 or candidate.minor == prefix[1])
                and (prefix[2] < 0 or candidate.patch == prefix[2])
            )
        assert self.version is not None
        op = self.operator
        if op in {"=", "=="}:
            return candidate == self.version
        if op == "!=":
            return candidate != self.version
        if op == ">=":
            return candidate >= self.version
        if op == ">":
            return candidate > self.version
        if op == "<=":
            return candidate <= self.version
        if op == "<":
            return candidate < self.version
        if op in {"~=", "^"}:
            upper = self.upper
            if upper is None:
                raise ValueError(f"constraint clause {op}{self.version} has no upper bound")
            return self.version <= candidate < upper
        raise ValueError(f"unsupported operator: {op}")

    def to_dict(self) -> dict:
        return {
            "operator": self.operator,
            "version": str(self.version) if self.version is not None else None,
            "wildcard": list(self.wildcard) if self.wildcard is not None else None,
            "upper": str(self.upper) if self.upper is not None else None,
        }


class Constraint:
    def __init__(self, raw: str, clauses: Sequence[ParsedClause]) -> None:
        self.raw = raw
        self.clauses = tuple(clauses)

    def matches(self, version: Version | str) -> bool:
        candidate = version if isinstance(version, Version) else Version.parse(version)
        return all(clause.matches(candidate) for clause in self.clauses)

    def __str__(self) -> str:
        return self.raw or "*"

    def to_dict(self) -> dict:
        return {"raw": self.raw or "*", "clauses": [c.to_dict() for c in self.clauses]}


def _parse_clause(text: str) -> ParsedClause:
    match = _CLAUSE_RE.match(text.strip())
    if not match:
        raise ValueError(f"invalid version constraint clause: {text!r}")
    operator = match.group(1) or "=="
    body = match.group(2)
    if body in {"*", "x", "X"}:
        return ParsedClause("*", None)
    if "*" in body or body.lower().endswith(".x"):
        pieces = re.split(r"[.*]", body.rstrip(".*xX"))
        pieces = [p for p in pieces if p != ""]
        nums = [int(p) if p.isdigit() else 0 for p in pieces]
        while len(nums) < 3:
            nums.append(-1)
        if operator not in {"=", "=="}:
            raise ValueError(f"wildcard constraint must use equality: {text!r}")
        return ParsedClause("wildcard", None, (nums[0], nums[1], nums[2]))
    version = Version.parse(body)
    upper: Optional[Version] = None
    if operator == "~=":
        core = body.split("-", 1)[0].split("+", 1)[0]
        count = len(core.split("."))
        if count == 2:
            upper = Version(f"{version.major + 1}.0.0", version.major + 1, 0, 0)
        else:
            upper = Version(
                f"{version.major}.{version.minor + 1}.0",
                version.major,
                version.minor + 1,
                0,
            )
    elif operator == "^":
        if version.major > 0:
            upper = Version(f"{version.major + 1}.0.0", version.major + 1, 0, 0)
        elif version.minor > 0:
            upper = Version(f"0.{version.minor + 1}.0", 0, version.minor + 1, 0)
        else:
            upper = Version(f"0.0.{version.patch + 1}", 0, 0, version.patch + 1)
    return ParsedClause(operator, version, None, upper)


def parse_constraint(value: str) -> Constraint:
    raw = (value or "*").strip()
    if not raw or raw in {"*", "any", "ANY"}:
        return Constraint(raw, (ParsedClause("*", None),))
    # Commas are the primary separator; allow bare space-separated clauses
    # such as ">=2.0.0 <3.0.0".
    parts = [p for p in re.split(r"[,\s]+", raw) if p]
    if not parts:
        return Constraint(raw, (ParsedClause("*", None),))
    clauses = [_parse_clause(part) for part in parts]
    return Constraint(raw, clauses)


def check_constraint(version: str, constraint: str) -> bool:
    try:
        return parse_constraint(constraint).matches(Version.parse(version))
    except ValueError:
        return False


def _add_issue(issues: List[PlanIssue], issue: PlanIssue) -> None:
    signature = (issue.code, issue.component, issue.artifact, issue.message)
    for existing in issues:
        if (existing.code, existing.component, existing.artifact, existing.message) == signature:
            return
    issues.append(issue)


def resolve(
    registry: ComponentRegistry,
    requested: Iterable[str] = (),
    *,
    all_components: bool = False,
    include_optional: bool = False,
    no_deps: bool = False,
    platform: Optional[PlatformInfo] = None,
) -> Resolution:
    """Resolve components and their dependencies in install order."""
    info = platform or detect_platform()
    resolution = Resolution()
    issues: List[PlanIssue] = []
    platform_key = info.key
    system = info.system

    if all_components:
        roots = [comp.name for comp in registry.for_platform(system, platform_key)]
    else:
        raw_roots = [str(name).strip() for name in requested if str(name).strip()]
        if raw_roots:
            roots = []
            for name in raw_roots:
                if name not in roots:
                    roots.append(name)
        else:
            roots = registry.default_names()

    resolution.requested = list(roots)
    if not roots:
        resolution.issues = issues
        resolution.warnings.append("no components selected")
        return resolution

    visiting: List[str] = []
    done: Set[str] = set()
    dependencies: dict[str, List[str]] = {}

    def fail(code: str, message: str, component: str) -> bool:
        _add_issue(issues, PlanIssue(code=code, message=message, component=component))
        return False

    def dfs(name: str, constraint: str, required_by: Optional[str], optional: bool) -> bool:
        comp = registry.lookup(name)
        if comp is None:
            if optional:
                resolution.skipped_optional.setdefault(required_by or "<root>", []).append(name)
                resolution.warnings.append(
                    f"optional component {name!r} required by {required_by!r} is not available"
                )
                return False
            if required_by:
                return fail(
                    "missing-dependency",
                    f"component {required_by!r} requires missing component {name!r}",
                    required_by,
                )
            return fail(
                "unknown-component",
                f"unknown component {name!r}; available: {', '.join(registry.names())}",
                name,
            )

        try:
            constraint_obj = parse_constraint(constraint)
        except ValueError as exc:
            return fail(
                "invalid-constraint",
                f"invalid constraint {constraint!r} on component {name!r}: {exc}",
                name,
            )
        if not constraint_obj.matches(Version.parse(comp.version)):
            return fail(
                "version-mismatch",
                (
                    f"component {name!r} version {comp.version} does not satisfy "
                    f"{constraint_obj} required by {required_by or 'request'}"
                ),
                name,
            )
        if not comp.supports_platform(system, platform_key):
            return fail(
                "unsupported-platform",
                f"component {name!r} does not support platform {platform_key}",
                name,
            )

        if name in done:
            # Re-validate the edge and make sure this node is reachable.
            target = registry.lookup(name)
            if target is not None:
                try:
                    if parse_constraint(constraint).matches(Version.parse(target.version)):
                        return True
                except ValueError:
                    return False
            return False
        if name in visiting:
            cycle = " -> ".join(visiting[visiting.index(name):] + [name])
            fail("dependency-cycle", f"dependency cycle detected: {cycle}", name)
            return False

        visiting.append(name)
        dep_names: List[str] = []
        if not no_deps:
            for dep in comp.depends_on:
                if not dep.active_on(system, platform_key):
                    continue
                if dep.optional and not include_optional:
                    resolution.skipped_optional.setdefault(name, []).append(dep.target)
                    continue
                # A self-dependency is always a cycle.
                if dep.target == name:
                    fail("dependency-cycle", f"dependency cycle detected: {name} -> {name}", name)
                    continue
                ok = dfs(dep.target, dep.constraint, name, dep.optional)
                if ok and dep.target not in dep_names:
                    dep_names.append(dep.target)
        visiting.pop()

        done.add(name)
        dependencies[name] = dep_names
        resolution.order.append(name)
        resolution.selected_versions[name] = comp.version
        return True

    for root in roots:
        dfs(root, "*", None, False)

    # Conflict validation across the final selection.
    reported_conflicts = set()
    for name in resolution.order:
        comp = registry.get(name)
        for conflict in comp.conflicts:
            if conflict in done:
                pair = tuple(sorted((name, conflict)))
                if pair in reported_conflicts:
                    continue
                reported_conflicts.add(pair)
                fail(
                    "component-conflict",
                    f"component {name!r} conflicts with component {conflict!r}",
                    name,
                )

    resolution.dependencies = {
        name: deps for name, deps in dependencies.items() if name in done
    }
    resolution.issues = issues
    resolution.warnings = list(resolution.warnings)
    return resolution


def resolve_dependencies(
    registry: ComponentRegistry,
    requested: Iterable[str] = (),
    **kwargs,
) -> Resolution:
    """Alias kept for callers that prefer the explicit name."""
    return resolve(registry, requested, **kwargs)
