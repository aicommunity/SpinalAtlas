"""Проверка, что в репозиторий не попало закрытое: снимки лаборатории, внутренние адреса, пути, ключи.

    python tools/check_open.py                 файлы, которые сейчас в git
    python tools/check_open.py ОТ..ДО          каждый файл и текст каждого коммита в этом промежутке

Репозиторий публичный. Данные лаборатории лежат рядом, вне него; где именно, говорит переменная SPINALATLAS_LAB
или настройка git config spinalatlas.lab: тогда картинки сверяются с настоящими снимками по содержимому.
"""
from __future__ import annotations

import hashlib
import io
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANIMAL = r"(?<![A-Za-z])K2\d\d(?!\d)|(?<![A-Za-z])K20(?!\d)|videozavr|(?:^|[/\\])25[ _]L\d"  # номера животных лаборатории и имена её снимков
PRIVATE_NAME = re.compile(ANIMAL + r"|K7_C3|NeuN_orig|\.nd2$|\.czi$|\.source\.json$|^lab/", re.I)
PRIVATE_TEXT = re.compile(r"\b10\.245\.\d+\.\d+|\b192\.168\.\d+\.\d+|alexab-unit|CatsBrainData|OneDrive|C:[\\/]Users[\\/]\w+|/home/(?!user\b|a b)\w+|" + ANIMAL + r"|@[\w-]+\.(?:ru|com)\b"
                          r"|ghp_\w+|github_pat_\w+|BEGIN [A-Z ]*PRIVATE KEY", re.I)
KNOWN = {  # разрешённые совпадения: файл -> выражение
    "tools/check_open.py": ".*", "tests/core/test_package.py": ".*",
    "spinalatlas/courses/quizzes/b1_segments.toml": r"K7_C3",
    "spinalatlas/server/routes/access.py": r"192\.168\.1\.20", "tests/web/test_lessons.py": r"192\.168\.1\.20",  # пример адреса в учебной копии
}
IMAGES = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp")
PICTURES = ("spinalatlas/resources/atlas/plates/", "spinalatlas/courses/illustrations/")  # картинка в другом месте — повод посмотреть на неё глазами


def git(*a: str) -> bytes:
    return subprocess.run(["git", "-C", str(ROOT), "-c", f"safe.directory={ROOT.as_posix()}", "-c", "core.quotepath=off", *a], capture_output=True, check=True).stdout


def published_pictures() -> dict[str, str]:
    """Сверяем копии только с известным выпуском 0.0.1, независимо от HEAD и локальных тегов."""
    try:
        archive = git("archive", "--format=zip", "6e56afa9348606d8cfd7dc112d10fa8f17b74fa0", "--", *PICTURES)
    except subprocess.CalledProcessError:
        return {}  # В неполной истории проверяем все файлы.
    with zipfile.ZipFile(io.BytesIO(archive)) as files:
        return {name: hashlib.sha256(files.read(name)).hexdigest() for name in files.namelist() if name.lower().endswith(IMAGES)}


def laboratory_pictures(folder: Path, published: dict[str, str]) -> set[str]:
    closed = set()
    plates = {digest for name, digest in published.items() if name.startswith(PICTURES[0])}
    for path in folder.rglob("*"):
        if not path.name.lower().endswith(IMAGES) or not path.is_file() or "runs" in path.parts:
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        # В архиве проверки выпуска лежат копии исходников. При совпадении пути
        # и байтов пропускаем отдельно каждую такую копию. Снимки из других мест
        # по-прежнему учитываются, даже если у них совпадают хеши.
        relative = path.relative_to(folder).as_posix()
        match = re.fullmatch(r"tmp/release-[^/]+/quality/(?:candidates/[^/]+/src|sealed/base)/(spinalatlas/.*)", relative)
        # A distribution matrix installs the same public plates into each
        # disposable environment. Still require the exact published path and digest.
        if not match:
            match = re.fullmatch(
                r"docs/[^/]+/(?:release/)?matrix/31[0-3]-(?:wheel|sdist)/env/Lib/site-packages/(spinalatlas/.*)",
                relative,
            )
        # В истории обсуждения есть иллюстрации открытого атласа под именами
        # из хешей. Проверяем и имя, и полную сумму из опубликованного выпуска.
        image = re.fullmatch(r"ClaudeHistory/[^/]+/images/\d+_([a-f0-9]{12})\.jpg", relative)
        if image and digest.startswith(image[1]) and digest in plates:
            continue
        if not match or published.get(match[1]) != digest:
            closed.add(digest)
    return closed


def lab() -> set[str]:
    where = os.environ.get("SPINALATLAS_LAB") or subprocess.run(["git", "-C", str(ROOT), "config", "spinalatlas.lab"], capture_output=True, text=True).stdout.strip()
    return laboratory_pictures(Path(where), published_pictures()) if where and Path(where).is_dir() else set()


def problems(name: str, data: bytes, closed: set[str]) -> list[str]:
    bad = [f"{name}: закрытое имя файла"] if PRIVATE_NAME.search(name) else []
    if name.lower().endswith(IMAGES):
        if hashlib.sha256(data).hexdigest() in closed:
            bad.append(f"{name}: снимок лаборатории")
        elif not name.startswith(PICTURES):
            bad.append(f"{name}: картинка в непривычном месте, посмотрите, что на ней")
        return bad
    if b"\0" in data[:4096]:
        return bad
    allowed = re.compile(KNOWN.get(name, r"(?!)"), re.S)
    return bad + [f"{name}:{i}: {m.group(0)}" for i, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1) if (m := PRIVATE_TEXT.search(line)) and not allowed.search(line)]


def main(span: str | None) -> int:
    closed, bad = lab(), []
    if span is None:
        for n in git("ls-files", "-z").decode().split("\0"):
            if n and (ROOT / n).is_file():
                bad += problems(n, (ROOT / n).read_bytes(), closed)
    else:
        seen = set()
        for c in git("rev-list", *span.split()).decode().split():
            text = re.sub(r"<[\w.+-]*noreply@[\w.-]+>", "", git("show", "-s", "--format=%B", c).decode())  # служебные адреса соавторов
            bad += [f"{c[:7]}, текст коммита: {m.group(0)}" for m in [PRIVATE_TEXT.search(text)] if m]
            for row in git("diff-tree", "-r", "-z", "--root", "--no-commit-id", "--no-renames", "--diff-filter=d", c).decode().split("\0:"):
                head, _, name = row.strip("\0").lstrip(":").partition("\0")
                if name and (key := (head.split()[3], name)) not in seen:
                    seen.add(key)
                    bad += [f"{c[:7]} {q}" for q in problems(name, git("cat-file", "blob", key[0]), closed)]
    print("\n".join(bad) or "закрытого нет")
    return bool(bad)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main(" ".join(sys.argv[1:]) or None))
