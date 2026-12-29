param(
    [Parameter(Mandatory = $true)][string]$SetupPath,
    [Parameter(Mandatory = $true)][string]$FullBundleDirectory,
    [Parameter(Mandatory = $true)][string]$ScratchDirectory,
    [ValidateSet('cpu','cuda')][string]$Profile = 'cpu',
    [int]$TimeoutSeconds = 5400
)

$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath $SetupPath -PathType Leaf)) { throw "Setup EXE not found: $SetupPath" }
if (-not (Test-Path -LiteralPath $FullBundleDirectory -PathType Container)) { throw "Full bundle directory not found: $FullBundleDirectory" }
if (-not (Test-Path -LiteralPath $ScratchDirectory -PathType Container)) {
    New-Item -ItemType Directory -Force -Path $ScratchDirectory | Out-Null
}
$SetupPath = (Resolve-Path -LiteralPath $SetupPath).Path
$FullBundleDirectory = (Resolve-Path -LiteralPath $FullBundleDirectory).Path
$root = Join-Path (Resolve-Path -LiteralPath $ScratchDirectory).Path ('f' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force -Path $root | Out-Null

$program = Join-Path $root 'Program'
$userData = Join-Path $root 'User Data'
$startMenu = Join-Path $root 'Start Menu'
$workspace = Join-Path $userData 'Workspace'
$learnRoot = Join-Path $userData 'Learn'
$setupLog = Join-Path $root 'setup.log'
$installLogEvidence = Join-Path $root 'install.log'
$uninstallLog = Join-Path $root 'uninstall.log'
$distribution = if ($SetupPath -like '*-lite.exe') { 'lite' } elseif ($SetupPath -like '*-full-cpu.exe') { 'full-cpu' } else { 'full' }
if ($distribution -eq 'full-cpu' -and $Profile -ne 'cpu') { throw 'Full CPU only supports the CPU profile.' }
$runner = Join-Path $PSScriptRoot 'run_setup_smoke.ps1'
$powershell = Join-Path $PSHOME 'powershell.exe'
$steps = New-Object 'System.Collections.Generic.List[object]'

function Invoke-SetupStep([string]$name, [string[]]$setupArgs, [int]$expectedExit) {
    $argumentsFile = Join-Path $root ($name + '.arguments.json')
    $reportFile = Join-Path $root ($name + '.report.json')
    [System.IO.File]::WriteAllText($argumentsFile,
        (ConvertTo-Json -InputObject $setupArgs -Depth 3), [System.Text.UTF8Encoding]::new($true))
    & $powershell -NoProfile -ExecutionPolicy Bypass -File $runner `
        -SetupPath $SetupPath -ArgumentsFile $argumentsFile -ReportFile $reportFile -TimeoutSeconds $TimeoutSeconds
    $runnerExit = $LASTEXITCODE
    if (-not (Test-Path -LiteralPath $reportFile -PathType Leaf)) { throw "${name}: smoke runner failed with exit $runnerExit." }
    $result = Get-Content -LiteralPath $reportFile -Raw | ConvertFrom-Json
    $steps.Add([pscustomobject]@{ name = $name; exit_code = $result.exit_code; report = $reportFile })
    if ($result.exit_code -ne $expectedExit) { throw "${name}: expected exit $expectedExit, got $($result.exit_code)." }
}

function Get-Sha256([string]$path) {
    return (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
}

try {
    $env:SPINALATLAS_CONFIG = Join-Path $root 'config'
    $env:SPINALATLAS_HOME = $workspace
    $env:SPINALATLAS_LEARN = $learnRoot
    $requested = if ($distribution -eq 'full-cpu') { 'auto' } else { $Profile }
    $installArgs = @('/quiet', '/mode=own', "/profile=$requested", ('/dir=' + $program),
        ('/user=' + $userData), ('/startmenu=' + $startMenu),
        ('/source=' + $FullBundleDirectory), ('/log=' + $setupLog), '/noarp',
        '/desktop-main=0', '/desktop-learn=0')
    if ($distribution -eq 'full-cpu') {
        $checkArgs = @($installArgs | Where-Object { $_ -notlike '/profile=*' -and $_ -notlike '/log=*' })
        Invoke-SetupStep -name 'reject-cuda' -setupArgs ($checkArgs + @('/profile=cuda', "/log=$root\reject-cuda.log")) -expectedExit 7
        Invoke-SetupStep -name 'reject-client' -setupArgs ($checkArgs + @('/profile=client', "/log=$root\reject-client.log")) -expectedExit 1
        if (Test-Path -LiteralPath $program) { throw 'Rejected profile should not create an installation.' }
    }
    Invoke-SetupStep -name 'install' -setupArgs $installArgs -expectedExit 0

    $installJson = Join-Path $program 'install.json'
    if (-not (Test-Path -LiteralPath $installJson -PathType Leaf)) { throw 'Setup did not create install.json.' }
    $installed = Get-Content -LiteralPath $installJson -Raw -Encoding UTF8 | ConvertFrom-Json
    $runtimeDir = [string]$installed.runtime_dir
    $python = [string]$installed.python_exe
    $runtimeManifest = Join-Path $runtimeDir 'runtime-manifest.json'
    $validationPath = Join-Path $runtimeDir 'runtime-validation.json'
    $validationEvidence = Join-Path $root 'runtime-validation.json'
    $installEvidence = Join-Path $root 'install.json'
    if ($installed.python_mode -ne 'own' -or $installed.compute_profile -ne $Profile) {
        throw 'Setup did not keep the requested own-Python profile.'
    }
    if (-not $python.StartsWith($program + '\', [StringComparison]::OrdinalIgnoreCase) -or
        -not (Test-Path -LiteralPath $python -PathType Leaf)) {
        throw 'Selected interpreter is not the installed portable Python.'
    }
    if (-not (Test-Path -LiteralPath $validationPath -PathType Leaf)) { throw 'Runtime validation report is missing.' }
    $validation = Get-Content -LiteralPath $validationPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $validation.ok) { throw 'Installed runtime validation did not pass.' }
    foreach ($network in 'Cellpose','StarDist') {
        $check = @($validation.checks | Where-Object { $_.name -eq "расчёт $network" -and $_.ok })
        if ($check.Count -ne 1 -or $check[0].detail.count -lt 1 -or $check[0].detail.centers.Count -ne $check[0].detail.count) {
            throw "Missing inference output for $network."
        }
        if ($network -eq 'Cellpose' -and $check[0].detail.device -notlike "$Profile*") { throw 'Cellpose ran on the wrong device.' }
    }
    Copy-Item -LiteralPath $validationPath -Destination $validationEvidence
    Copy-Item -LiteralPath $installJson -Destination $installEvidence
    $docsDir = [string]$installed.docs_dir
    foreach ($relative in @('index.html', 'licenses\index.html')) {
        if (-not (Test-Path -LiteralPath (Join-Path $docsDir $relative) -PathType Leaf)) {
            throw "Installed documentation is incomplete: $relative"
        }
    }
    $shortcutsDir = Join-Path $startMenu 'SpinalAtlas'
    $shortcutCount = @(Get-ChildItem -LiteralPath $shortcutsDir -Filter '*.lnk' -File).Count
    if ($shortcutCount -ne 5) { throw "Expected five Start menu shortcuts, found $shortcutCount." }

    $help = & $python -I -X utf8 -m spinalatlas --help 2>&1
    if ($LASTEXITCODE -ne 0 -or (($help | Out-String) -notmatch '(?i)usage|spinalatlas')) {
        throw 'Installed Python could not run the SpinalAtlas CLI help.'
    }
    $scriptsDir = Join-Path (Split-Path -Parent $python) 'Scripts'
    $cli = Join-Path $scriptsDir 'spinalatlas.exe'
    if (-not (Test-Path -LiteralPath $cli -PathType Leaf)) { throw 'Installed spinalatlas.exe entry point is missing.' }
    Push-Location $program
    try { $cliHelp = & $cli --help 2>&1 } finally { Pop-Location }
    if ($LASTEXITCODE -ne 0 -or (($cliHelp | Out-String) -notmatch '(?i)usage|spinalatlas')) {
        throw 'Installed spinalatlas.exe entry point did not run successfully.'
    }
    ($help | Out-String) | Set-Content -LiteralPath (Join-Path $root 'cli-help.txt') -Encoding UTF8
    ($cliHelp | Out-String) | Set-Content -LiteralPath (Join-Path $root 'spinalatlas-help.txt') -Encoding UTF8
    $pythonVersion = [string](& $python --version 2>&1)
    if ($LASTEXITCODE -ne 0) { throw 'The portable interpreter could not report its version.' }
    $learnReport = Join-Path $root 'learn-smoke.json'
    & $python -E -X utf8 -s (Join-Path $PSScriptRoot 'installed_learn_smoke.py') `
        --python $python --root $learnRoot --runtime-manifest $runtimeManifest --report $learnReport
    if ($LASTEXITCODE -ne 0) { throw 'Installed Learn launcher-ready HTTP smoke failed.' }

    New-Item -ItemType Directory -Force -Path $workspace,$learnRoot | Out-Null
    $sentinel = [byte[]](9, 0, 1, 128, 255)
    $workspaceSentinel = Join-Path $workspace 'full-offline-sentinel.bin'
    $learnSentinel = Join-Path $learnRoot 'full-offline-sentinel.bin'
    [System.IO.File]::WriteAllBytes($workspaceSentinel, $sentinel)
    [System.IO.File]::WriteAllBytes($learnSentinel, $sentinel)
    $workspaceHash = Get-Sha256 $workspaceSentinel
    $learnHash = Get-Sha256 $learnSentinel

    # The diagnostic JSON may include URLs.
    # Detect downloader log entries, not unrelated documentation links in that output.
    $downloadVerb = -join @([char]0x421, [char]0x43A, [char]0x430, [char]0x447,
        [char]0x438, [char]0x432, [char]0x430, [char]0x44E)
    $downloadPattern = '^\d{2}:\d{2}:\d{2}\s+' + [regex]::Escape($downloadVerb) + '\s+'
    if (Select-String -LiteralPath $setupLog -Pattern $downloadPattern -Quiet -Encoding UTF8) {
        throw 'Offline install unexpectedly used a network source.'
    }
    Copy-Item -LiteralPath $setupLog -Destination $installLogEvidence -Force
    if ($distribution -in 'full','full-cpu') {
        # Simulate one missing model part without changing the original release directory.
        $incomplete = Join-Path $root 'incomplete'
        New-Item -ItemType Directory -Path $incomplete | Out-Null
        $parts = @(Get-ChildItem -LiteralPath $FullBundleDirectory -Filter '*.bin' -File)
        $omit = @($parts | Where-Object { $_.Name -like 'cpsam*-part01.bin' })
        if ($omit.Count -ne 1) { throw 'Expected one first Cellpose part.' }
        foreach ($part in $parts) {
            if ($part.Name -ne $omit[0].Name) { Copy-Item -LiteralPath $part.FullName -Destination $incomplete }
        }
        $failedArgs = @($installArgs | Where-Object { $_ -notlike '/source=*' -and $_ -notlike '/log=*' })
        $failedLog = Join-Path $root 'missing-part.log'
        Invoke-SetupStep -name 'missing-part' -setupArgs ($failedArgs + @('/action=repair', "/source=$incomplete", "/log=$failedLog")) -expectedExit 3
        if (Select-String -LiteralPath $failedLog -Pattern $downloadPattern -Quiet -Encoding UTF8) { throw 'Missing part triggered network access.' }
        if (-not (Select-String -LiteralPath $failedLog -Encoding UTF8 -SimpleMatch $omit[0].Name -Quiet)) { throw 'Wrong reason for failure.' }
        if ((Get-Sha256 $installJson) -ne (Get-Sha256 $installEvidence)) { throw 'Active installation changed after failed repair.' }
        & $python -I -X utf8 (Join-Path $PSScriptRoot 'installed_learn_smoke.py') --python $python --root $learnRoot --runtime-manifest $runtimeManifest --report (Join-Path $root 'after-failure.json')
        if ($LASTEXITCODE -ne 0) { throw 'Previous runtime unusable after failed repair.' }
    }
    $uninstallArgs = @('/quiet', '/action=uninstall', ('/dir=' + $program),
        '/noarp', ('/log=' + $uninstallLog))
    Invoke-SetupStep -name 'uninstall' -setupArgs $uninstallArgs -expectedExit 0
    if (Test-Path -LiteralPath $program) { throw 'Uninstall left the program directory behind.' }
    if ((Get-Sha256 $workspaceSentinel) -ne $workspaceHash -or (Get-Sha256 $learnSentinel) -ne $learnHash) {
        throw 'Uninstall changed or removed user files.'
    }

    $summary = [ordered]@{
        ok = $true
        installer = $SetupPath
        distribution_type = $distribution
        profile = $Profile
        python_mode = 'own'
        python_version = $pythonVersion
        runtime_validation = $validationEvidence
        install_record = $installEvidence
        install_log = $installLogEvidence
        uninstall_log = $uninstallLog
        learn_http_report = $learnReport
        network_source_used = $false
        preserved = @(
            [ordered]@{ path = $workspaceSentinel; sha256 = $workspaceHash },
            [ordered]@{ path = $learnSentinel; sha256 = $learnHash }
        )
        steps = $steps.ToArray()
        completed_at = [DateTime]::UtcNow.ToString('o')
    }
    $summaryPath = Join-Path $root 'full-offline-summary.json'
    $summary | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $summaryPath -Encoding UTF8
    Write-Output "PASS: $distribution $Profile installed its own Python, ran CLI and Learn, and preserved user data on uninstall."
    Write-Output "Summary: $summaryPath"
}
catch {
    if (Test-Path -LiteralPath (Join-Path $program 'install.json')) {
        $cleanupArgs = @('/quiet', '/action=uninstall', ('/dir=' + $program), '/noarp')
        try {
            Invoke-SetupStep 'cleanup' $cleanupArgs 0
        }
        catch {
            Write-Warning ('Cleanup failed: ' + $_.Exception.Message)
        }
    }
    throw
}
