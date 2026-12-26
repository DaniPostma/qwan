"""Built-in component registry for the QWAN installer.

Seven component families are registered:

``runtime``, ``cli``, ``studio``, ``completions``, ``docs``,
``sample-models`` and ``native-tools``.

Artifacts are described declaratively.  A component can be satisfied from a
source tree, a local archive, a mirrored URL base (explicitly configured by the
operator) or generated files such as shell completions and launchers.  No
component references or downloads an external model or inference service.
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

from .models import ArtifactSpec, Component, Dependency, InstallError


class RegistryError(InstallError):
    code = "install.registry-invalid"


class UnknownComponentError(RegistryError):
    code = "install.unknown-component"


class ComponentRegistry:
    """Ordered component registry with validation helpers."""

    def __init__(self, components: Optional[Iterable[Component]] = None) -> None:
        self._components: Dict[str, Component] = {}
        if components:
            for component in components:
                self.register(component)

    def register(self, component: Component, *, replace: bool = False) -> Component:
        if not component.name or any(ch.isspace() for ch in component.name):
            raise RegistryError(f"invalid component name: {component.name!r}")
        if not component.version:
            raise RegistryError(f"component {component.name!r} has no version")
        if component.name in self._components and not replace:
            raise RegistryError(
                f"component {component.name!r} is already registered",
                code="install.duplicate-component",
            )
        seen_artifacts = set()
        for artifact in component.artifacts:
            if artifact.name in seen_artifacts:
                raise RegistryError(
                    f"component {component.name!r} has duplicate artifact {artifact.name!r}",
                    component=component.name,
                )
            seen_artifacts.add(artifact.name)
            if artifact.kind not in {"file", "tree", "archive", "generated"}:
                raise RegistryError(
                    f"component {component.name!r} artifact {artifact.name!r} has unknown kind {artifact.kind!r}",
                    component=component.name,
                )
            if artifact.kind == "generated" and artifact.generated_content is None:
                raise RegistryError(
                    f"generated artifact {component.name}:{artifact.name} has no content",
                    component=component.name,
                )
        self._components[component.name] = component
        return component

    def unregister(self, name: str) -> Optional[Component]:
        return self._components.pop(name, None)

    def get(self, name: str) -> Component:
        try:
            return self._components[name]
        except KeyError as exc:
            known = ", ".join(self._components) or "(none)"
            raise UnknownComponentError(
                f"unknown component {name!r}; available: {known}",
                component=name,
            ) from exc

    def lookup(self, name: str) -> Optional[Component]:
        return self._components.get(name)

    def __contains__(self, name: object) -> bool:
        return name in self._components

    def __getitem__(self, name: str) -> Component:
        return self.get(name)

    def __iter__(self):
        return iter(self._components.values())

    def __len__(self) -> int:
        return len(self._components)

    def names(self) -> List[str]:
        return list(self._components)

    def all(self) -> List[Component]:
        return list(self._components.values())

    def default_names(self) -> List[str]:
        return [name for name, comp in self._components.items() if comp.default_selected]

    def for_platform(self, platform_system: str, platform_key: str = "") -> List[Component]:
        return [
            comp
            for comp in self._components.values()
            if comp.supports_platform(platform_system, platform_key)
        ]

    def validate(self) -> List[str]:
        """Return a list of registry consistency problems (empty when valid)."""
        problems: List[str] = []
        for component in self._components.values():
            for dep in component.depends_on:
                target = self._components.get(dep.target)
                if target is None:
                    if dep.optional:
                        continue
                    problems.append(
                        f"{component.name}: dependency {dep.target!r} is not registered"
                    )
                elif dep.target == component.name:
                    problems.append(f"{component.name}: depends on itself")
            for conflict in component.conflicts:
                if conflict == component.name:
                    problems.append(f"{component.name}: conflicts with itself")
        # Cycle detection over required dependencies.
        visiting: List[str] = []
        visited = set()

        def walk(name: str) -> None:
            if name in visited:
                return
            if name in visiting:
                cycle = " -> ".join(visiting[visiting.index(name):] + [name])
                problems.append(f"dependency cycle: {cycle}")
                return
            visiting.append(name)
            component = self._components.get(name)
            if component is not None:
                for dep in component.depends_on:
                    if not dep.optional and dep.target in self._components:
                        walk(dep.target)
            visiting.pop()
            visited.add(name)

        for name in self._components:
            walk(name)
        return problems

    def to_dict(self) -> Dict[str, object]:
        return {
            "components": [component.to_dict() for component in self._components.values()],
            "defaults": self.default_names(),
        }


# ---------------------------------------------------------------------------
# Generated artifact templates
# ---------------------------------------------------------------------------

_POSIX_LAUNCHER = """#!{python}
\"\"\"Generated QWAN CLI launcher installed by `qwan install --apply`.\"\"\"
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_CLI_SRC = _HERE.parent / "lib" / "qwan" / "cli" / "src"
if str(_CLI_SRC) not in sys.path:
    sys.path.insert(0, str(_CLI_SRC))

