"""Переносимые параметры и журналы. Пиксели, разметка и метаданные опыта остаются лабораторными."""
from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path

import yaml

from ..core import io
from .sections import SectionError

# Абсолютный путь в значении YAML или строке журнала, в том числе в кавычках.
_ABSOLUTE = re.compile(r"(?:[a-zA-Z]:[\\/]|(?<![\w./\\])(?:/(?!/)|\\\\)[^\s\\/]|file://)", re.I)
_ROOT = re.compile(r"/((?:images|runs|annotations|atlas_edits)/.+)$")
_STORED = {".jpg", ".jpeg", ".png", ".npz"}


def _line(line: str) -> str:
    if not _ABSOLUTE.search(line):
        return line
    # В путях встречаются пробелы. Сохраняем номер строки и различаем даже два скрытых сообщения.
    end = line[len(line.rstrip("\r\n")):]
    return "[строка с локальным путём скрыта, SHA-256 " + hashlib.sha256(line.encode()).hexdigest() + "]" + end


def _config(text: str) -> str:
    """Убираем префикс рабочего пространства, сохраняя всё остальное, включая форматирование."""
    if not _ABSOLUTE.search(text):
        return text
    try:
        # Используем диапазоны исходного текста. На остальных байтах можно проверять точное совпадение.
        replacements = []
        for token in yaml.scan(text, Loader=yaml.SafeLoader):
            if isinstance(token, yaml.tokens.ScalarToken) and _ABSOLUTE.search(token.value):
                path = token.value.replace("\\", "/")
                rooted = _ROOT.search(path) if _ABSOLUTE.match(path) else None
                relative = rooted[1] if rooted and not _ABSOLUTE.search(rooted[1]) else "[локальный путь скрыт]"
                replacements.append((token.start_mark.index, token.end_mark.index, json.dumps(relative, ensure_ascii=False)))
        for start, end, value in reversed(replacements):
            text = text[:start] + value + text[end:]
        # Комментарии с локальными путями не нужны для воспроизведения.
        text = "\n".join(s.split("#", 1)[0].rstrip() if "#" in s and _ABSOLUTE.search(s.split("#", 1)[1]) else s for s in text.split("\n"))
        if _ABSOLUTE.search(text):
            raise SectionError("не удалось сделать config.yaml переносимым", 409)
    except yaml.YAMLError as exc:
        raise SectionError("не удалось прочитать config.yaml для переноса", 409) from exc
    return text


def portable(name: str, file: Path) -> bytes | None:
    """Только производные передаваемые файлы. Ничего не меняем в самом расчёте."""
    if name != "config.yaml" and not name.endswith(".log"):
        return None
    raw = file.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeError as exc:
        raise SectionError("не удалось прочитать конфигурацию или журнал для переноса", 409) from exc
    value = _config(text) if name == "config.yaml" else "".join(_line(s) for s in text.splitlines(keepends=True))
    return value.encode("utf-8") if value != text else None


def write_member(z: zipfile.ZipFile, file: Path, at: str) -> dict:
    """Размер и SHA-256 именно тех байтов, которые попали в архив."""
    value = portable(file.name, file)
    if value is not None:
        z.writestr(at, value)
        return {"size": len(value), "sha256": hashlib.sha256(value).hexdigest()}
    entry = zipfile.ZipInfo.from_file(file, at)
    entry.compress_type = zipfile.ZIP_STORED if file.suffix.lower() in _STORED else z.compression
    digest, size = hashlib.sha256(), 0
    with file.open("rb") as src, z.open(entry, "w") as dst:
        while chunk := src.read(1 << 20):
            dst.write(chunk)
            digest.update(chunk)
            size += len(chunk)
    return {"size": size, "sha256": digest.hexdigest()}


def same_file(local: Path, remote: Path, expected: str) -> bool:
    if io.sha256(local) == expected:
        return True
    # Старые ZIP и прежние рабочие места хранят абсолютные пути в конфигурациях и журналах.
    # Разрешаем только прямое совпадение оригинала с его собственной очищенной копией.
    converted = portable(local.name, local)
    if converted is not None:
        return hashlib.sha256(converted).hexdigest() == expected
    converted = portable(local.name, remote)
    return converted is not None and local.read_bytes() == converted


def check_run(existing: Path, incoming: dict[str, Path], inputs: dict, manifest: dict, prefix: str) -> None:
    """Все файлы готового расчёта неизменяемы, кроме пересериализации перенаправленных входов."""
    have = {p.relative_to(existing).as_posix(): p for p in existing.rglob("*") if p.is_file()}
    for name in sorted(set(have) | set(incoming)):
        if name in have and name in incoming:
            if name == "inputs.json":
                try:
                    if json.loads(have[name].read_text(encoding="utf-8")) == inputs:
                        continue
                except (ValueError, OSError):
                    pass
            elif same_file(have[name], incoming[name], manifest[f"{prefix}/{name}"]["sha256"]):
                continue
        raise SectionError(f"у существующего расчёта {existing.name} отличается или отсутствует файл {name}", 409)


def check_logs(workspace: Path, job: str, attempts: dict[str, str], files: dict[str, Path], manifest: dict, *, legacy: bool) -> None:
    here = {p.name.split(".")[1]: p for p in (workspace / "state" / "logs").glob(f"{job}.*.log") if p.is_file()}
    for n in sorted(set(attempts) if legacy else set(here) | set(attempts)):
        if n not in here or n not in attempts or not same_file(here[n], files[attempts[n]], manifest[attempts[n]]["sha256"]):
            raise SectionError(f"у существующего расчёта {job} отличается или отсутствует журнал попытки {n}", 409)
