# Windows PowerShell 5.1. Use a disposable folder and an offline Full CPU setup.
param(
    [Parameter(Mandatory=$true)][string]$SetupPath,
    [Parameter(Mandatory=$true)][string]$ScratchDirectory
)
$ErrorActionPreference = 'Stop'
$SetupPath = (Resolve-Path -LiteralPath $SetupPath).Path
if ($SetupPath -notlike '*-full-cpu.exe') { throw 'Expected the offline Full CPU installer.' }
$root = Join-Path ([IO.Path]::GetFullPath($ScratchDirectory)) ('recovery ' + [guid]::NewGuid().ToString('N'))
$program = Join-Path $root 'Program'
$data = Join-Path $root 'Data'
$env:SPINALATLAS_CONFIG = Join-Path $root 'Config'
$env:TEMP = $env:TMP = Join-Path $root 'Host-Temp'
[IO.Directory]::CreateDirectory($env:TEMP) | Out-Null
[IO.Directory]::CreateDirectory($data) | Out-Null
[IO.File]::WriteAllText((Join-Path $data 'keep.txt'), 'research')

function Start-IsolatedSetup([string]$arguments) {
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = $SetupPath
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.WorkingDirectory = $root
    $info.Arguments = '/quiet /noarp /desktop=0 "/dir=' + $program + '" "/user=' + $data +
        '" "/startmenu=' + (Join-Path $root 'Menu') + '" ' + $arguments
    return [Diagnostics.Process]::Start($info)
}
function Invoke-CleanupCheck([int]$expected) {
    $proc = Start-IsolatedSetup '/action=cleanup /log=cleanup.log'
    if (-not $proc.WaitForExit(30000)) { $proc.Kill(); throw 'cleanup timeout' }
    if ($proc.ExitCode -ne $expected) { throw "cleanup expected $expected got $($proc.ExitCode), see $root" }
}
function Assert-Missing([string]$path) {
    if (Test-Path -LiteralPath $path) { throw "Unexpected leftover: $path" }
}
# Interrupt a real acquisition, before any prerequisites, shortcuts or activation.
$setup = Start-IsolatedSetup '/log=interrupted.log'
try {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    do {
        if ($setup.HasExited -or $timer.Elapsed.TotalSeconds -gt 90) { throw "No preflight activity in $root" }
        Start-Sleep -Milliseconds 50
        $cache = @(Get-ChildItem -LiteralPath $program -Filter '.sa-*' -Directory -Force -ErrorAction SilentlyContinue)
    } until ($cache.Count -eq 1 -and (Test-Path -LiteralPath (Join-Path $cache[0].FullName 'cache')))
    if (@(Get-ChildItem -LiteralPath $program -Filter '.spinalatlas-setup-*' -File -Force).Count -ne 1) {
        throw 'Preflight started without a recovery marker.'
    }
} finally {
    if (-not $setup.HasExited) { $setup.Kill(); $setup.WaitForExit(10000) | Out-Null }
}
Invoke-CleanupCheck 0
Assert-Missing $program
Invoke-CleanupCheck 0
Assert-Missing $program

# An interrupted upgrade must preserve the previous runtime, docs and unrelated files.
$id = '20261229T100000-0123abcd'
$active = '20261228T120000-aabbccdd'
$runtime = Join-Path $program "r\$active"
$docs = Join-Path $program "docs\$active"
$work = Join-Path $program ".sa-$id"
$marker = Join-Path $program ".spinalatlas-setup-$id"
foreach ($path in @($runtime, $docs, $work, "$program\r\$id", "$program\.docs-$id", "$program\docs\$id")) {
    [IO.Directory]::CreateDirectory($path) | Out-Null
    [IO.File]::WriteAllText((Join-Path $path 'sentinel'), 'preserve')
}
$record = Join-Path $program 'install.json'
[IO.File]::WriteAllText($record, (@{ product_version='test'; program_dir=$program; active_runtime=$active;
    runtime_dir=$runtime; docs_dir=$docs; python_exe=(Join-Path $runtime 'python.exe') } | ConvertTo-Json))
