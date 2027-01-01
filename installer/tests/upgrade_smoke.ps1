<# Обновление поверх прежней сборки: срезы, разметка и результаты остаются, срезы расходятся по проектам, новый расчёт идёт.

    powershell -File installer\tests\upgrade_smoke.ps1 -Old прежний.exe -New новый.exe -Profile cpu [-Scratch C:\sa_t] [-Keep]
    Реестр и меню «Пуск» не меняются. -Old и -New могут быть одной и той же версии: сборки различаются датой и коммитом.
#>
param([Parameter(Mandatory)][string]$Old, [Parameter(Mandatory)][string]$New, [Parameter(Mandatory)][ValidateSet('cpu','cuda')][string]$Profile,
      [string]$Scratch = "$env:TEMP\sa_setup", [switch]$Keep, [switch]$ExpectIncremental, [switch]$ExpectSameResources)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$root = Join-Path $Scratch ('u' + [Guid]::NewGuid().ToString('N').Substring(0, 6))
$program = Join-Path $root 'Program'; $user = Join-Path $root 'Мои данные'; $ws = Join-Path $user 'Workspace'
New-Item -ItemType Directory -Force $root | Out-Null
$env:SPINALATLAS_CONFIG = Join-Path $root 'config'
$common = @("/dir=$program", "/user=$user", "/startmenu=$(Join-Path $root 'menu')", '/noarp', '/quiet', "/profile=$Profile")

function Check($ok, [string]$text) { if (-not $ok) { throw "не выполнено: $text" }; Write-Output "  + $text" }
function Record { Get-Content (Join-Path $program 'install.json') -Raw -Encoding UTF8 | ConvertFrom-Json }
function Setup([string]$file, [string]$name) {
    $t = Get-Date; $log = Join-Path $root "$name.log"
    $p = Start-Process -FilePath $file -ArgumentList (($common + "/log=$log" | ForEach-Object { '"' + $_ + '"' }) -join ' ') -PassThru -Wait
    if ($p.ExitCode -ne 0) { Get-Content $log -Encoding UTF8 -Tail 40; throw "${name}: код $($p.ExitCode)" }
    Write-Output "$name, $([int]((Get-Date) - $t).TotalSeconds) с, версия $((Record).product_version), сборка $((Record).build_id)"
}
function Launch {
    $r = Record
    $i = New-Object Diagnostics.ProcessStartInfo $r.python_exe, '-E -X utf8 -s -m spinalatlas launch full'
    $i.WorkingDirectory = $program; $i.UseShellExecute = $false; $i.RedirectStandardInput = $true; $i.RedirectStandardOutput = $true; $i.StandardOutputEncoding = [Text.Encoding]::UTF8; $i.CreateNoWindow = $true
    $i.EnvironmentVariables['SPINALATLAS_HOME'] = $ws; $i.EnvironmentVariables['SPINALATLAS_LEARN'] = Join-Path $user 'Learn'
    $i.EnvironmentVariables['SPINALATLAS_CONFIG'] = Join-Path $root 'config'; $i.EnvironmentVariables['SPINALATLAS_MODELS'] = Join-Path $r.runtime_dir 'assets\models'
    $p = [Diagnostics.Process]::Start($i); $line = $p.StandardOutput.ReadLineAsync()
    if (-not $line.Wait(120000)) { $p.Kill(); throw 'программа не запустилась за две минуты' }
    @{ process = $p; url = ($line.Result -replace '^SPINALATLAS_READY\t', '' | ConvertFrom-Json).url + '/api/v1' }
}
function Stop-It($a) { $a.process.StandardInput.Close(); if (-not $a.process.WaitForExit(40000)) { $a.process.Kill() } }
function Upload([string]$url, [string]$file, [string]$meta) {  # Windows PowerShell 5.1 сам форму с файлом не отправит
    Add-Type -AssemblyName System.Net.Http
    $c = New-Object Net.Http.HttpClient; $f = New-Object Net.Http.MultipartFormDataContent
    $f.Add((New-Object Net.Http.ByteArrayContent (, [IO.File]::ReadAllBytes($file))), 'file', 'section.png'); $f.Add((New-Object Net.Http.StringContent $meta, ([Text.Encoding]::UTF8)), 'meta')
    $r = $c.PostAsync("$url/sections", $f).Result; $t = [Text.Encoding]::UTF8.GetString($r.Content.ReadAsByteArrayAsync().Result)
    if (-not $r.IsSuccessStatusCode) { throw $t }; $t | ConvertFrom-Json
}
# Windows PowerShell 5.1 читает JSON без указанной кодировки как Latin-1 и портит русские имена, поэтому байты разбираем сами
function Read-Json($r) { $m = New-Object IO.MemoryStream; $r.RawContentStream.Position = 0; $r.RawContentStream.CopyTo($m); [Text.Encoding]::UTF8.GetString($m.ToArray()) | ConvertFrom-Json }
function Get-Json([string]$url) { Read-Json (Invoke-WebRequest $url -UseBasicParsing) }
function Set-Json([string]$url, $body) {
    $bytes = [Text.Encoding]::UTF8.GetBytes(($body | ConvertTo-Json -Depth 6))
    Read-Json (Invoke-WebRequest $url -UseBasicParsing -Method Put -ContentType 'application/json; charset=utf-8' -Body $bytes)
}
function Confirm-Unverified([string]$url, [string]$method) {
    $options = @{}
    if ($method -eq 'POST') { $options.Body = '{}' }
    try { Invoke-WebRequest $url -UseBasicParsing -Method $method -ContentType 'application/json' @options | Out-Null }
    catch {
        if ([int]$_.Exception.Response.StatusCode -eq 409) { return }
        throw
    }
    throw "Старая карта без снимка входов доступна через $url"
}
function Post([string]$url, $body) { Read-Json (Invoke-WebRequest $url -UseBasicParsing -Method Post -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes(($body | ConvertTo-Json -Depth 6)))) }
function Done([string]$url, [string]$id, [int]$wait = 300) {
    $end = (Get-Date).AddSeconds($wait); do { Start-Sleep 1; $j = Get-Json "$url/jobs/$id" } while ($j.state -in 'queued', 'running', 'waiting' -and (Get-Date) -lt $end)
    if ($j.state -ne 'done') { throw "расчёт: $($j.state) $($j.error)" }; $j
}

