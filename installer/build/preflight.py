"""Проверки до загрузки файлов и сборки. Можно запускать отдельно из исходного дерева."""
from __future__ import annotations

import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def check(root: Path) -> None:
    base = root / "installer"
    scripts = base / "tests"
    required = [root / "docs/build.py", base / "payload.toml", root / "spinalatlas/resources/models.json", scripts / "installed_maps.py", scripts / "installed_segment.py",
                root / "frontend/public/icon.svg", root / "LICENSE", root / "THIRD_PARTY_NOTICES.md", base / "build/requirements.txt"]
    required += [base / "build" / f"{name}.py" for name in ("candidate", "common", "build", "version", "probe", "runtime_validation", "relocate_runtime",
                                                          "make_notices", "make_icon", "make_payload", "fetch", "locks")]
    required += [base / "locks" / f"{name}.lock" for name in ("cpu", "client", "cuda")]
    required += [scripts / f"{name}.ps1" for name in ("vm_check", "smoke", "upgrade_smoke", "action_policy_smoke", "full_offline_smoke", "vcredist_smoke")]
    for name in ("Launcher", "Setup"):
        project = base / "windows" / name / f"{name}.csproj"
        required += [project.parent / element.attrib["Include"].replace("$(ShareDir)", "../Shared/").replace("\\", "/")
                     for element in ET.parse(project).iterfind(".//{*}Compile")]
    for script in scripts.glob("*.ps1"):
        source = script.read_text(encoding="utf-8-sig")
        required += [scripts / name for name in re.findall(r"""Join-Path \$PSScriptRoot ['"]([^'"]+\.(?:py|ps1))['"]""", source)]
    if missing := [str(path) for path in required if not path.is_file()]:
        raise FileNotFoundError("Не хватает файлов: " + ", ".join(missing))
    for path in required:
        if path.suffix == ".py":
            compile(path.read_bytes(), str(path), "exec")
    if sys.platform == "win32":
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                        "$ErrorActionPreference='Stop'; Get-ChildItem *.ps1 | ForEach-Object {"
                        "$e=$null; [void][Management.Automation.Language.Parser]::ParseFile($_.FullName,[ref]$null,[ref]$e);"
                        "if ($e.Count) {throw ($_.Name+': '+$e[0].Message)} }"], cwd=scripts, check=True)


if __name__ == "__main__":
    check(Path(__file__).resolve().parents[2])
    print("OK")
