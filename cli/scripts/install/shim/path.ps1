# QWAN PATH integration helper for PowerShell.
# Marker block: # >>> qwan-studio >>> ... # <<< qwan-studio <<<
# Usage:
#   . ./path.ps1                      # defines qwan_studio_path_init
#   ./path.ps1 -Install               # update $PROFILE with marked PATH block
#   ./path.ps1 -Remove | -Check | -Print | -DryRun
param(
    [switch]$Install,
    [switch]$Remove,
    [switch]$Check,
    [switch]$Print,
    [switch]$DryRun,
    [string]$ShellName = 'powershell',
    [string]$RcFile = '',
    [string]$Prefix = '',
    [string]$Bin = ''
)

$QwanPathStart = '# >>> qwan-studio >>>'
$QwanPathEnd = '# <<< qwan-studio <<<'

function qwan_studio_path_init {
    param([string]$PathPrefix = '')
    if (-not $PathPrefix) {
        if ($env:QWAN_PREFIX) { $PathPrefix = $env:QWAN_PREFIX } else { $PathPrefix = Join-Path $HOME '.local' }
    }
    $bin = $PathPrefix
    if (-not $bin.EndsWith('/bin') -and -not $bin.EndsWith('\bin')) { $bin = Join-Path $bin 'bin' }
    if (-not $env:Path) { $env:Path = $bin }
    elseif ((($env:Path -split [IO.Path]::PathSeparator) -notcontains $bin)) {
        $env:Path = "$bin$([IO.Path]::PathSeparator)$env:Path"
    }
}

function Get-QwanPathBlock {
    param([string]$BinPath)
    return @(
        $QwanPathStart,
        "`$qwanBin = '$BinPath'",
        'if ((Test-Path -LiteralPath $qwanBin) -and (($env:Path -split [IO.Path]::PathSeparator) -notcontains $qwanBin)) {',
        '    $env:Path = "$qwanBin$([IO.Path]::PathSeparator)$env:Path"',
        '}',
        $QwanPathEnd
    ) -join "`n"
}

if (-not $Prefix) {
    if ($env:QWAN_PREFIX) { $Prefix = $env:QWAN_PREFIX } else { $Prefix = Join-Path $HOME '.local' }
}
if (-not $Bin) {
    if ($Prefix.EndsWith('/bin') -or $Prefix.EndsWith('\bin')) { $Bin = $Prefix } else { $Bin = Join-Path $Prefix 'bin' }
}
if (-not $RcFile) {
    if ($env:XDG_CONFIG_HOME) { $configHome = $env:XDG_CONFIG_HOME } else { $configHome = Join-Path $HOME '.config' }
    if ($ShellName -in @('powershell', 'pwsh', 'ps1')) {
        $RcFile = Join-Path (Join-Path $configHome 'powershell') 'profile.ps1'
    } elseif ($ShellName -eq 'fish') {
        $RcFile = Join-Path (Join-Path $configHome 'fish') 'config.fish'
    } else {
        $RcFile = Join-Path $HOME '.bashrc'
    }
}

$block = Get-QwanPathBlock -BinPath $Bin

function Update-QwanRc {
    param([string]$File, [string]$Block, [switch]$RemoveBlock)
    if ($RemoveBlock) {
        if (-not (Test-Path -LiteralPath $File)) { Write-Output "no PATH block in $File"; return }
        $lines = Get-Content -LiteralPath $File
        if ($lines -notcontains $QwanPathStart) { Write-Output "no PATH block in $File"; return }
        if ($DryRun) { Write-Output "would remove PATH block from $File"; return }
        $out = New-Object System.Collections.Generic.List[string]
        $skip = $false
        foreach ($line in $lines) {
            if ($line -eq $QwanPathStart) { $skip = $true; if ($out.Count -gt 0 -and $out[$out.Count - 1] -eq '') { $out.RemoveAt($out.Count - 1) }; continue }
            if ($skip) { if ($line -eq $QwanPathEnd) { $skip = $false }; continue }
            $out.Add($line)
        }
        Set-Content -LiteralPath $File -Value $out -Encoding utf8
        Write-Output "removed PATH block from $File"
        return
    }
    if ($DryRun) { Write-Output "would update PATH block in $File"; return }
    $dir = Split-Path -Parent $File
    if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    if (-not (Test-Path -LiteralPath $File)) {
        Set-Content -LiteralPath $File -Value $Block -Encoding utf8
        Write-Output "created PATH block in $File"
        return
    }
    $lines = @(Get-Content -LiteralPath $File)
    if ($lines -notcontains $QwanPathStart) {
        $newLines = @()
        if ($lines.Count -gt 0) { $newLines += $lines; $newLines += '' }
        $newLines += $Block
        Set-Content -LiteralPath $File -Value $newLines -Encoding utf8
        Write-Output "updated PATH block in $File"
        return
    }
    $out = New-Object System.Collections.Generic.List[string]
    $skip = $false
    $done = $false
    foreach ($line in $lines) {
        if ($line -eq $QwanPathStart) {
            $skip = $true
            if (-not $done) { $out.Add($Block); $done = $true }
            continue
        }
        if ($skip) { if ($line -eq $QwanPathEnd) { $skip = $false }; continue }
        $out.Add($line)
    }
    Set-Content -LiteralPath $File -Value $out -Encoding utf8
    Write-Output "updated PATH block in $File"
}

if ($Print) {
    Write-Output $Block
} elseif ($Check) {
    if ((Test-Path -LiteralPath $RcFile) -and (@(Get-Content -LiteralPath $RcFile) -contains $QwanPathStart)) {
        Write-Output "PATH block present in $RcFile"
        exit 0
    }
    Write-Output "PATH block missing from $RcFile"
    exit 1
} elseif ($Remove) {
    Update-QwanRc -File $RcFile -Block $Block -RemoveBlock
} elseif ($Install) {
    Update-QwanRc -File $RcFile -Block $Block
}