try {
    Setup $Old 'прежняя сборка'
    $oldRecord = Record
    $legacy = $oldRecord.product_version -eq '0.1.0'
    Write-Output "Папка проверки: $root"
    $a = Launch
    try {
        $png = Join-Path $root 'section.png'
        Invoke-WebRequest "$($a.url)/learn/samples/training-myelin.png" -OutFile $png -UseBasicParsing
        $s = Upload $a.url $png '{"name": "Срез К12", "animal": "К12", "stain": "myelin", "um_per_px": 4, "segment": "L4"}'
        $image = Get-FileHash -LiteralPath (Join-Path $ws $s.image)
        $points = Set-Json "$($a.url)/sections/$($s.id)/points" @{ points = @(@{ x = 70; y = 81; sure = $false }); base = 0 }
        $project = @{ name = 'К12'; animal = 'К12'; species = 'кошка' }
        if (-not $legacy) { Set-Json "$($a.url)/projects/$($s.project)" $project | Out-Null }
        $first = Done $a.url (@(Post "$($a.url)/sections/$($s.id)/process" @{ pipeline = 'myelin' })[0].id)
        $before = Get-FileHash (Join-Path $ws "runs\$($first.id)\result.json")
        $recorded = Test-Path -LiteralPath (Join-Path $ws "runs\$($first.id)\inputs.json")
        Check ($recorded -ne $legacy) 'версия согласуется с наличием снимка входов'
        $schemaOne = $false
        if ($recorded) {
            $inputFile = Join-Path $ws "runs\$($first.id)\inputs.json"
            $inputHash = (Get-FileHash -LiteralPath $inputFile).Hash
            $frozen = Get-Content -LiteralPath $inputFile -Raw -Encoding UTF8 | ConvertFrom-Json
            $schemaOne = $frozen.schema -eq 1 -and -not $frozen.params.specimen.uid
            Write-Output "Historical schema=$($frozen.schema) missing UID=$schemaOne"
            if ($schemaOne) {
                $savedReport = Join-Path $ws "runs\$($first.id)\report.html"
                $reportHash = (Get-FileHash -LiteralPath $savedReport).Hash
                Check ((Get-Item -LiteralPath $savedReport).Length -gt 0) 'historical report present'
            }
        }
        if (-not $legacy) {
            $conclusion = Set-Json "$($a.url)/sections/$($s.id)/conclusion" @{ job = $first.id; level = $first.result.level; base = 0; note = 'До обновления' }
        }
    } finally { Stop-It $a }

    Setup $New 'новая сборка поверх'
    $newRecord = Record
    Check ($newRecord.install_id -eq $oldRecord.install_id -and $newRecord.runtime_dir -ne $oldRecord.runtime_dir) 'заменена среда той же установки'
    Check (-not (Test-Path -LiteralPath $oldRecord.runtime_dir)) 'старый каталог runtime удалён после переключения'
    $upgradeLog = Get-Content (Join-Path $root 'новая сборка поверх.log') -Raw -Encoding UTF8
    if ($ExpectIncremental) {
        Check ($upgradeLog -match 'Стратегия установки: (AppOnly|LockDelta)') 'сработал инкрементальный путь обновления'
        Check ($upgradeLog -match 'Клонирование среды завершено:') 'среда клонирована без переустановки неизменных пакетов'
    }
    $valReport = Get-Content $newRecord.last_validation -Raw -Encoding UTF8 | ConvertFrom-Json
    $valNames = @($valReport.checks | Where-Object { $_.ok } | ForEach-Object { $_.name })
    Check ($valReport.ok) 'отчёт runtime-validation.json успешен'
    Check ($valNames -contains 'команда spinalatlas') 'проверка команды spinalatlas.exe в runtime-validation'
    Check ($valNames -contains 'загрузка Cellpose' -and $valNames -contains 'расчёт Cellpose') 'полный инференс Cellpose выполнен при обновлении'
    $cliExe = Join-Path (Split-Path $newRecord.python_exe -Parent) 'Scripts\spinalatlas.exe'
    if (-not (Test-Path -LiteralPath $cliExe)) { $cliExe = Join-Path (Split-Path $newRecord.python_exe -Parent) 'spinalatlas.exe' }
    $cliProc = Start-Process -FilePath $cliExe -ArgumentList '--help' -NoNewWindow -PassThru -Wait
    Check ($cliProc.ExitCode -eq 0) 'консольная команда spinalatlas.exe запускается после удаления старого runtime'
    $a = Launch
    try {
        $h = Get-Json "$($a.url)/health"
        Check ($h.build) "сборка видна: $($h.version), $($h.build)"
        $q = Get-Json "$($a.url)/sections/$($s.id)"
        Check ($q.name -eq 'Срез К12' -and $q.project_name -eq 'К12') "срез на месте, проект «$($q.project_name)»"
        Check ((Get-FileHash (Join-Path $ws "runs\$($first.id)\result.json")).Hash -eq $before.Hash) 'прежний результат не изменён'
        Check ((Get-FileHash -LiteralPath (Join-Path $ws $q.image)).Hash -eq $image.Hash) 'снимок не изменён'
        $saved = Get-Json "$($a.url)/sections/$($s.id)/points"
        Check ($points.revision -eq $saved.revision -and $saved.points.Count -eq 1 -and $saved.points[0].x -eq 70 -and $saved.points[0].y -eq 81 -and -not $saved.points[0].sure) 'правка и версия сохранены'
        $jobUrl = "$($a.url)/jobs/$($first.id)"
        if ($legacy) {
            # В 0.1.0 нет проектов и снимков входов. Новый расчёт создаётся из проверенного снимка.
            Confirm-Unverified "$jobUrl/map" 'GET'
            Confirm-Unverified "$jobUrl/repeat" 'POST'
            Confirm-Unverified "$jobUrl/again" 'POST'
            Set-Json "$($a.url)/projects/$($q.project)" $project | Out-Null
            $again = Done $a.url (@(Post "$($a.url)/sections/$($s.id)/process" @{ pipeline = 'myelin' })[0].id)
        } else {
            Check ($q.project -eq $s.project -and $q.species -eq 'кошка') 'связь с проектом и вид сохранены'
            Check ($q.conclusion.job -eq $first.id -and $q.conclusion.level -eq $conclusion.level -and $q.conclusion.note -eq 'До обновления') 'заключение осталось в истории'
            if ($schemaOne) {
                Check ((Get-FileHash -LiteralPath $savedReport).Hash -eq $reportHash) 'historical report unchanged'
                Check ((Get-FileHash -LiteralPath $inputFile).Hash -eq $inputHash) 'historical inputs unchanged'
                Confirm-Unverified "$jobUrl/map" 'GET'
                Confirm-Unverified "$jobUrl/repeat" 'POST'
                Confirm-Unverified "$jobUrl/again" 'POST'
                Write-Output 'Unverified schema 1: map, repeat and again returned HTTP 409'
                $again = Done $a.url (@(Post "$($a.url)/sections/$($s.id)/process" @{ pipeline = 'myelin' })[0].id)
                $current = (Get-Json "$($a.url)/jobs/$($again.id)/inputs").recorded
                Check ($current.schema -eq 3 -and $current.params.specimen.uid -and $current.params.specimen.sha256 -eq $image.Hash) 'new result bound to the section and image'
            } else {
                $m = Get-Json "$jobUrl/map"
                Check ($m.level.best_segment -eq $first.result.level) "прежняя карта открывается, уровень $($m.level.best_segment)"
                $oldInputs = Get-Json "$jobUrl/inputs"
                $resChanged = @($oldInputs.stale | Where-Object { $_.what -eq 'resources' }).Count -gt 0
                if ($ExpectSameResources) {
                    Check (-not $resChanged) 'встроенные ресурсы 0.0.4 не инвалидированы при обновлении'
                    $sum = Get-Json "$($a.url)/projects/$($s.project)/summary"
                    Check ($sum.rows.Count -eq 1 -and $sum.excluded.Count -eq 0) "принятая карта прежней версии осталась в сводке (rows=$($sum.rows.Count), excluded=$($sum.excluded.Count))"
                }
                if ($resChanged) {
                    Confirm-Unverified "$jobUrl/repeat" 'POST'
                    Write-Output '  + при обновлении встроенных ресурсов повтор прежней версии корректно отклонён (HTTP 409)'
                } else {
                    $r = Done $a.url (Post "$jobUrl/repeat" @{}).id
                    Check ((Get-Json "$($a.url)/jobs/$($r.id)/inputs").repeat.numbers) 'точный повтор прежнего расчёта дал те же числа'
                }
                $again = Done $a.url (Post "$jobUrl/again" @{}).id
            }
        }
        Check ($again.result.level -eq $first.result.level) "новый расчёт назвал тот же сегмент: $($again.result.level)"
        $layers = Get-Json "$($a.url)/jobs/$($again.id)/sources"
        $layer = @($layers.sources | Where-Object { $_.builtin -and $_.id -eq 'veshchitskii2022-chat' -and $_.motor })
        Check ($layer.Count -eq 1 -and $layer[0].positions.Count -eq 84) 'встроенный источник ChAT, 84 позиции'
        $fresh = Get-Json "$($a.url)/jobs/$($again.id)/map"
        Check ($layers.moved -and $layers.levels.($fresh.candidates[0].id).'veshchitskii2022-chat'.motor.Count -gt 0) 'слой на новом расчёте'
        $r = Done $a.url (Post "$($a.url)/jobs/$($again.id)/repeat" @{}).id
        Check ((Get-Json "$($a.url)/jobs/$($r.id)/inputs").repeat.same) 'повтор совпал до байта'
        Set-Json "$($a.url)/projects/$($q.project)" ($project + @{ age_group = 'adult' }) | Out-Null
        Check (@((Get-Json "$($a.url)/jobs/$($again.id)/inputs").stale)[0].what -eq 'age_group') 'после выбора возраста карта помечена устаревшей'
        $aged = Done $a.url (Post "$($a.url)/jobs/$($again.id)/again" @{}).id
        Check ($aged.params.age_group -eq 'adult' -and $aged.result.level -eq $first.result.level) 'возраст вошёл в новый расчёт'
        Post "$($a.url)/learn/units/m1_first/begin" @{} | Out-Null
        $end = (Get-Date).AddSeconds(120); do { Start-Sleep 1; $t = Get-Json "$($a.url)/learn/training" } while ($t.state -in 'starting', 'preparing' -and (Get-Date) -lt $end)
        Check ($t.state -eq 'ready') 'учебная копия запускается'
    } finally { Stop-It $a }
    Start-Sleep 2
    Check (-not (Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and $_.CommandLine.Contains($root) })) 'лишних процессов не осталось'
    Write-Output 'готово'
} finally {
    if (-not $Keep) { Start-Sleep 1; Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue }
}
