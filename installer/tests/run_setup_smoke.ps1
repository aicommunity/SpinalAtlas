param(
    [Parameter(Mandatory)][string]$SetupPath,
    [Parameter(Mandatory)][string]$ArgumentsFile,
    [Parameter(Mandatory)][string]$ReportFile,
    [int]$TimeoutSeconds = 5400
)
$ErrorActionPreference = 'Stop'
$directory = Split-Path -Parent ([IO.Path]::GetFullPath($ReportFile))
$env:SPINALATLAS_CONFIG = Join-Path $directory 'config'
[string[]]$setupArgs = (Get-Content -LiteralPath $ArgumentsFile -Raw -Encoding UTF8 | ConvertFrom-Json)
if ($setupArgs -notcontains '/quiet' -or $setupArgs -notcontains '/noarp' -or -not ($setupArgs -like '/dir=*')) {
    throw 'Expected an explicit isolated /dir, /quiet and /noarp.'
}
$arguments = ($setupArgs | ForEach-Object { '"' + $_ + '"' }) -join ' '
$start = [DateTime]::UtcNow
$p = Start-Process -FilePath $SetupPath -WindowStyle Hidden -WorkingDirectory $directory -ArgumentList $arguments -PassThru
if (-not $p.WaitForExit($TimeoutSeconds * 1000)) {
    throw "Timeout waiting for installer PID $($p.Id). Check the isolated VM."
}
[ordered]@{
    exit_code = $p.ExitCode
    setup = $SetupPath
    arguments = $setupArgs
    started = $start.ToString('o')
    finished = [DateTime]::UtcNow.ToString('o')
} | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $ReportFile -Encoding UTF8
