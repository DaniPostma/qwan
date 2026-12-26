# Plugins and Local Extensions

QWAN is designed to be extended **locally**. There is no hosted plugin
marketplace, no remote plugin download command, no telemetry, and no
third-party AI service integration. Any extension you install runs on your
machine and should be treated as trusted local code.

> **Status.** Run 2 defines the CLI product and platform layer; a general
> Python plugin loader is not part of the claimed Run 2 command set. This
> guide therefore documents the supported local extension patterns available
> today (wrappers, configuration, embedding, HTTP, studio transports) and the
> reserved local plugin configuration keys. If a plugin loader lands later,
> it must remain local-only and be documented here before use.

## Extension points that exist by design

| Pattern | When to use | Interface |
| --- | --- | --- |
| **CLI wrapper script** | Add a command/workflow around `qwan` (batch compile, dataset prep, reporting) | Shell/Python wrapper calling `qwan … --json`; stable JSON output and exit codes |
| **Configuration profiles** | Environment-specific settings without code | `qwan.toml`, `~/.config/qwan/config.toml`, `[profiles.*]` — see [Configuration](config.md) |
| **Local HTTP API** | Connect a separate local app/frontend to a model | `qwan serve` + `/v1/*` routes — see [Serving](serving.md) and [API reference](../api-reference.md#http-api) |
| **C++ embedding (`libqwan`)** | Execute a qbin v2 in your C++17 application | `include/qbin/`, `Loader`, `GraphExecutor` — see [API reference](../api-reference.md#c-api-libqwan) |
| **Studio compiler transports** | Integrate the studio with your own build service | Implement `CompileTransport` in `studio/src/compiler-bridge/transport.ts` semantics (HTTP NDJSON/SSE, stdio WebSocket, or preview) |
| **Local Python adapters** | Drive training/data from Python | Python adapter interfaces over the training/runtime contracts — see [API reference](../api-reference.md#python-adapter-interfaces) |

These don't require any plugin runtime and are the recommended path for
scripting and automation.

## Reserved local plugin configuration

The CLI config reserves a disabled-by-default local plugin section so a future
or locally installed extension can be allowlisted explicitly:

```toml
[plugins]
paths = [".qwan/plugins", "~/qwan-plugins"]  # local files/dirs to search
enabled = ["my-plugin"]                       # explicit allowlist; default []

[plugins.settings.my-plugin]
threshold = 0.5
output_dir = "out/custom"
```

Rules for any local plugin:

1. **Explicit opt-in.** Only names listed in `enabled` are loaded. Nothing is
   discovered and executed implicitly from the current directory.
2. **Local paths only.** `paths` entries must be local files/directories (no
   URLs); `~` may expand to your home directory.
3. **No network-AI dependencies.** Plugins must not require hosted inference,
   model downloads, or external AI SDKs. They may only call the local QWAN
   CLI/runtime/API or your own local code.
4. **Isolation is your responsibility.** Python plugins run with your user
   permissions. Review code before enabling it. `qwan --offline` and
   `--non-interactive` still apply to CLI behavior; plugins must honor them.
5. **Diagnostics, not crashes.** A failing plugin must emit a diagnostic and
   let the core command fail with exit code `1` or `8`; it must not corrupt
   model files (writes go through atomic paths only).
6. **Never modify loaded `.qbin` banks in place.** Produce a new artifact via
   the compiler/writer path and validate it with `qwan inspect --verify`.

Because the plugin loader is not part of the Run 2 verified surface, keep
automation in wrapper scripts or embed `libqwan`/HTTP today; `[plugins]` keys
are validated as configuration but do not imply an unverified hook API.

## Pattern 1: wrapper script with `--json`

The CLI is designed to be scripted: `--json` emits one JSON document on
stdout, logs/diagnostics go to stderr, and exit codes are stable (see
[CLI reference](../cli-reference.md#exit-codes)).

Example `qwan-batch-compile` (Bash, no external AI/network):

```bash
#!/usr/bin/env bash
set -euo pipefail
outdir="${1:?usage: qwan-batch-compile SPEC...}"
mkdir -p "$outdir"
for spec in "${@:2}"; do
  name="$(basename "${spec%.qms}")"
  qwan --no-tui compile "$spec" --out "$outdir/$name.qbin" --manifest "$outdir/$name.manifest.json" --json
  qwan --no-tui inspect model "$outdir/$name.qbin" --verify --json >/dev/null
  echo "built $name"
done
```

Example Python wrapper using the CLI adapter style (stdlib only):

```python
import json, subprocess, sys

def run_qwan(*args: str) -> dict:
    proc = subprocess.run(
        ["qwan", "--no-tui", "--json", *args],
        capture_output=True, text=True, check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"qwan exited {proc.returncode}")
    return json.loads(proc.stdout)

summary = run_qwan("inspect", "model", sys.argv[1], "--verify")
assert summary.get("ok") is True
print(summary.get("version"), len(summary.get("sections", [])))
```

A robust wrapper checks `returncode`, parses only stdout, and treats unknown
JSON fields as additive.

## Pattern 2: config profiles for workflows

```toml
# ~/.config/qwan/config.toml
[profiles.ci]
[profiles.ci.ui]
tui = false
color = "never"

[profiles.ci.compiler]
strict = true

[profiles.gpubox.runtime]
threads = 8
```

```sh
qwan --profile ci compile model.qms --check
qwan --profile gpubox bench out/model.qbin --suite latency
```

## Pattern 3: embed or serve

- **C++**: link `libqwan.a` and open the `.qbin` with the loader/executor
  (see [API reference](../api-reference.md#c-api-libqwan)).
- **Local process**: `qwan serve` and use the HTTP routes; restrict to
  `127.0.0.1` and optionally set `--token` (`QWAN_SERVE_TOKEN`).
- **Studio**: point a custom `CompileTransport` at your own local build
  service; keep the protocol (`compile-request`, `progress`, `diagnostic`,
  `result`/`error`/`canceled`) and never report `preview: false` unless the
  native compiler actually ran.

## Security and privacy checklist

- [ ] Extension code is local and reviewed; no remote plugin fetch.
- [ ] No secrets logged or baked into model files/manifests.
- [ ] Extension honors `--offline`, `--no-tui`, `--non-interactive`, `--json`.
- [ ] Extension writes only to user-specified local paths; never mutates an
      existing `.qbin` in place.
- [ ] No external AI/model/inference dependencies are introduced (repository
      policy; also see [SECURITY.md](../../SECURITY.md)).
- [ ] Failure paths return documented exit codes and diagnostics.

## Next steps

- [Configuration](config.md)
- [API reference](../api-reference.md)
- [Publishing](publishing.md)
- [Troubleshooting](troubleshooting.md)
