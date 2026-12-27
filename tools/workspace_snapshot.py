"""Копия исследовательских данных для пробы обновления. Запускать между расчётами.

python tools/workspace_snapshot.py save WORKSPACE EMPTY_NEW_PATH
python tools/workspace_snapshot.py restore SNAPSHOT EMPTY_NEW_PATH
python tools/workspace_snapshot.py verify SNAPSHOT

Не переносит настройки машин, пользователей и служб. Хранить в закрытой папке.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

FOLDERS = ("projects", "images", "annotations", "atlas_edits", "sources", "runs", "state/trash", "state/backup", "baseline")
DATABASE = "state/queue.sqlite"
MANIFEST = "workspace-files.json"


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def inventory(root: Path) -> dict[str, str]:
    files = {}
    for folder in FOLDERS:
        for path in sorted((root / folder).rglob("*")):
            if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
                raise ValueError(f"Ссылка вне копии: {path}")
            if path.is_file():
                files[path.relative_to(root).as_posix()] = digest(path)
    return files


def copy_files(source: Path, target: Path, files: dict[str, str]) -> None:
    if any(target.resolve().is_relative_to((source / folder).resolve()) for folder in FOLDERS):
        raise ValueError("Копия должна быть вне каталогов данных")
    target.mkdir(parents=True, exist_ok=False)
    for name in files:
        dest = target / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, dest)


def verify(root: Path) -> dict[str, str]:
    manifest = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
    actual = inventory(root)
    if (root / DATABASE).is_file():
        actual[DATABASE] = digest(root / DATABASE)
    if actual != manifest["files"]:
        raise ValueError("Состав или содержимое копии изменились")
    return actual


def save(source: Path, target: Path) -> dict[str, str]:
    if not (source / "images").is_dir():
        raise ValueError("Нет папки images")
    files = inventory(source)
    copy_files(source, target, files)
    if (source / DATABASE).is_file():
        dst = target / DATABASE
        dst.parent.mkdir(exist_ok=True)
        with closing(sqlite3.connect((source / DATABASE).resolve().as_uri() + "?mode=ro", uri=True)) as db, closing(sqlite3.connect(dst)) as out:
            db.backup(out)
            if out.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Нарушена целостность очереди")
            if out.execute("SELECT COUNT(*) FROM jobs WHERE state IN ('running','waiting','queued')").fetchone()[0]:
                raise ValueError("В очереди есть незаконченные задания. Повторите в новую папку после их завершения")
            out.execute("PRAGMA journal_mode=DELETE")
    if files != inventory(source):
        raise ValueError("Данные менялись во время копирования")
    if (target / DATABASE).is_file():
        files[DATABASE] = digest(target / DATABASE)
    (target / MANIFEST).write_text(json.dumps({"schema": 1, "files": files}, indent=2, ensure_ascii=False), encoding="utf-8")
    return verify(target)


def restore(source: Path, target: Path) -> dict[str, str]:
    files = verify(source)
    copy_files(source, target, files)
    shutil.copyfile(source / MANIFEST, target / MANIFEST)
    return verify(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("save", "verify", "restore"))
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path, nargs="?")
    args = parser.parse_args()
    if args.action != "verify" and not args.target:
        parser.error("Нужен новый каталог для копии")
    if args.action == "verify":
        result = verify(args.source)
    else:
        result = (save if args.action == "save" else restore)(args.source, args.target)
    print(f"{args.action}: {len(result)} файлов проверено")
