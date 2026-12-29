# Windows PowerShell 5.1. Run against a built installer without executing its entry point:
# powershell.exe -NoProfile -File installer/tests/shortcut_smoke.ps1 -SetupPath <setup.exe> -ScratchDirectory <scratch>
param(
    [Parameter(Mandatory=$true)][string]$SetupPath,
    [Parameter(Mandatory=$true)][string]$ScratchDirectory
)
$ErrorActionPreference = 'Stop'
$assembly = [Reflection.Assembly]::LoadFile((Resolve-Path -LiteralPath $SetupPath).Path)
$writer = $assembly.GetType('SpinalAtlas.Setup.WindowsShortcut', $true)
$save = $writer.GetMethod('Save', [Reflection.BindingFlags]'Static,Public,NonPublic')
if (-not $save) { throw 'WindowsShortcut.Save is missing.' }

# Use separate directories so a missing working directory cannot default to the executable's folder.
$root = Join-Path ([IO.Path]::GetFullPath($ScratchDirectory)) ('links-' + [guid]::NewGuid().ToString('N'))
$program = Join-Path $root 'Программа'
$work = Join-Path $root 'Рабочая папка'
$target = Join-Path $program 'Запуск программы.exe'
$icon = Join-Path $program 'Значок курса.ico'
$arguments = 'run --workspace "Срезы Иванова\Срез № 7" --label "組織"'
$description = 'Учебный курс SpinalAtlas — микроскопия 🔬'
$null = [IO.Directory]::CreateDirectory($program)
$null = [IO.Directory]::CreateDirectory($work)
[IO.File]::WriteAllBytes($target, [byte[]]@())
[IO.File]::WriteAllBytes($icon, [byte[]]@())

function Assert-Equal([string]$Field, [string]$Expected, [string]$Actual) {
    if (-not [string]::Equals($Expected, $Actual, [StringComparison]::Ordinal)) {
        throw "$Field mismatch. Expected <$Expected>, got <$Actual>."
    }
}

# The production name fails with an ANSI writer on en-US. The second name also exercises
# characters that cannot round-trip on traditional Cyrillic or Western code pages.
$names = @('SpinalAtlas — Документация.lnk', 'Удалить SpinalAtlas — 組織 🔬.lnk')
foreach ($name in $names) {
    $path = Join-Path $root $name
    $save.Invoke($null, [string[]]@($path, $target, $arguments, $work, $description, $icon))
    if (-not [IO.File]::Exists($path)) { throw "Shortcut not written at requested path: $path" }
}
$files = [IO.Directory]::GetFiles($root)
if ($files.Length -ne $names.Count) { throw "Unexpected files in $root" }

# Independently reopen the saved files through Windows Shell. Never launch either shortcut.
$shell = New-Object -ComObject Shell.Application
$folder = $null
try {
    $folder = $shell.NameSpace($root)
    foreach ($name in $names) {
        $path = Join-Path $root $name
        if ([Array]::IndexOf($files, $path) -lt 0) { throw "Exact file name missing: $path" }
        $item = $link = $null
        try {
            $item = $folder.ParseName($name)
            if (-not $item.IsLink) { throw "Windows Shell could not read shortcut: $path" }
            $link = $item.GetLink
            Assert-Equal 'Target' $target $link.Path
            Assert-Equal 'Arguments' $arguments $link.Arguments
            Assert-Equal 'WorkingDirectory' $work $link.WorkingDirectory
            Assert-Equal 'Description' $description $link.Description
            [string]$savedIcon = ''
            $iconIndex = $link.GetIconLocation([ref]$savedIcon)
            Assert-Equal 'IconPath' $icon $savedIcon
            if ($iconIndex -ne 0) { throw "Unexpected icon index $iconIndex for $name" }
            Write-Output "PASS $path"
        } finally {
            if ($link) { $null = [Runtime.InteropServices.Marshal]::FinalReleaseComObject($link) }
            if ($item) { $null = [Runtime.InteropServices.Marshal]::FinalReleaseComObject($item) }
        }
    }
} finally {
    if ($folder) { $null = [Runtime.InteropServices.Marshal]::FinalReleaseComObject($folder) }
    $null = [Runtime.InteropServices.Marshal]::FinalReleaseComObject($shell)
}
