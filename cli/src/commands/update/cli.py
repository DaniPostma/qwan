"""`qwan update` command implementation.

Supports version checks, channel selection, changelog preview, dry runs, staged
downloads with checksum/signature verification, atomic activation, and rollback
to the previous version. Works offline from the update cache and degrades from
Rich/Textual to plain text when optional UI dependencies are absent.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Mapping, Optional, Sequence, TextIO, Tuple

from .cache import DEFAULT_MANIFEST_TTL, UpdateCache
from .errors import (
    AssetNotFoundError,
    ChecksumError,
    FeedUnavailableError,
    ManifestError,
    OfflineCacheMissError,
    ReleaseNotFoundError,
    RollbackError,
    SignatureError,
    UpdateError,
    UsageError,
)
from .installer import (
    InstallLayout,
    Installer,
    StateStore,
    default_install_root,
    detect_local_version,
)
from .manifest import (
    LocalManifestFeed,
    ManifestFeed,
    StaticManifestFeed,
    feed_from_location,
    fetch_manifest,
    parse_manifest,
)
from .models import (
    Asset,
    CheckResult,
    InstallState,
    ManifestFetch,
    Release,
    RollbackResult,
    UpdatePlan,
    UpdateManifest,
    UpdateResult,
    VerificationReport,
)
from .output import (
    confirm,
    render_check,
    render_message,
    render_plan,
    render_rollback,
    render_update_result,
    render_versions,
)
from .progress import (
    BaseProgress,
    PlainProgress,
    QuietProgress,
    RichProgress,
    rich_available,
    run_textual_operation,
    textual_available,
)
from .semver import (
    CHANNELS,
    Version,
    channel_allows_version,
    normalize_channel,
)
from .verify import (
    TrustStore,
    VerificationPolicy,
    verify_release_manifest,
)

SHOW_VERSION = "__SHOW__"
_TRUTHY = {"1", "true", "yes", "on", "y"}


# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------


def add_arguments(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """Attach update arguments to an existing parser/subparser."""

    parser.add_argument(
        "--check",
        action="store_true",
        help="Check for an available update without downloading or installing",
    )
    parser.add_argument(
        "--channel",
        metavar="CHANNEL",
        default=None,
        help=f"Release channel ({', '.join(CHANNELS)}; default: stable)",
    )
    parser.add_argument(
        "--version",
        nargs="?",
        const=SHOW_VERSION,
        default=None,
        metavar="VERSION",
        help=(
            "Target version to install; with no value, print the local version"
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Resolve and verify the plan without downloading or installing",
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Assume yes for confirmation prompts (required non-interactively)",
    )
    parser.add_argument(
        "--rollback",
        action="store_true",
        help="Switch back to the previously installed version",
    )
    parser.add_argument(
        "--changelog",
        action="store_true",
        help="Preview the changelog for the target release and exit",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Use only the local cache; never access the network",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Allow reinstalling/downgrading or replacing an existing version",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON",
    )
    parser.add_argument(
        "--tui",
        action="store_true",
        help="Run the install/rollback progress view in Textual (when available)",
    )
    parser.add_argument(
        "--no-tui",
        action="store_true",
        help="Disable the Textual progress view",
    )
    parser.add_argument(
        "--plain",
        action="store_true",
        help="Disable Rich rendering and use plain text output",
    )
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Suppress progress output (errors and final result remain)",
    )
    parser.add_argument(
        "--feed",
        "--manifest-url",
        "--manifest",
        dest="feed",
        default=None,
        metavar="LOCATION",
        help=(
            "Release manifest location (file path, file://, http:// or https://); "
            "defaults to $QWAN_UPDATE_FEED or <install-root>/update-manifest.json"
        ),
    )
    parser.add_argument(
        "--trusted-keys",
        default=None,
        metavar="FILE",
        help="JSON file with trusted Ed25519 public keys",
    )
    parser.add_argument(
        "--require-signature",
        action="store_true",
        help="Fail if the release manifest or selected asset is unsigned",
    )
    parser.add_argument(
        "--require-asset-signature",
        action="store_true",
        help="Require a detached signature over the selected artifact",
    )
    parser.add_argument(
        "--install-root",
        default=None,
        metavar="DIR",
        help="Installation root (default: $QWAN_INSTALL_ROOT or ~/.qwan)",
    )
    parser.add_argument(
        "--cache-dir",
        default=None,
        metavar="DIR",
        help="Update cache directory (default: $QWAN_CACHE_DIR or XDG cache)",
    )
    parser.add_argument(
        "--cache-ttl",
        type=float,
        default=DEFAULT_MANIFEST_TTL,
        metavar="SECONDS",
        help="Manifest cache freshness window in seconds (default: 21600)",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Ignore a fresh cached manifest and re-fetch the feed",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        metavar="SECONDS",
        help="Network timeout for manifest and artifact downloads (default: 30)",
    )
    parser.add_argument(
        "--local-version",
        default=None,
        metavar="VERSION",
        help="Override the detected local version (for integrations/tests)",
    )
    return parser


def build_parser(prog: str = "qwan update") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        description=(
            "Check for and install qwan updates with verification, atomic "
            "activation, and rollback."
        ),
    )
    add_arguments(parser)
    return parser


_DEFAULT_NAMESPACE = vars(build_parser().parse_args([]))


# ---------------------------------------------------------------------------
# Environment / option helpers
# ---------------------------------------------------------------------------


def _env_map(env: Optional[Mapping[str, str]]) -> Mapping[str, str]:
    return os.environ if env is None else env


def _env_flag(env: Mapping[str, str], name: str) -> bool:
    return str(env.get(name, "")).strip().lower() in _TRUTHY


@dataclass
class _Runtime:
    args: argparse.Namespace
    env: Mapping[str, str]
    stdout: TextIO
    stderr: TextIO
    stdin: TextIO
    layout: InstallLayout
    cache: UpdateCache
    trust: TrustStore
    policy: VerificationPolicy
    channel: str
    use_rich: bool
    state: InstallState


def _emit_json(value: Any, stdout: TextIO) -> None:
    try:
        stdout.write(json.dumps(value, indent=2, ensure_ascii=False) + "\n")
        stdout.flush()
    except OSError:
        pass


def _normalize_namespace(ns: Any) -> argparse.Namespace:
    if isinstance(ns, argparse.Namespace):
        values = vars(ns).copy()
    elif isinstance(ns, Mapping):
        values = dict(ns)
    else:
        raise TypeError("expected argparse.Namespace or mapping")
    merged = dict(_DEFAULT_NAMESPACE)
    for key, value in values.items():
        # Do not overwrite explicit values with None defaults from callers.
        if value is None and key in merged and key not in {"channel", "version", "feed", "trusted_keys", "install_root", "cache_dir", "local_version"}:
            continue
        merged[key] = value
    return argparse.Namespace(**merged)


def _detect_version_and_state(
    args: argparse.Namespace, layout: InstallLayout, state: InstallState
) -> Version:
    raw = detect_local_version(layout, explicit=args.local_version)
    if not raw:
        raw = "0.0.0"
    # If state has a version and explicit override absent, prefer state.
    if not args.local_version and not os.environ.get("QWAN_VERSION") and state.current_version:
        raw = state.current_version
    try:
        return Version.parse(raw)
    except UsageError as exc:
        raise UsageError(f"cannot determine local version: {exc}") from exc


def _resolve_channel(
    args: argparse.Namespace, env: Mapping[str, str], state: InstallState
) -> str:
    raw = (
        args.channel
        or str(env.get("QWAN_UPDATE_CHANNEL", "")).strip()
        or state.channel
        or "stable"
    )
    return normalize_channel(raw)


def _resolve_feed_location(
    args: argparse.Namespace, env: Mapping[str, str], layout: InstallLayout
) -> str:
    if args.feed:
        return str(args.feed)
    env_feed = str(env.get("QWAN_UPDATE_FEED", "")).strip()
    if env_feed:
        return env_feed
    candidates = [
        layout.root / "update-manifest.json",
        layout.root / "release-manifest.json",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return str(candidates[0])


def _make_policy(args: argparse.Namespace, env: Mapping[str, str], trust: TrustStore) -> VerificationPolicy:
    require_sig = bool(
        args.require_signature or _env_flag(env, "QWAN_UPDATE_REQUIRE_SIGNATURE")
    )
    require_asset_sig = bool(
        args.require_asset_signature
        or _env_flag(env, "QWAN_UPDATE_REQUIRE_ASSET_SIGNATURE")
    )
    return VerificationPolicy(
        require_checksum=True,
        require_signature=require_sig,
        require_asset_signature=require_asset_sig,
        trusted_keys=trust,
    )


def _setup_runtime(
    args: argparse.Namespace,
    *,
    env: Optional[Mapping[str, str]] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    stdin: Optional[TextIO] = None,
    install_root: Optional[str] = None,
    cache_dir: Optional[str] = None,
) -> _Runtime:
    env_map = _env_map(env)
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    inp = stdin or sys.stdin
    root_value = args.install_root or install_root or default_install_root()
    layout = InstallLayout(Path(root_value))
    cache_value = args.cache_dir or cache_dir
    cache = UpdateCache(cache_value) if cache_value else UpdateCache()
    trust = TrustStore.load_default(layout.root, explicit_file=args.trusted_keys)
    policy = _make_policy(args, env_map, trust)
    state = StateStore(layout).load()
    channel = _resolve_channel(args, env_map, state)
    use_rich = bool(not args.json and not args.plain and rich_available())
    return _Runtime(
        args=args,
        env=env_map,
        stdout=out,
        stderr=err,
        stdin=inp,
        layout=layout,
        cache=cache,
        trust=trust,
        policy=policy,
        channel=channel,
        use_rich=use_rich,
        state=state,
    )


# ---------------------------------------------------------------------------
# Manifest resolution, selection, and planning
# ---------------------------------------------------------------------------


def _resolve_manifest(
    rt: _Runtime,
    feed: ManifestFeed,
    warnings: List[str],
) -> ManifestFetch:
    args = rt.args
    channel = rt.channel
    cached = rt.cache.read_manifest(
        channel,
        ttl_seconds=float(args.cache_ttl),
        allow_stale=True,
    )
    if args.offline:
        if cached is None:
            # A local/in-memory manifest is already offline-friendly.
            if isinstance(feed, (LocalManifestFeed, StaticManifestFeed)):
                manifest, result = fetch_manifest(feed)
                rt.cache.put_manifest(
                    channel,
                    result.data,
                    source=result.source,
                    fetched_at=result.fetched_at,
                )
                return ManifestFetch(
                    manifest=manifest,
                    from_cache=False,
                    stale=False,
                    source=result.source,
                    fetched_at=result.fetched_at,
                )
            raise OfflineCacheMissError(
                f"no cached manifest for channel {channel!r}",
                detail=f"cache: {rt.cache.root}; run once online to populate it",
            )
        if cached.stale:
            warnings.append(
                f"using stale cached manifest for channel {channel!r} "
                f"(age {int(cached.age_seconds)}s)"
            )
        source = rt.cache.manifest_source(channel) or cached.manifest.source
        return ManifestFetch(
            manifest=cached.manifest,
            from_cache=True,
            stale=cached.stale,
            source=source,
            fetched_at=cached.fetched_at,
        )
    if cached is not None and not cached.stale and not args.refresh:
        source = rt.cache.manifest_source(channel) or cached.manifest.source
        return ManifestFetch(
            manifest=cached.manifest,
            from_cache=True,
            stale=False,
            source=source,
            fetched_at=cached.fetched_at,
        )
    try:
        manifest, result = fetch_manifest(feed)
    except FeedUnavailableError as exc:
        if cached is not None:
            warnings.append(
                f"manifest feed unavailable ({exc.message}); "
                f"using {'stale ' if cached.stale else ''}cached manifest"
            )
            source = rt.cache.manifest_source(channel) or cached.manifest.source
            return ManifestFetch(
                manifest=cached.manifest,
                from_cache=True,
                stale=True,
                source=source,
                fetched_at=cached.fetched_at,
            )
        raise
    rt.cache.put_manifest(
        channel,
        result.data,
        source=result.source,
        fetched_at=result.fetched_at,
    )
    return ManifestFetch(
        manifest=manifest,
        from_cache=False,
        stale=False,
        source=result.source,
        fetched_at=result.fetched_at,
    )


def _select_release(
    rt: _Runtime,
    manifest: UpdateManifest,
    local: Version,
    warnings: List[str],
) -> Tuple[Optional[Release], Optional[Asset], bool, bool]:
    """Return ``(release, asset, update_available, ahead)``."""

    args = rt.args
    explicit_target = args.version if args.version not in (None, SHOW_VERSION) else None
    if explicit_target:
        release = manifest.get_release(explicit_target)
        if release is None:
            available = ", ".join(
                str(r.version) for r in sorted(manifest.releases, key=lambda r: r.version)
            ) or "none"
            raise ReleaseNotFoundError(
                f"version {explicit_target} not found in manifest",
                detail=f"available: {available}",
            )
        if release.yanked and not args.force:
            raise ReleaseNotFoundError(
                f"version {release.version} is yanked; pass --force to install it"
            )
        if not channel_allows_version(rt.channel, release.version):
            warnings.append(
                f"version {release.version} is not normally offered on the "
                f"{rt.channel} channel (installing explicit version)"
            )
        if release.channel == "nightly" and rt.channel != "nightly":
            warnings.append(
                f"version {release.version} is labelled nightly while channel is "
                f"{rt.channel}"
            )
        if release.yanked:
            warnings.append(f"version {release.version} is yanked")
        asset = release.select_asset()
        update_available = release.version > local
        ahead = release.version < local
        if ahead:
            warnings.append(
                f"target version {release.version} is older than installed {local} "
                "(downgrade)"
            )
        return release, asset, update_available, ahead

    release = manifest.latest(rt.channel, current=local)
    if release is None:
        # Maybe releases exist but none are compatible with the current version.
        any_channel = manifest.latest(rt.channel, current=None)
        if any_channel is None:
            warnings.append(f"no releases are available for channel {rt.channel!r}")
            return None, None, False, False
        raise ManifestError(
            f"release {any_channel.version} is not compatible with installed "
            f"version {local}",
            detail="check minimum_version/maximum_version in the manifest",
        )
    asset = release.select_asset()
    if release.version > local:
        return release, asset, True, False
    if release.version < local:
        return release, asset, False, True
    return release, asset, False, False


def _build_changelog(
    manifest: UpdateManifest,
    local: Version,
    release: Release,
    channel: str,
) -> List[Release]:
    if release.version > local:
        entries = manifest.changelog_between(local, release.version, channel=channel)
    else:
        entries = [release]
    if not any(entry.version == release.version for entry in entries):
        entries.append(release)
    entries.sort(key=lambda r: r.version)
    return entries


def _preflight_asset(asset: Asset, policy: VerificationPolicy) -> None:
    if policy.require_checksum and not asset.has_checksum():
        raise ChecksumError(
            f"artifact {asset.name} has no checksum in the release manifest",
            detail="refusing to install unverified artifacts",
        )
    if policy.require_asset_signature and asset.signature is None:
        raise SignatureError(
            f"artifact {asset.name} has no signature but one is required"
        )
    if asset.signature is not None and not policy.trusted_keys:
        raise SignatureError(
            f"artifact {asset.name} is signed but no trusted keys are configured"
        )


def _verify_manifest_or_raise(
    manifest: UpdateManifest, policy: VerificationPolicy
) -> VerificationReport:
    try:
        return verify_release_manifest(manifest, policy)
    except SignatureError:
        raise


def _check_flow(rt: _Runtime, feed: ManifestFeed, local: Version) -> int:
    warnings: List[str] = []
    fetch = _resolve_manifest(rt, feed, warnings)
    manifest_report = _verify_manifest_or_raise(fetch.manifest, rt.policy)
    release, asset, update_available, ahead = _select_release(
        rt, fetch.manifest, local, warnings
    )
    latest = release.version if release is not None else None
    changelog: List[Release] = []
    if release is not None:
        changelog = _build_changelog(
            fetch.manifest, local, release, rt.channel
        )
        if asset is not None and (update_available or rt.args.changelog):
            # Surface missing checksums during check without blocking status.
            if rt.policy.require_checksum and not asset.has_checksum():
                warnings.append(
                    f"release {release.version} artifact {asset.name} has no checksum"
                )
    result = CheckResult(
        local_version=local,
        channel=rt.channel,
        latest_version=latest,
        update_available=update_available,
        target_release=release,
        asset=asset,
        changelog=changelog,
        from_cache=fetch.from_cache,
        stale=fetch.stale,
        ahead=ahead,
        warnings=list(warnings),
    )
    if fetch.manifest.signatures and not manifest_report.manifest_signature_verified:
        result.warnings.append("manifest signature was not verified")
    if rt.args.json:
        _emit_json(result.to_dict(), rt.stdout)
    else:
        render_check(
            result,
            use_rich=rt.use_rich,
            include_changelog=bool(rt.args.changelog),
            stream=rt.stdout,
        )
    return 0


def _build_plan(
    rt: _Runtime, feed: ManifestFeed, local: Version
) -> Tuple[UpdatePlan, Optional[int]]:
    """Build an update plan.

    Returns ``(plan, early_exit_code)``; when the early exit code is not None
    the command should return it directly (already up to date / no release).
    """

    warnings: List[str] = []
    fetch = _resolve_manifest(rt, feed, warnings)
    setattr(rt, "manifest_source", fetch.source)
    manifest_report = _verify_manifest_or_raise(fetch.manifest, rt.policy)
    release, asset, update_available, ahead = _select_release(
        rt, fetch.manifest, local, warnings
    )
    if release is None or asset is None:
        result = CheckResult(
            local_version=local,
            channel=rt.channel,
            latest_version=None,
            update_available=False,
            from_cache=fetch.from_cache,
            stale=fetch.stale,
            warnings=list(warnings),
        )
        if rt.args.json:
            _emit_json(result.to_dict(), rt.stdout)
        else:
            render_check(
                result,
                use_rich=rt.use_rich,
                include_changelog=False,
                stream=rt.stdout,
            )
        return None, 0  # type: ignore[return-value]

    explicit_target = rt.args.version if rt.args.version not in (None, SHOW_VERSION) else None
    if release.version == local and not rt.args.force:
        result = CheckResult(
            local_version=local,
            channel=rt.channel,
            latest_version=release.version,
            update_available=False,
            target_release=release,
            asset=asset,
            changelog=[release],
            from_cache=fetch.from_cache,
            stale=fetch.stale,
            warnings=list(warnings),
        )
        if rt.args.json:
            _emit_json(
                {
                    **result.to_dict(),
                    "message": f"qwan {local} is already installed",
                },
                rt.stdout,
            )
        else:
            render_message(
                f"qwan {local} is already installed (use --force to reinstall)",
                use_rich=rt.use_rich,
                stream=rt.stdout,
            )
        return None, 0  # type: ignore[return-value]

    if release.version < local and not explicit_target and not rt.args.force:
        result = CheckResult(
            local_version=local,
            channel=rt.channel,
            latest_version=release.version,
            update_available=False,
            target_release=release,
            asset=asset,
            from_cache=fetch.from_cache,
            stale=fetch.stale,
            ahead=True,
            warnings=list(warnings),
        )
        if rt.args.json:
            _emit_json(result.to_dict(), rt.stdout)
        else:
            render_check(
                result,
                use_rich=rt.use_rich,
                include_changelog=bool(rt.args.changelog),
                stream=rt.stdout,
            )
        return None, 0  # type: ignore[return-value]

    _preflight_asset(asset, rt.policy)
    changelog = _build_changelog(fetch.manifest, local, release, rt.channel)
    report = VerificationReport(
        manifest_signature_verified=manifest_report.manifest_signature_verified,
        manifest_key_ids=list(manifest_report.manifest_key_ids),
    )
    plan = UpdatePlan(
        local_version=local,
        target_release=release,
        channel=rt.channel,
        asset=asset,
        current_installation=str(rt.layout.root),
        changelog=changelog,
        dry_run=bool(rt.args.dry_run),
        already_current=(release.version == local),
        downgrade=(release.version < local),
        cached_artifact=rt.cache.has_artifact(asset),
        from_cached_manifest=fetch.from_cache,
        stale_manifest=fetch.stale,
        warnings=list(warnings),
        verification=report,
    )
    return plan, None


# ---------------------------------------------------------------------------
# Rollback flow
# ---------------------------------------------------------------------------


def _rollback_flow(rt: _Runtime) -> int:
    args = rt.args
    state = rt.state
    if not state.previous_version or not state.previous_target:
        raise RollbackError(
            "no previous version is recorded for rollback",
            detail=str(rt.layout.state_path),
        )
    target = rt.layout.resolve_target(state.previous_target)
    if not target.exists():
        raise RollbackError(
            f"previous version target is missing: {target}",
            detail="cannot roll back because the previous version files were removed",
        )
    from_version = state.current_version or "unknown"
    to_version = state.previous_version
    if args.dry_run:
        result = RollbackResult(
            success=True,
            from_version=from_version,
            to_version=to_version,
            target_path=str(target),
            message=f"Dry run: would roll back qwan from {from_version} to {to_version}",
            dry_run=True,
        )
        if args.json:
            _emit_json({**result.to_dict(), "action": "rollback"}, rt.stdout)
        else:
            render_rollback(result, use_rich=rt.use_rich, stream=rt.stdout)
        return 0
    if not args.yes:
        ok = confirm(
            f"Roll back qwan from {from_version} to {to_version}?",
            assume_yes=False,
            input_stream=rt.stdin,
            output_stream=rt.stdout,
        )
        if not ok:
            raise UsageError(
                "confirmation required; pass --yes to roll back non-interactively"
            )
    return _execute_with_ui(rt, title=f"Rolling back qwan to {to_version}", action="rollback")


# ---------------------------------------------------------------------------
# Execution with plain/Rich/Textual progress
# ---------------------------------------------------------------------------


def _make_reporter(rt: _Runtime) -> BaseProgress:
    args = rt.args
    if args.json:
        return QuietProgress(stream=rt.stderr)
    if args.quiet:
        return PlainProgress(stream=rt.stdout, quiet=True)
    if rt.use_rich:
        try:
            from rich.console import Console

            console = Console(file=rt.stdout, stderr=False)
            return RichProgress(console=console)
        except Exception:
            pass
    return PlainProgress(stream=rt.stdout)


def _execute_with_ui(rt: _Runtime, *, title: str, action: str) -> int:
    """Run install or rollback with the selected progress UI."""

    args = rt.args
    plan_context: Optional[UpdatePlan] = None
    # The caller stores the plan on rt for install; rollback passes None.
    plan_context = getattr(rt, "plan", None)

    def operation(sink: Any) -> Any:
        installer = Installer(
            rt.layout,
            rt.cache,
            rt.policy,
            sink=sink,
            timeout=float(args.timeout),
            offline=bool(args.offline),
            force=bool(args.force),
            lock_timeout=float(args.timeout) if args.timeout > 0 else 30.0,
        )
        if action == "rollback":
            return installer.rollback()
        assert plan_context is not None
        base_source = getattr(rt, "manifest_source", "") or ""
        return installer.install(
            plan_context.target_release,
            plan_context.asset,
            channel=rt.channel,
            base_source=base_source,
            current_version=str(plan_context.local_version),
        )

    use_tui = bool(
        args.tui
        and not args.no_tui
        and not args.json
        and textual_available()
    )
    if args.tui and not use_tui and not args.no_tui and not args.json:
        render_message(
            "Textual is unavailable or disabled; falling back to "
            f"{'Rich' if rt.use_rich else 'plain'} output",
            level="warning",
            use_rich=rt.use_rich,
            stream=rt.stdout,
        )
    if use_tui:
        try:
            interactive = bool(
                getattr(rt.stdout, "isatty", lambda: False)()
                and getattr(rt.stdin, "isatty", lambda: False)()
            )
        except Exception:
            interactive = False
        if not interactive:
            render_message(
                "--tui requires an interactive terminal; using non-TUI output",
                level="warning",
                use_rich=rt.use_rich,
                stream=rt.stdout,
            )
            use_tui = False
    result: Any
    if use_tui:
        result = run_textual_operation(title, operation)
    else:
        reporter = _make_reporter(rt)
        try:
            result = operation(reporter)
        finally:
            with_suppress = getattr(reporter, "close", None)
            if with_suppress is not None:
                try:
                    reporter.close()
                except Exception:
                    pass
    if action == "rollback":
        rollback_result: RollbackResult = result
        if rt.args.json:
            _emit_json({**rollback_result.to_dict(), "action": "rollback"}, rt.stdout)
        else:
            render_rollback(rollback_result, use_rich=rt.use_rich, stream=rt.stdout)
        return 0
    update_result: UpdateResult = result
    if plan_context is not None:
        merged = list(plan_context.warnings) + list(update_result.warnings)
        update_result.warnings = list(dict.fromkeys(merged))
        if plan_context.verification.manifest_signature_verified:
            update_result.manifest_signature_verified = True
    if rt.args.json:
        _emit_json({**update_result.to_dict(), "action": "install"}, rt.stdout)
    else:
        render_update_result(update_result, use_rich=rt.use_rich, stream=rt.stdout)
    return 0


def _update_flow(rt: _Runtime, feed: ManifestFeed, local: Version) -> int:
    args = rt.args
    plan, early = _build_plan(rt, feed, local)
    if early is not None:
        return early
    assert plan is not None
    if args.dry_run:
        if args.json:
            _emit_json(
                {
                    "success": True,
                    "action": "install",
                    "dry_run": True,
                    "plan": plan.to_dict(),
                },
                rt.stdout,
            )
        else:
            render_plan(
                plan,
                use_rich=rt.use_rich,
                include_changelog=True,
                stream=rt.stdout,
            )
        return 0
    if not args.json:
        render_plan(
            plan,
            use_rich=rt.use_rich,
            include_changelog=True,
            stream=rt.stdout,
        )
    if not args.yes:
        if args.json:
            raise UsageError(
                "confirmation required; pass --yes to install non-interactively"
            )
        ok = confirm(
            f"Install qwan {plan.target_version} "
            f"(channel {plan.channel})?",
            assume_yes=False,
            input_stream=rt.stdin,
            output_stream=rt.stdout,
        )
        if not ok:
            raise UsageError(
                "update cancelled; pass --yes to install non-interactively"
            )
    rt.plan = plan  # type: ignore[attr-defined]
    return _execute_with_ui(
        rt, title=f"Updating qwan {local} → {plan.target_version}", action="install"
    )


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def execute(
    ns: argparse.Namespace,
    *,
    env: Optional[Mapping[str, str]] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    stdin: Optional[TextIO] = None,
    install_root: Optional[str] = None,
    cache_dir: Optional[str] = None,
    feed: Optional[ManifestFeed] = None,
) -> int:
    """Execute a parsed update command and return a process exit code."""

    args = _normalize_namespace(ns)
    rt: Optional[_Runtime] = None
    use_json = bool(getattr(args, "json", False))
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    try:
        if args.timeout is None or float(args.timeout) <= 0:
            raise UsageError("--timeout must be greater than zero")
        if args.cache_ttl is None or float(args.cache_ttl) < 0:
            raise UsageError("--cache-ttl cannot be negative")
        if args.check and args.rollback:
            raise UsageError("--check cannot be combined with --rollback")
        if args.changelog and args.rollback:
            raise UsageError("--changelog cannot be combined with --rollback")
        if args.rollback and args.version not in (None, SHOW_VERSION):
            raise UsageError("--rollback cannot be combined with a target --version")
        if args.tui and args.no_tui:
            raise UsageError("--tui and --no-tui are mutually exclusive")
        rt = _setup_runtime(
            args,
            env=env,
            stdout=out,
            stderr=err,
            stdin=stdin,
            install_root=install_root,
            cache_dir=cache_dir,
        )
        local = _detect_version_and_state(args, rt.layout, rt.state)
        if args.version == SHOW_VERSION:
            if args.json:
                _emit_json(
                    {
                        "version": str(local),
                        "channel": rt.channel,
                        "installed": bool(rt.state.current_version),
                        "install_root": str(rt.layout.root),
                    },
                    rt.stdout,
                )
            else:
                render_versions(
                    local, rt.channel, rt.state, use_rich=rt.use_rich
                )
            return 0
        if args.rollback:
            return _rollback_flow(rt)
        location = _resolve_feed_location(args, rt.env, rt.layout)
        active_feed = feed if feed is not None else feed_from_location(location)
        if args.check or args.changelog:
            return _check_flow(rt, active_feed, local)
        return _update_flow(rt, active_feed, local)
    except UpdateError as exc:
        if use_json:
            _emit_json(
                {
                    "success": False,
                    "error": {
                        "code": exc.code,
                        "message": exc.message,
                        "detail": exc.detail,
                        "exit_code": exc.exit_code,
                    },
                },
                out,
            )
        else:
            text = f"error: {exc.message}"
            if exc.detail:
                text += f" ({exc.detail})"
            render_message(text, level="error", use_rich=False, stream=err)
        return exc.exit_code
    except KeyboardInterrupt:
        if use_json:
            _emit_json(
                {
                    "success": False,
                    "error": {
                        "code": "cancelled",
                        "message": "update cancelled by user",
                        "detail": None,
                        "exit_code": 130,
                    },
                },
                out,
            )
        else:
            render_message(
                "update cancelled", level="warning", use_rich=False, stream=err
            )
        return 130
    except BrokenPipeError:
        return 1
    except Exception as exc:  # noqa: BLE001 - defensive CLI boundary
        if use_json:
            _emit_json(
                {
                    "success": False,
                    "error": {
                        "code": "internal_error",
                        "message": str(exc),
                        "detail": type(exc).__name__,
                        "exit_code": 1,
                    },
                },
                out,
            )
        else:
            render_message(
                f"error: unexpected update failure: {exc}",
                level="error",
                use_rich=False,
                stream=err,
            )
        return 1


def run(
    argv: Optional[Sequence[str]] = None,
    *,
    env: Optional[Mapping[str, str]] = None,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    stdin: Optional[TextIO] = None,
    install_root: Optional[str] = None,
    cache_dir: Optional[str] = None,
    feed: Optional[ManifestFeed] = None,
    prog: str = "qwan update",
) -> int:
    """Parse CLI arguments and execute the update command."""

    parser = build_parser(prog=prog)
    ns = parser.parse_args(list(argv) if argv is not None else None)
    return execute(
        ns,
        env=env,
        stdout=stdout,
        stderr=stderr,
        stdin=stdin,
        install_root=install_root,
        cache_dir=cache_dir,
        feed=feed,
    )


def run_from_namespace(ns: Any, **kwargs: Any) -> int:
    """Execute from an argparse namespace produced by an outer dispatcher."""

    return execute(_normalize_namespace(ns), **kwargs)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Console-script compatible entry point (returns an exit code)."""

    return run(argv)


def register(subparsers: Any, name: str = "update") -> argparse.ArgumentParser:
    """Register the ``update`` subcommand on an argparse subparser action."""

    parser = subparsers.add_parser(
        name,
        help="Check for and install qwan updates",
        description=(
            "Check for updates, preview changelogs, install verified updates "
            "atomically, or roll back to the previous version."
        ),
    )
    add_arguments(parser)
    parser.set_defaults(command="update", handler=run_from_namespace)
    return parser


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
