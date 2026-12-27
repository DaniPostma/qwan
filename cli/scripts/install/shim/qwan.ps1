# QWAN_SHIM (managed by qwan installer)
# Global `qwan` launcher for PowerShell: resolves the payload and runs the full CLI.

$ErrorActionPreference = 'Stop'
$shimDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $shimDir) { $shimDir = (Get-Location).Path }

function Test-QwanPayload {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return $false }
    $version = Join-Path (Join-Path $Path 'qwan_cli') 'version.py'
    $main = Join-Path (Join-Path $Path 'qwan_cli') 'main.py'
    return ((Test-Path -LiteralPath $version -PathType Leaf) -and (Test-Path -LiteralPath $main -PathType Leaf))
}

$candidates = @()
if ($env:QWAN_CLI_SRC) { $candidates += $env:QWAN_CLI_SRC }
if ($env:QWAN_HOME) {
    $candidates += (Join-Path (Join-Path $env:QWAN_HOME 'cli') 'src')
    $candidates += (Join-Path (Join-Path (Join-Path $env:QWAN_HOME 'share') 'qwan') 'current/cli/src')
}
$candidates += [IO.Path]::GetFullPath((Join-Path $shimDir '../share/qwan/current/cli/src'))
$candidates += [IO.Path]::GetFullPath((Join-Path $shimDir '../lib/qwan/current/cli/src'))
if ($env:QWAN_PREFIX) {
    $candidates += (Join-Path (Join-Path (Join-Path $env:QWAN_PREFIX 'share') 'qwan') 'current/cli/src')
}
$candidates += [IO.Path]::GetFullPath((Join-Path $shimDir '../../../src'))

$payload = $null
foreach ($candidate in $candidates) {
    if (Test-QwanPayload $candidate) { $payload = $candidate; break }
}
if (-not $payload) {
    [Console]::Error.WriteLine('qwan: error [E_PAYLOAD_NOT_FOUND]: cannot locate QWAN CLI payload')
    [Console]::Error.WriteLine('  hint: reinstall with the QWAN installer, or set QWAN_CLI_SRC to the cli/src directory')
    exit 4
}

function Resolve-QwanPython {
    if ($env:QWAN_STUDIO_PYTHON) { return @($env:QWAN_STUDIO_PYTHON) }
    if ($env:QWAN_PYTHON) { return @($env:QWAN_PYTHON) }
    $venvWin = [IO.Path]::GetFullPath((Join-Path $shimDir '../share/qwan/current/venv/Scripts/python.exe'))
    if (Test-Path -LiteralPath $venvWin -PathType Leaf) { return @($venvWin) }
    $venvPosix = [IO.Path]::GetFullPath((Join-Path $shimDir '../share/qwan/current/venv/bin/python3'))
    if (Test-Path -LiteralPath $venvPosix -PathType Leaf) { return @($venvPosix) }
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) { return @($py.Source, '-3') }
    $python3 = Get-Command python3 -ErrorAction SilentlyContinue
    if ($python3) { return @($python3.Source) }
    $python = Get-Command python -ErrorAction SilentlyContinue
    if ($python) { return @($python.Source) }
    return @()
}

function Invoke-QwanPython {
    param([string[]]$Python, [string[]]$Arguments)
    $exe = $Python[0]
    $all = @()
    if ($Python.Length -gt 1) { $all += $Python[1..($Python.Length - 1)] }
    $all += $Arguments
    & $exe @all
}

$python = @(Resolve-QwanPython)
if ($python.Count -eq 0) {
    [Console]::Error.WriteLine('qwan: error [E_NO_PYTHON]: no Python interpreter found')
    [Console]::Error.WriteLine('  hint: install Python 3.10 or newer, or set QWAN_STUDIO_PYTHON')
    exit 7
}
$env:PYTHONDONTWRITEBYTECODE = '1'
Invoke-QwanPython -Python $python -Arguments @('-c', 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)') | Out-Null
if ($LASTEXITCODE -ne 0) {
    [Console]::Error.WriteLine('qwan: error [E_PYTHON_UNSUPPORTED]: Python 3.10+ is required')
    [Console]::Error.WriteLine('  hint: install Python 3.10 or newer, or set QWAN_STUDIO_PYTHON')
    exit 14
}

$separator = [IO.Path]::PathSeparator
$vendor = [IO.Path]::GetFullPath((Join-Path $payload '../vendor'))
$paths = @($payload)
if (Test-Path -LiteralPath $vendor -PathType Container) { $paths += $vendor }
if ($env:PYTHONPATH) { $paths += $env:PYTHONPATH }
$env:PYTHONPATH = $paths -join $separator

Invoke-QwanPython -Python $python -Arguments (@('-m', 'qwan_cli') + $args)
$code = $LASTEXITCODE
if ($null -eq $code) { $code = 0 }
exit $code
