"""Собрать открытую копию проекта без закрытых материалов лаборатории и без истории git.

    python tools/export_public.py ПАПКА [--git]

Берутся только файлы из git и только из разрешённых мест. Если находится что-то закрытое, копия не создаётся.
--git сразу делает в новой папке первый коммит. Никуда ничего не отправляется.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOWED = ("spinalatlas/", "frontend/", "docs/", "tests/", "installer/", "tools/export_public.py",
           "pyproject.toml", "setup.py", "LICENSE", "README.md", "README.ru.md", "THIRD_PARTY_NOTICES.md", "CITATION.cff", "CONTRIBUTING.md", ".gitignore", ".gitattributes")
PRIVATE_NAME = re.compile(r"K218|K20(?!\d)|K7_C3|NeuN_orig|\.nd2$|\.czi$", re.I)
PRIVATE_TEXT = re.compile(r"\b10\.245\.\d+\.\d+|\b192\.168\.\d+\.\d+|alexab-unit|CatsBrainData|OneDrive|C:[\\/]Users[\\/]\w+|/home/(?!user\b|a b)\w+|K218|\bK20\b|@[\w-]+\.(?:ru|com)\b", re.I)
KNOWN = {  # разрешённые совпадения: файл -> выражение
    "tools/export_public.py": ".*", "tests/core/test_package.py": ".*",
    "spinalatlas/courses/quizzes/b1_segments.toml": r"K7_C3",
    "spinalatlas/server/routes/access.py": r"192\.168\.1\.20", "tests/web/test_lessons.py": r"192\.168\.1\.20",  # пример адреса в учебной копии
}
IMAGES = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp")


def tracked() -> list[str]:
    r = subprocess.run(["git", "-C", str(ROOT), "-c", f"safe.directory={ROOT.as_posix()}", "-c", "core.quotepath=off", "ls-files", "-z"], capture_output=True, check=True)
    return [n for n in r.stdout.decode("utf-8").split("\0") if n and (ROOT / n).is_file()]


def digest(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def problems(names: list[str], closed: list[Path]) -> list[str]:
    bad = []
    lab = {digest(p) for p in closed if p.suffix.lower() in IMAGES}
    for n in names:
        p = ROOT / n
        allowed = re.compile(KNOWN.get(n, r"(?!)"), re.S)
        if PRIVATE_NAME.search(n):
            bad.append(f"{n}: закрытое имя файла")
        if p.suffix.lower() in IMAGES:
            if digest(p) in lab:
                bad.append(f"{n}: снимок лаборатории")
            continue
        data = p.read_bytes()
        if b"\0" in data[:4096]:
            continue
        for i, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
            if (m := PRIVATE_TEXT.search(line)) and not allowed.search(line):
                bad.append(f"{n}:{i}: {m.group(0)}")
    return bad


def main() -> int:
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("folder", type=Path)
    a.add_argument("--git", action="store_true")
    a = a.parse_args()
    out = a.folder.resolve()
    if out.exists() and any(out.iterdir()):
        sys.exit(f"папка не пуста: {out}")
    if out.is_relative_to(ROOT):
        sys.exit("копия должна лежать вне рабочего репозитория")
    every = tracked()
    names = [n for n in every if n.startswith(ALLOWED)]
    closed = [p for p in (ROOT / "lab").rglob("*") if p.is_file()] if (ROOT / "lab").is_dir() else []
    if bad := problems(names, closed):
        print("\n".join(bad))
        sys.exit(f"найдено закрытое: {len(bad)}. Копия не создана")
    for n in names:
        (out / n).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / n, out / n)
    if a.git:
        for cmd in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "SpinalAtlas: первый открытый выпуск"]):
            subprocess.run(["git", "-C", str(out), *cmd], check=True)
    skipped = sorted({n.split("/")[0] for n in every if n not in set(names)})
    print(f"файлов: {len(names)}, {sum((out / n).stat().st_size for n in names) / 2**20:.0f} МБ, папка {out}\nне вошли: {', '.join(skipped)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
