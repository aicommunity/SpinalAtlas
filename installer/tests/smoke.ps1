<# Установка, повторная установка и удаление в отдельной папке. Реестр и меню «Пуск» не меняются.

    powershell -File installer\tests\smoke.ps1 -Setup dist\...-client.exe -Profile client [-Scratch C:\sa_t] [-Source папка] [-Keep]
#>
param([Parameter(Mandatory)][string]$Setup, [Parameter(Mandatory)][ValidateSet('client','cpu','cuda')][string]$Profile,
      [string]$Scratch = "$env:TEMP\sa_setup", [string]$Source, [switch]$Keep, [switch]$NoRepair,
      [string]$EvidenceDirectory, [switch]$CheckMaps)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$root = Join-Path $Scratch ('t' + [Guid]::NewGuid().ToString('N').Substring(0, 6))
$program = Join-Path $root 'Program'; $user = Join-Path $root 'Мои данные'
New-Item -ItemType Directory -Force $root | Out-Null
$env:SPINALATLAS_CONFIG = Join-Path $root 'config'
$common = @("/dir=$program", "/user=$user", "/startmenu=$(Join-Path $root 'menu')", '/noarp', '/quiet', '/desktop-main=1')

function Setup([string]$name, [string[]]$more, [int]$want = 0) {
    $t = Get-Date; $log = Join-Path $root "$name.log"
    $args = ($common + $more + "/log=$log" | ForEach-Object { '"' + $_ + '"' }) -join ' '
    $p = Start-Process -FilePath $Setup -ArgumentList $args -PassThru -Wait
    if ($p.ExitCode -ne $want) { Get-Content $log -Encoding UTF8 -Tail 40 -ErrorAction SilentlyContinue; throw "${name}: код $($p.ExitCode) вместо $want" }
    Write-Output "$name, $([int]((Get-Date) - $t).TotalSeconds) с"
}
function Check($ok, [string]$text) { if (-not $ok) { throw "не выполнено: $text" }; Write-Output "  + $text" }
function Record { Get-Content (Join-Path $program 'install.json') -Raw -Encoding UTF8 | ConvertFrom-Json }

# Значок возле часов читает строку готовности и закрывает ввод, когда нужно остановиться
function Launch {
    $r = Record
    $i = New-Object Diagnostics.ProcessStartInfo $r.python_exe, "-E -X utf8 -s -m spinalatlas launch $(if ($Profile -eq 'client') { 'client' } else { 'full' })"
    $i.WorkingDirectory = $program; $i.UseShellExecute = $false; $i.RedirectStandardInput = $true; $i.RedirectStandardOutput = $true; $i.StandardOutputEncoding = [Text.Encoding]::UTF8; $i.CreateNoWindow = $true
    $i.EnvironmentVariables['SPINALATLAS_HOME'] = Join-Path $user 'Workspace'; $i.EnvironmentVariables['SPINALATLAS_LEARN'] = Join-Path $user 'Learn'
    $i.EnvironmentVariables['SPINALATLAS_CONFIG'] = Join-Path $root 'config'; $i.EnvironmentVariables['SPINALATLAS_MODELS'] = Join-Path $r.runtime_dir 'assets\models'
    $p = [Diagnostics.Process]::Start($i); $line = $p.StandardOutput.ReadLineAsync()
    if (-not $line.Wait(120000)) { $p.Kill(); throw 'программа не запустилась за две минуты' }
    @{ process = $p; info = ($line.Result -replace '^SPINALATLAS_READY\t', '') | ConvertFrom-Json }
}

$more = @("/profile=$Profile"); if ($Source) { $more += "/source=$Source" }
Setup 'установка' $more
$first = Record
Check ($first.compute_profile -eq $Profile) "состав $Profile"
foreach ($f in 'launcher.exe', 'uninstall.exe', 'spinalatlas.ico') { Check (Test-Path (Join-Path $program $f)) $f }
Check (Test-Path (Join-Path $first.docs_dir 'index.html')) 'документация'
Check (Test-Path (Join-Path $first.docs_dir 'licenses\index.html')) 'лицензии'
Check ((Get-ChildItem (Join-Path $root 'menu') -Recurse -Filter *.lnk).Count -eq 6) 'ярлыки'
$validation = Get-Content $first.last_validation -Raw -Encoding UTF8 | ConvertFrom-Json
Check ($validation.ok -and $validation.profile -eq $Profile) 'проверен запрошенный профиль'
if ($Profile -ne 'client') {
    foreach ($net in 'StarDist','Cellpose') {
        $inference = @($validation.checks | Where-Object { $_.name -eq "расчёт $net" -and $_.ok })
        Check ($inference.Count -eq 1 -and $inference[0].detail.count -gt 0) "выполнен расчёт $net"
    }
}
if ($EvidenceDirectory) {
    New-Item -ItemType Directory -Force $EvidenceDirectory | Out-Null
    Copy-Item -LiteralPath $first.last_validation -Destination (Join-Path $EvidenceDirectory 'runtime-validation.json')
    Copy-Item -LiteralPath (Join-Path $program 'install.json') -Destination $EvidenceDirectory
    Copy-Item -LiteralPath (Join-Path $program 'install.log') -Destination $EvidenceDirectory
}
$validation.checks | ForEach-Object { Write-Output "  + $($_.name): $($_.detail) ($($_.seconds) с)" }
if ($CheckMaps) {
    if ($Profile -eq 'client' -or -not $EvidenceDirectory) { throw 'Для расчётов укажите cpu или cuda и -EvidenceDirectory.' }
    $models = Join-Path $first.runtime_dir 'assets\models'
    & $first.python_exe -I -X utf8 (Join-Path $PSScriptRoot 'installed_segment.py') --models $models --profile $Profile --out (Join-Path $EvidenceDirectory 'segment')
    if ($LASTEXITCODE) { throw 'Не прошло штатное задание cells.segment' }
    & $first.python_exe -I -X utf8 (Join-Path $PSScriptRoot 'installed_maps.py') --out (Join-Path $EvidenceDirectory 'maps')
    if ($LASTEXITCODE) { throw 'Не получены контрольные карты' }
}

