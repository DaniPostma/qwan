# Installer Layout Specification

**Owner:** A01  
**Status:** published  
**Companion to:** [`installer-spec.md`](installer-spec.md)

## 1. Prefix resolution

The installer resolves the install root (`<prefix>`) in this order:

1. `--prefix <path>` CLI flag (highest priority; `~` is expanded).
2. `QWAN_PREFIX` environment variable.
3. Default:
   - `/usr/local` when the effective user id is `0` (root);
   - otherwise `${HOME}/.local`.

`<prefix>` MUST be an absolute path after expansion. A relative `--prefix` is
resolved against the current working directory and normalized; path traversal
(`..`) is allowed only to normalize the string, never to escape into an
unrelated system directory without explicit `--prefix`. Empty values are a
usage error (exit 2).

Writable check: the installer verifies it can create `<prefix>` and write
inside it before downloading. Permission failure exits 6 with a hint to use
`--prefix ~/.local` or a sudo invocation.

## 2. Installed tree

```
<prefix>/
  bin/
    qwan                                # primary CLI shim (POSIX sh; qwan.ps1/.cmd on Windows)
    qwan-studio                         # Studio TUI shim (POSIX sh; .ps1/.cmd on Windows)
  share/
    qwan/
      install.json                      # installer state + manifest (mode 0644)
      current -> versions/<version>     # relative symlink; atomic swap target
      versions/
        <version>/
          VERSION                       # single line, e.g. 2.0.0
          manifest.json                 # release manifest (see installer-artifacts.md)
          LICENSE
          README.md
          cli/
            src/
              qwan_cli/ ...
              commands/ ...
              studio/entry/ ...
              studio/shell/ ...
              shell/ ...
              design/ ...
              platform/ ...
              project/ ...
          completions/                  # copy of static completion scripts
            qwan.bash
            _qwan
            qwan.fish
            qwan.ps1
            qwan-studio.bash
            _qwan-studio
            qwan-studio.fish
            qwan-studio.ps1
      completions/                      # fallback/user-level completion copies
      install.json.lock                 # transient lockfile during mutations
```

On Windows tier 2 (`install.ps1`), the `current` symlink is replaced by a
`current.txt` file containing the active version directory name, because
unprivileged Windows symlinks require Developer Mode. `qwan-studio.ps1` reads
`current.txt` when `current` is not a symlink.

### 2.1 Immutability

`<prefix>/share/qwan/versions/<version>/` is immutable after activation. The
installer never edits files in place across versions. Runtime writes go only
to state/config locations below. This allows concurrent readers of the old
version during an atomic upgrade.

### 2.2 Permissions

| Path | Mode | Notes |
|---|---|---|
| `<prefix>/bin` | `0755` | directory |
| `<prefix>/bin/qwan` | `0755` | executable shim (primary CLI) |
| `<prefix>/bin/qwan-studio` | `0755` | executable shim (Studio TUI) |
| `<prefix>/share/qwan` | `0755` | directory |
| `versions/<v>` and children | dirs `0755`, files `0644` | shim/completions executable bits preserved |
| `install.json` | `0644` | contains no secrets |
| runtime state dir | `0700` | per-user, private |

If the installer is run as root with default `/usr/local`, files are owned by
root; per-user state remains under the invoking user's home because the
installer records the original `$HOME`/`SUDO_USER` home for rc-file edits and
state paths. Root installs MUST NOT create root-owned files under a user's
home except the requested rc-file PATH block (which is owned by that user when
`chown` is available and running as root).

## 3. Per-user XDG / platform directories

### 3.1 Linux, macOS, WSL

| Purpose | Path | Override |
|---|---|---|
| Config (user) | `${XDG_CONFIG_HOME:-$HOME/.config}/qwan/studio.toml` | `QWAN_CONFIG` |
| Config (system, optional) | `/etc/qwan/qwan.conf` | `QWAN_SYSTEM_CONFIG` |
| Data (user) | `${XDG_DATA_HOME:-$HOME/.local/share}/qwan/` | `QWAN_DATA_DIR` |
| State (user) | `${XDG_STATE_HOME:-$HOME/.local/state}/qwan/` | `QWAN_STATE_DIR` |
| Cache (user) | `${XDG_CACHE_HOME:-$HOME/.cache}/qwan/` | `QWAN_CACHE_DIR` |
| Completions fallback | `${XDG_DATA_HOME:-$HOME/.local/share}/qwan/completions/` | `QWAN_COMPLETIONS_DIR` |
| Logs | `${XDG_STATE_HOME:-$HOME/.local/state}/qwan/logs/` | — |
| Sessions | `${XDG_STATE_HOME:-$HOME/.local/state}/qwan/studio/` | `QWAN_STUDIO_STATE_DIR` |

