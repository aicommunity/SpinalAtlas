<# One case per clean Windows VM. Default Verify only checks the candidate files and writes evidence. #>
param(
    [Parameter(Mandatory)][string]$Bundle,
    [Parameter(Mandatory)][string]$Evidence,
    [ValidateSet('Verify','Prerequisites','Client','Lite','Full','Full-CPU','MissingPart','Upgrade')][string]$Case = 'Verify',
    [ValidateSet('client','cpu','cuda')][string]$Profile = 'client',
    [string]$Old,
    [ValidatePattern('^[0-9a-f]{40}$')][string]$ExpectedCommit,
    [ValidatePattern('^[0-9a-f]{64}$')][string]$ExpectedReportSha256
)
$ErrorActionPreference = 'Stop'
$Bundle = (Resolve-Path -LiteralPath $Bundle).Path
$Evidence = [IO.Path]::GetFullPath($Evidence)
if ($Evidence.StartsWith($Bundle.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'Keep evidence outside the candidate.' }
if ($Case -eq 'Client' -and $Profile -ne 'client') { throw 'Client installer has no compute profiles.' }
if ($Case -eq 'Full-CPU') {
    if ($PSBoundParameters.ContainsKey('Profile') -and $Profile -ne 'cpu') { throw 'Full CPU only supports the CPU profile.' }
    $Profile = 'cpu'
}
if ($Case -in 'MissingPart','Upgrade' -and $Profile -eq 'client') { throw 'This case requires cpu or cuda.' }
if ($Case -eq 'Upgrade' -and -not $Old) { throw 'Specify -Old with an earlier Full installer.' }
if ($Old) { $Old = (Resolve-Path -LiteralPath $Old).Path }
$dir = Join-Path $Evidence ("$Case-$Profile-" + [guid]::NewGuid().ToString('N').Substring(0,8))
New-Item -ItemType Directory -Path $dir -Force | Out-Null
$record = [ordered]@{
    case = $Case; profile = $Profile; started = [DateTime]::UtcNow.ToString('o')
    os = [Environment]::OSVersion.VersionString; status = 'failed'; files_verified = $false
    steps = @()
}
function Invoke-Check([string]$script, [string[]]$options) {
    $log = Join-Path $dir ($script + '.log')
    # Keep native stderr separate on Windows PowerShell 5.1. A warning is not an exit code.
    $arguments = @('-NoProfile','-File',(Join-Path $PSScriptRoot $script)) + $options
    $quoted = ($arguments | ForEach-Object { '"' + $_ + '"' }) -join ' '
    $proc = Start-Process -FilePath (Join-Path $PSHOME 'powershell.exe') -WindowStyle Hidden -ArgumentList $quoted -PassThru -Wait -RedirectStandardOutput $log -RedirectStandardError "$log.err"
    $rc = $proc.ExitCode
    $record.steps += [ordered]@{ test = $script; exit = $rc; log = $log }
    if ($rc) { throw "$script exited $rc. See $log" }
}
$savedModulePath = $env:PSModulePath
try {
    # A caller hosted in PowerShell Core may have exported incompatible Utility modules.
    # Put the Windows PowerShell modules first for this check and its child processes.
    $env:PSModulePath = (Join-Path $PSHOME 'Modules') + [IO.Path]::PathSeparator + $savedModulePath
    $reportPath = Join-Path $Bundle 'build-report.json'
    $report = Get-Content -LiteralPath $reportPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $record.commit = $report.commit
    $record.version = $report.version
    if ($ExpectedCommit -and $report.commit -ne $ExpectedCommit) { throw 'Unexpected build commit.' }
    if ($report.commit -notmatch '^[a-f0-9]{40}$' -or ($report.variants | Sort-Object) -join ',' -ne 'client,full,full-cpu,lite') {
        throw 'Expected the complete candidate with a full commit ID.'
    }
    $prefix = Join-Path $Bundle ("SpinalAtlasSetup-" + $report.version + "-x64")
    $sums = @(Get-Content -LiteralPath (Join-Path $Bundle 'SHA256SUMS.txt') -Encoding UTF8)
    if ($sums.Count -ne ($report.files.Count + 1)) { throw 'Unexpected checksum list length.' }
    $receipt = (Get-FileHash -LiteralPath $reportPath -Algorithm SHA256).Hash
    if ($ExpectedReportSha256 -and $receipt -ne $ExpectedReportSha256) { throw 'Unexpected build report SHA-256.' }
    if ($sums -notcontains "$receipt  build-report.json") { throw 'Wrong build report checksum.' }
    foreach ($item in $report.files) {
        if ([IO.Path]::GetFileName($item.name) -ne $item.name) { throw 'Invalid filename.' }
        $file = Get-Item -LiteralPath (Join-Path $Bundle $item.name)
        if ($file.Length -ne $item.bytes -or (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash -ne $item.sha256 -or
            $sums -notcontains "$($item.sha256)  $($item.name)") { throw "Invalid file: $($item.name)" }
    }
    $record.files_verified = $true
    $record.report_sha256 = $receipt
    if ($Case -ne 'Verify') {
        $record.connected_adapters = @(Get-NetAdapter -ErrorAction Stop | Where-Object Status -eq 'Up').Count
        if ($Case -in 'Client','Full','Full-CPU','MissingPart','Upgrade' -and $record.connected_adapters -gt 0) {
            throw 'Use an offline VM snapshot with network adapters disconnected.'
        }
    }
    switch ($Case) {
        'Verify' { $record.status = 'files-only' }
        'Prerequisites' {
            $parameters = @('-SetupPath', "$prefix-lite.exe", '-ScratchDirectory', $dir)
            Invoke-Check 'action_policy_smoke.ps1' $parameters
            Invoke-Check 'vcredist_smoke.ps1' $parameters
        }
        'MissingPart' {
            Invoke-Check 'full_offline_smoke.ps1' @('-SetupPath', "$prefix-full.exe", '-FullBundleDirectory', $Bundle, '-ScratchDirectory', $dir, '-Profile', $Profile)
        }
        'Full-CPU' {
            # Test the portable set, with no neighboring Full installer or CUDA parts.
            $cpu = Join-Path $dir 'Full-CPU'
            New-Item -ItemType Directory -Path $cpu | Out-Null
            foreach ($name in $report.offline_files.'full-cpu') {
                if ($report.files.name -notcontains $name) { throw "Unverified Full CPU file: $name" }
                Copy-Item -LiteralPath (Join-Path $Bundle $name) -Destination $cpu
            }
            $setup = Join-Path $cpu ([IO.Path]::GetFileName("$prefix-full-cpu.exe"))
            Invoke-Check 'full_offline_smoke.ps1' @('-SetupPath', $setup, '-FullBundleDirectory', $cpu, '-ScratchDirectory', $dir, '-Profile', $Profile)
        }
        'Upgrade' {
            $record.old_sha256 = (Get-FileHash -LiteralPath $Old -Algorithm SHA256).Hash
            Invoke-Check 'upgrade_smoke.ps1' @('-Old', $Old, '-New', "$prefix-full.exe", '-Scratch', $dir, '-Profile', $Profile, '-Keep')
        }
        default {
            $setup = "$prefix-$($Case.ToLowerInvariant()).exe"
            $parameters = @('-Setup', $setup, '-Scratch', $dir, '-Profile', $Profile, '-EvidenceDirectory', $dir)
            if ($Profile -ne 'client') { $parameters += '-CheckMaps' }
            Invoke-Check 'smoke.ps1' $parameters
        }
    }
    if ($Case -ne 'Verify') { $record.status = 'passed' }
} catch {
    $record.error = $_.Exception.Message
    throw
} finally {
    try {
        $record.finished = [DateTime]::UtcNow.ToString('o')
        $record | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $dir 'case.json') -Encoding UTF8
        Write-Output "Evidence: $dir"
    } finally { $env:PSModulePath = $savedModulePath }
}