$a = Launch
Check ((Invoke-RestMethod "$($a.info.url)/api/v1/health").service -eq 'spinalatlas') "отвечает $($a.info.url)"
Check ((Invoke-WebRequest "$($a.info.url)/learn" -UseBasicParsing).StatusCode -eq 200) 'курс открывается'
if ($Profile -ne 'client') {
    $h = @{ 'Content-Type' = 'application/json' }
    $end = (Get-Date).AddSeconds(60); do { Start-Sleep 1; $w = (Invoke-RestMethod "$($a.info.url)/api/v1/status").queue.workers } while (-not ($w | Where-Object online) -and (Get-Date) -lt $end)
    $j = Invoke-RestMethod "$($a.info.url)/api/v1/jobs" -Method Post -Headers $h -Body '{"items":[{"type":"system.selftest","params":{"seconds":2}}]}'
    if (-not $NoRepair) { $running = Invoke-RestMethod "$($a.info.url)/api/v1/jobs" -Method Post -Headers $h -Body '{"items":[{"type":"system.selftest","params":{"seconds":600}}]}' }
    $end = (Get-Date).AddSeconds(60); do { Start-Sleep 1; $s = (Invoke-RestMethod "$($a.info.url)/api/v1/jobs/$(@($j)[0].id)").state } while ($s -in 'queued', 'running' -and (Get-Date) -lt $end)
    Check ($s -eq 'done') 'задание выполнено'
}
Set-Content (Join-Path $user 'Learn\мой файл.txt') 'данные' -Encoding UTF8

if (-not $NoRepair) {
    # Проверка запустила Python напрямую. Установщик завершает только собственный значок и задания.
    $a.process.StandardInput.Close(); Check ($a.process.WaitForExit(45000)) 'расчёт прерван перед восстановлением'
    Setup 'повторная установка' ($more + '/action=repair')
    $second = Record
    Check ($a.process.HasExited) 'прежняя копия остановлена'
    Check ($second.runtime_dir -ne $first.runtime_dir -and -not (Test-Path $first.runtime_dir)) 'папка прежней версии удалена'
    Check ($second.install_id -eq $first.install_id) 'это та же установка'
    if ($Profile -ne 'client') { $a = Launch; Check ((Invoke-RestMethod "$($a.info.url)/api/v1/jobs/$(@($running)[0].id)").state -in 'queued', 'running') 'прерванное задание вернулось в очередь'; [void](Invoke-RestMethod "$($a.info.url)/api/v1/jobs/$(@($running)[0].id)/cancel" -Method Post) }
}
if (-not $a.process.HasExited) { $a.process.StandardInput.Close(); Check ($a.process.WaitForExit(45000)) 'остановлено закрытием ввода' }
if ($Keep) { Write-Output "оставлено в $root"; exit 0 }

$p = Start-Process (Join-Path $program 'uninstall.exe') '/quiet' -PassThru -Wait
Check ($p.ExitCode -eq 0) 'удаление завершилось без ошибки'
$end = (Get-Date).AddSeconds(20); while ((Test-Path $program) -and (Get-Date) -lt $end) { Start-Sleep -Milliseconds 300 }
Check (-not (Test-Path $program)) 'папка программы удалена'
Check (Test-Path (Join-Path $user 'Learn\мой файл.txt')) 'данные пользователя целы'
Check (-not (Get-ChildItem (Join-Path $root 'menu') -Recurse -Filter *.lnk -ErrorAction SilentlyContinue)) 'ярлыки удалены'
Remove-Item -LiteralPath $root -Recurse -Force
Write-Output 'готово'