On macOS, XDG variables are honored when set; otherwise the same `~/.local`
layout is used for consistency with the Python CLI (the installer does not
write to `~/Library` for core state, though it MAY look there for legacy
imports in future versions). macOS uses POSIX paths and the same `bin` /
`share/qwan` prefix tree.

### 3.2 Windows tier 2

| Purpose | Path |
|---|---|
| Install root default | `%LOCALAPPDATA%\Programs\qwan` |
| Shims | `%LOCALAPPDATA%\Programs\qwan\bin\qwan.cmd`/`.ps1` and `qwan-studio.cmd`/`.ps1` |
| Payload | `%LOCALAPPDATA%\Programs\qwan\share\qwan\versions\<v>` |
| State | `%LOCALAPPDATA%\qwan\state` |
| Data | `%LOCALAPPDATA%\qwan\data` |
| Config | `%APPDATA%\qwan\studio.toml` |

## 4. State file `install.json`

Written atomically via `install.json.tmp` + rename, mode `0644`. Schema:

```json
{
  "schema_version": 1,
  "installer_version": "1.0.0",
  "prefix": "/home/user/.local",
  "version": "2.0.0",
  "os": "linux",
  "arch": "amd64",
  "libc": "glibc",
  "artifact": "qwan-studio-2.0.0-linux-amd64.tar.gz",
  "sha256": "<64 lowercase hex>",
  "signature": {"present": true, "verified": true, "fingerprint": "<hex>"},
  "installed_at": "2026-01-01T00:00:00Z",
  "updated_at": "2026-01-01T00:00:00Z",
  "shims": {
    "qwan": "/home/user/.local/bin/qwan",
    "qwan-studio": "/home/user/.local/bin/qwan-studio"
  },
  "path_edits": [
    {"file": "/home/user/.bashrc", "marker": "qwan-studio", "added": true}
  ],
  "completions": [
    {"shell": "bash", "file": "/home/user/.local/share/qwan/completions/qwan-studio.bash"}
  ],
  "managed_files": ["bin/qwan", "bin/qwan-studio", "share/qwan/current", "share/qwan/versions/2.0.0"]
}
```

`path_edits` records every rc file touched so uninstall can remove only QWAN
blocks without scanning unrelated user configuration. Entries removed by the
user after install are ignored on uninstall (no error).

## 5. Ownership boundaries

**Installer owns and may remove on uninstall:**

- `<prefix>/bin/qwan` and `<prefix>/bin/qwan-studio` (only if each matches
  the QWAN shim marker or `install.json` records it as managed);
- `<prefix>/share/qwan/versions/<installed versions>`;
- `<prefix>/share/qwan/current` (or `current.txt`);
- `<prefix>/share/qwan/install.json`;
- marked PATH blocks in rc files listed in `install.json`;
- completion files in the QWAN completion directories and shell-completion
  directories created by the installer.

**Installer never removes:**

- user projects, models, datasets, `.qwan` project state;
- user config files unless `--purge-config` is explicitly passed;
- state directories unless `--uninstall` is run without `--keep-state` (state
  is runtime data, removed by default during uninstall, preserved with
  `--keep-state`);
- unrelated files in `<prefix>/bin` or system completion directories.

## 6. Runtime fallback when `install.json` is absent

If `qwan` or `qwan-studio` runs from a source checkout
(`cli/scripts/install/shim/`) or an editable install, no `install.json` is
required. The shims locate
`cli/src` relative to itself or via `QWAN_CLI_SRC`, and `--doctor` reports
`install_layout: source`. A deleted or corrupt `install.json` in an installed
tree is reported as a warning; the shim still resolves `current -> versions/*`
so `--update`/`--admin` can repair the installation.