$before = (Get-FileHash -LiteralPath $record).Hash
[IO.File]::WriteAllText($marker, '')
[IO.File]::WriteAllText("$program\.spinalatlas-setup-$active", '')
[IO.File]::WriteAllText("$program\foreign.txt", 'preserve')
$handle = [IO.File]::Open("$work\sentinel", 'Open', 'Read', 'None')
try { Invoke-CleanupCheck 1 } finally { $handle.Dispose() }
if (-not (Test-Path -LiteralPath $marker)) { throw 'Cleanup lost the locked attempt marker.' }
Invoke-CleanupCheck 0
Invoke-CleanupCheck 0
foreach ($path in @($work, $marker, "$program\r\$id", "$program\.docs-$id", "$program\docs\$id")) { Assert-Missing $path }
if ((Get-FileHash -LiteralPath $record).Hash -ne $before) { throw 'Changed active install.json' }
foreach ($path in @("$runtime\sentinel", "$docs\sentinel", "$program\foreign.txt")) {
    if ([IO.File]::ReadAllText($path) -ne 'preserve') { throw "Damaged $path" }
}
$legacy = "$program\r\$id"
[IO.Directory]::CreateDirectory("$legacy\.payload") | Out-Null
[IO.Directory]::CreateDirectory("$legacy\wheelhouse") | Out-Null
[IO.File]::WriteAllText("$legacy\wheelhouse\file.whl", 'partial')
Invoke-CleanupCheck 0
Assert-Missing $legacy
if ([IO.File]::ReadAllText((Join-Path $data 'keep.txt')) -ne 'research') { throw 'Changed research files' }
if (@(Get-ChildItem -LiteralPath $env:TEMP -Force -Filter 'spinalatlas*').Count) { throw 'Host TEMP contains setup files.' }
# Check legacy cache and abandoned process folders in this process only.
# Do not pass /legacycache to a child that could see the real user's cache.
$assembly = [Reflection.Assembly]::LoadFile($SetupPath)
$attempt = $assembly.GetType('SpinalAtlas.Setup.InstallAttempt')
$cache = Join-Path $root 'old-cache'
$attempt.GetField('LegacyCache').SetValue($null, $cache)
if ($attempt.GetField('LegacyCache').GetValue($null) -ne $cache) { throw 'Expected an isolated cache' }
$bucket = Join-Path $cache ('ab\ab' + ('7' * 62))
$old = Join-Path $env:TEMP 'spinalatlas-setup-2147483647'
$other = Join-Path $env:TEMP 'spinalatlas-setup-2147483646'
$live = Join-Path $env:TEMP "spinalatlas-setup-$PID"
foreach ($path in @($bucket,$old,$other,$live)) { [IO.Directory]::CreateDirectory($path) | Out-Null }
[IO.File]::WriteAllText("$bucket\broken.whl.part", 'incomplete')
[IO.File]::WriteAllText("$old\probe.py", 'test')
[IO.File]::WriteAllText("$old\install.log", 'test')
[IO.File]::WriteAllText("$other\foreign.txt", 'preserve')
[IO.File]::WriteAllText("$live\probe.py", 'preserve')
$attempt.GetMethod('CleanLegacyCache').Invoke($null, [object[]]@([Threading.CancellationToken]::None))
Assert-Missing $cache
Assert-Missing $old
if (-not (Test-Path -LiteralPath "$live\probe.py") -or -not (Test-Path -LiteralPath "$other\foreign.txt")) {
    throw 'Legacy cleanup removed active or unrelated files'
}
Write-Output "PASS: interrupted preflight, locked file, repeat cleanup, active runtime and data, legacy attempt and cache. Evidence: $root"