try:
    from qwan_cli.main import main
except ImportError as exc:
    sys.stderr.write(
        "qwan launcher could not import qwan_cli from %s: %s\\n" % (_CLI_SRC, exc)
    )
    raise SystemExit(2)

if __name__ == "__main__":
    raise SystemExit(main())
"""

_WINDOWS_LAUNCHER = """@echo off
setlocal
set "QWAN_CLI_SRC={cli_src}"
"{python}" -c "import sys; sys.path.insert(0, r'%QWAN_CLI_SRC%'); from qwan_cli.main import main; raise SystemExit(main())" %*
exit /b %ERRORLEVEL%
"""

_BASH_COMPLETION = """# bash completion for the qwan CLI
_qwan_complete() {
    local cur prev words cword
    COMPREPLY=()
    cur="${COMP_WORDS[COMP_CWORD]}"
    prev="${COMP_WORDS[COMP_CWORD-1]}"
    local commands="init compile train chat inspect doctor install update serve bench config models pack studio version help"
    local install_components="runtime cli studio completions docs sample-models native-tools"
    if [[ ${COMP_CWORD} -eq 1 ]]; then
        COMPREPLY=( $(compgen -W "${commands}" -- "${cur}") )
        return 0
    fi
    case "${prev}" in
        install)
            COMPREPLY=( $(compgen -W "${install_components}" -- "${cur}") )
            return 0
            ;;
        help)
            COMPREPLY=( $(compgen -W "${commands}" -- "${cur}") )
            return 0
            ;;
    esac
    return 0
}
complete -F _qwan_complete qwan
"""

_ZSH_COMPLETION = """#compdef qwan
# zsh completion for the qwan CLI
_qwan() {
    local -a commands components
    commands=(
        'init:initialize a workspace'
        'compile:compile a declarative model specification'
        'train:train a self-based model'
        'chat:chat with a local model bank'
        'inspect:inspect tensors and model metadata'
        'doctor:check the local environment'
        'install:install or verify QWAN components'
        'update:update installed components'
        'serve:serve a local model bank'
        'bench:run local benchmarks'
        'config:manage configuration'
        'models:manage local model banks'
        'pack:package artifacts'
        'studio:open the local studio'
        'version:show version information'
        'help:show help'
    )
    components=(runtime cli studio completions docs sample-models native-tools)
    if (( CURRENT == 2 )); then
        _describe 'command' commands
        return
    fi
    case "${words[2]}" in
        install)
            _describe 'component' components
            ;;
        help)
            _describe 'command' commands
            ;;
    esac
}
compdef _qwan qwan
"""

_FISH_COMPLETION = """# fish completion for the qwan CLI
set -l __qwan_commands init compile train chat inspect doctor install update serve bench config models pack studio version help
set -l __qwan_components runtime cli studio completions docs sample-models native-tools

complete -c qwan -f
complete -c qwan -n "not __fish_seen_subcommand_from $__qwan_commands" -a "$__qwan_commands"
complete -c qwan -n "__fish_seen_subcommand_from install" -a "$__qwan_components"
complete -c qwan -n "__fish_seen_subcommand_from help" -a "$__qwan_commands"
"""

_POWERSHELL_COMPLETION = """# PowerShell completion for the qwan CLI
Register-ArgumentCompleter -Native -CommandName qwan -ScriptBlock {
    param($wordToComplete, $commandAst, $cursorPosition)
    $commands = @('init','compile','train','chat','inspect','doctor','install','update','serve','bench','config','models','pack','studio','version','help')
    $components = @('runtime','cli','studio','completions','docs','sample-models','native-tools')
    $elements = $commandAst.CommandElements
    if ($elements.Count -ge 3 -and ($elements[1].Value -eq 'install' -or $elements[1].Value -eq 'update')) {
        $components | Where-Object { $_ -like "$wordToComplete*" } | ForEach-Object {
            [System.Management.Automation.CompletionResult]::new($_, $_, 'ParameterValue', $_)
        }
    } else {
        $commands | Where-Object { $_ -like "$wordToComplete*" } | ForEach-Object {
            [System.Management.Automation.CompletionResult]::new($_, $_, 'ParameterValue', $_)
        }
    }
}
"""

_SAMPLE_MODELS_README = """# QWAN sample models

Sample banks installed by the `sample-models` component are self-contained
qbin v2 files produced by this repository's compiler or training loop.  They
are optional examples for local inspection and testing; no external weights or
hosted services are used.

List installed sample banks with `qwan models list` and inspect one with
`qwan inspect model <path>`.
"""


def build_builtin_components(version: str = "2.0.0") -> List[Component]:
    """Return fresh built-in component definitions for ``version``."""
    runtime = Component(
        name="runtime",
        title="QWAN runtime library",
        version=version,
        description="qbin v2 runtime static library and public include/qbin headers.",
        category="core",
        depends_on=(),
        artifacts=(
            ArtifactSpec(
                name="runtime-library",
                kind="file",
                destination="lib/libqwan.a",
                candidates=("build/libqwan.a", "lib/libqwan.a", "libqwan.a"),
                media_type="application/x-archive",
                description="Static runtime library (libqwan.a).",
            ),
            ArtifactSpec(
                name="runtime-headers",
                kind="tree",
                destination="include/qbin",
                candidates=("include/qbin",),
                description="Public qbin v2 and runtime headers.",
            ),
        ),
        tags=("core", "library", "required-by-cli"),
        post_install_hint="Compile against $PREFIX/include/qbin and $PREFIX/lib/libqwan.a.",
    )

    native_tools = Component(
        name="native-tools",
        title="Native compiler and runner",
        version=version,
        description="qwan-compile and qwan-run native executables built from this repository.",
        category="toolchain",
        depends_on=(Dependency("runtime", ">=2.0.0"),),
        artifacts=(
            ArtifactSpec(
                name="qwan-compile",
                kind="file",
                destination="bin/qwan-compile{exe}",
                candidates=(
                    "build/qwan-compile{exe}",
                    "build/qwan-compile",
                    "bin/qwan-compile{exe}",
                ),
                executable=True,
                mode=0o755,
                description="Declarative model compiler binary.",
            ),
            ArtifactSpec(
                name="qwan-run",
                kind="file",
                destination="bin/qwan-run{exe}",
                candidates=(
                    "build/qwan-run{exe}",
                    "build/qwan-run",
                    "bin/qwan-run{exe}",
                ),
                executable=True,
                mode=0o755,
                description="Local qbin v2 runtime/bridge executable.",
            ),
        ),
        tags=("toolchain", "native"),
        post_install_hint="Add $PREFIX/bin to PATH to invoke qwan-run and qwan-compile directly.",
    )

    cli = Component(
        name="cli",
        title="qwan command-line interface",
        version=version,
        description="Python CLI package and launcher script for the qwan command.",
        category="cli",
        depends_on=(
            Dependency("runtime", ">=2.0.0"),
            Dependency("native-tools", ">=2.0.0", optional=True),
        ),
        artifacts=(
            ArtifactSpec(
                name="cli-sources",
                kind="tree",
                destination="lib/qwan/cli/src",
                candidates=("cli/src",),
                exclude=(
                    "__pycache__",
                    "*.pyc",
                    "*.pyo",
                    ".qwan",
                    ".pytest_cache",
                    ".mypy_cache",
                    ".ruff_cache",
                ),
                media_type="text/x-python",
                description="Python CLI source package.",
            ),
            ArtifactSpec(
                name="qwan-launcher",
                kind="generated",
                destination="bin/qwan",
                generated_content=_POSIX_LAUNCHER,
                executable=True,
                mode=0o755,
                platforms=("posix",),
                description="POSIX launcher for the qwan CLI.",
            ),
            ArtifactSpec(
                name="qwan-launcher-cmd",
                kind="generated",
                destination="bin/qwan.cmd",
                generated_content=_WINDOWS_LAUNCHER,
                mode=0o644,
                platforms=("windows",),
                description="Windows command launcher for the qwan CLI.",
            ),
        ),
        tags=("cli", "python"),
        post_install_hint="Add $PREFIX/bin to PATH and run `qwan --help`.",
    )

    studio = Component(
        name="studio",
        title="QWAN studio assets",
        version=version,
        description="Static browser studio shell, graph, inspector and training views.",
        category="studio",
        depends_on=(Dependency("cli", ">=2.0.0"),),
        artifacts=(
            ArtifactSpec(
                name="studio-assets",
                kind="tree",
                destination="share/qwan/studio",
                candidates=("studio",),
                exclude=("node_modules", ".cache", ".vite", "__pycache__"),
                media_type="text/html",
                description="Studio HTML/TypeScript sources and assets.",
            ),
        ),
        tags=("studio", "ui"),
        post_install_hint="Run `qwan studio` to open the local studio.",
    )

    completions = Component(
        name="completions",
        title="Shell completions",
        version=version,
        description="Completion definitions for bash, zsh, fish and PowerShell.",
        category="shell",
        depends_on=(Dependency("cli", ">=2.0.0"),),
        artifacts=(
            ArtifactSpec(
                name="completion-bash",
                kind="generated",
                destination="share/bash-completion/completions/qwan",
                generated_content=_BASH_COMPLETION,
                mode=0o644,
                media_type="text/x-shellscript",
                description="bash completion for qwan.",
            ),
            ArtifactSpec(
                name="completion-zsh",
                kind="generated",
                destination="share/zsh/site-functions/_qwan",
                generated_content=_ZSH_COMPLETION,
                mode=0o644,
                media_type="text/x-shellscript",
                description="zsh completion for qwan.",
            ),
            ArtifactSpec(
                name="completion-fish",
                kind="generated",
                destination="share/fish/vendor_completions.d/qwan.fish",
                generated_content=_FISH_COMPLETION,
                mode=0o644,
                media_type="text/x-shellscript",
                description="fish completion for qwan.",
            ),
            ArtifactSpec(
                name="completion-powershell",
                kind="generated",
                destination="share/powershell/completions/qwan.ps1",
                generated_content=_POWERSHELL_COMPLETION,
                mode=0o644,
                media_type="text/plain",
                description="PowerShell completion for qwan.",
            ),
        ),
        tags=("shell", "completions"),
        post_install_hint="Source or copy the completion file for your shell from $PREFIX/share.",
    )

    docs = Component(
        name="docs",
        title="Product documentation",
        version=version,
        description="Architecture, dependency, structure and CLI documentation.",
        category="docs",
        depends_on=(),
        artifacts=(
            ArtifactSpec(
                name="documentation",
                kind="tree",
                destination="share/qwan/docs",
                candidates=("docs",),
                exclude=("swarm", "assets/cache", "__pycache__"),
                media_type="text/markdown",
                description="Documentation tree installed for offline reading.",
            ),
            ArtifactSpec(
                name="readme",
                kind="file",
                destination="share/qwan/docs/README.md",
                candidates=("README.md",),
                optional=True,
                media_type="text/markdown",
                description="Top-level README (optional).",
            ),
        ),
        tags=("docs",),
        post_install_hint="Read installed documentation under $PREFIX/share/qwan/docs.",
    )

    sample_models = Component(
        name="sample-models",
        title="Self-based sample model banks",
        version=version,
        description="Optional local qbin v2 example banks and usage notes.",
        category="samples",
        depends_on=(Dependency("runtime", ">=2.0.0"),),
        artifacts=(
            ArtifactSpec(
                name="sample-model-banks",
                kind="tree",
                destination="share/qwan/sample-models",
                candidates=(
                    "examples/sample-models",
                    "models/sample-models",
                    "examples/models",
                    "sample-models",
                ),
                exclude=("*.gitkeep", "__pycache__"),
                optional=True,
                media_type="application/octet-stream",
                description="Local sample qbin v2 banks (optional).",
            ),
            ArtifactSpec(
                name="sample-models-readme",
                kind="generated",
                destination="share/qwan/sample-models/README.md",
                generated_content=_SAMPLE_MODELS_README,
                mode=0o644,
                media_type="text/markdown",
                description="Usage notes for installed sample banks.",
            ),
        ),
        tags=("samples", "qbin"),
        post_install_hint="Find sample banks under $PREFIX/share/qwan/sample-models.",
    )

    return [runtime, cli, studio, completions, docs, sample_models, native_tools]


def build_registry(version: str = "2.0.0", *, include_builtins: bool = True) -> ComponentRegistry:
    registry = ComponentRegistry()
    if include_builtins:
        for component in build_builtin_components(version):
            registry.register(component)
    return registry


DEFAULT_REGISTRY_VERSION = "2.0.0"
