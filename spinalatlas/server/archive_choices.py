"""Развилки истории разметки. Решение привязано к двум конкретным версиям."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .sections import SectionError, content, write_json

MAX_CHOICES = 8192
HISTORY = re.compile(r"^(gray|points|control|borders|conclusion)-\d{4,}-[0-9a-f]{8}\.json$")


def version_key(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _revision(d: dict) -> int | None:
    rev = d.get("revision")
    if rev is not None and (type(rev) is not int or rev < 0):
        raise SectionError("некорректный номер версии разметки", 422)
    return rev


def _summary(d: dict) -> dict:
    stamp = d.get("updated_at")
    return {"author": str(d.get("author") or "")[:100], "updated_at": stamp if type(stamp) in (float, int) else None,
            "note": str(d.get("note") or "")[:300], "level": str(d.get("level") or "")[:24], "job": str(d.get("job") or "")[:32],
            "status": str(d.get("status") or "")[:80], "count": len(d.get("points") or d.get("xy") or d.get("lines") or []),
            "areas": len(d.get("areas") or [])}


def _history_row(folder: Path, kind: str, d: dict) -> Path:
    text = json.dumps(d, ensure_ascii=False, indent=1)
    return folder / f"{kind}-{_revision(d) or 0:04d}-{hashlib.sha256(text.encode()).hexdigest()[:8]}.json"


def _keep(path: Path, data: dict) -> None:
    if path.exists():
        if json.loads(path.read_text(encoding="utf-8")) != data:
            raise SectionError(f"не совпали данные одноимённой версии в истории разметки {path.name}", 409)
    else:
        write_json(path, data)


def _continues(versions: list[dict], current: dict) -> bool:
    # Совпадения координат мало. После прежнего объединения в истории могут оказаться
    # две версии с тем же номером. По такой истории нельзя установить родителя.
    peers = [d for d in versions if _revision(d) == _revision(current)]
    return bool(peers) and all(d == current for d in peers)


def _same(x: dict, y: dict) -> bool:
    return content(x) == content(y) and (x.get("note") or "") == (y.get("note") or "")


class Choices:
    def __init__(self, st, resolutions: dict[str, str], inspect: str | None):
        self.st = st
        self.resolutions = resolutions
        self.inspect = inspect
        self.details: dict | None = None
        self.conflicts: list[dict] = []

    def choose(self, uid: str, sid: str, name: str, kind: str, current: dict, incoming: dict) -> bool:
        """True — взять входящую. Во время просмотра неподтверждённая развилка сохраняет текущую."""
        key = version_key({"uid": uid, "kind": kind, "current": current, "incoming": incoming})
        receipt = Path("state") / "import_choices" / f"{key}.json"
        if (self.st.existing / receipt).is_file():
            return False
        rev, other = _revision(current), _revision(incoming)
        reason = "note" if content(current) == content(incoming) else "parallel" if rev == other and rev is not None else "divergent"
        self.conflicts.append({"key": key, "id": sid, "name": name, "kind": kind, "current": rev, "incoming": other, "reason": reason,
                               "current_summary": _summary(current), "incoming_summary": _summary(incoming)})
        if len(self.conflicts) > MAX_CHOICES:
            raise SectionError("слишком много одновременных конфликтов, перенесите проекты по отдельности", 422)
        if self.inspect == key:
            self.details = {"current": current, "incoming": incoming}
        if self.resolutions.get(key) == "current":
            # Обе исходные записи остаются в истории. Повтор того же выбора больше не запрашиваем.
            write_json(self.st.workspace / receipt, {"key": key, "choice": "current"})
        return self.resolutions.get(key) == "incoming"

    def finish(self, report: dict, preview: bool) -> None:
        expected = {item["key"] for item in self.conflicts}
        if self.inspect is not None:
            if self.details is None:
                raise SectionError("версии изменились, повторите просмотр архива", 409)
            report["inspect"] = self.details
        if not preview and set(self.resolutions) != expected:
            raise SectionError("выберите версию для каждой разметки, при изменении данных повторите просмотр архива", 409)
        report["conflicts"] = self.conflicts if preview else []

    def merge(self, sid: str, section: dict, kind: str, old: dict | None, incoming: dict, history: list[dict], notes: list[str]) -> bool:
        """Однозначное продолжение определяется точной версией в истории, не временем компьютера."""
        folder = self.st.workspace / "annotations" / sid
        prior = _revision(incoming) or 0
        if old is None:
            write_json(folder / f"{kind}.json", incoming)
            _keep(_history_row(folder / "history", kind, incoming), incoming)
            return True
        local = _revision(old) or 0
        if _same(old, incoming):
            return False
        # История в подготовительном каталоге уже содержит и входящую ветку.
        original = self.st.existing / "annotations" / sid / "history"
        if prior < local and any(json.loads(p.read_text(encoding="utf-8")) == incoming for p in original.glob(f"{kind}-*.json")):
            notes.append(f"{section['name']}: здесь разметка новее, чем в архиве, оставлена своя ({kind})")
            return False
        follows = prior > local and _continues(history, old)
        # У ранних установок могла быть активная запись без отдельной копии в history.
        _keep(_history_row(folder / "history", kind, old), old)
        _keep(_history_row(folder / "history", kind, incoming), incoming)
        if not follows and not self.choose(section["uid"], sid, section["name"], kind, old, incoming):
            return False
        if follows:
            write_json(folder / f"{kind}.json", incoming)
            notes.append(f"{section['name']}: продолжена общая история разметки ({kind}, версия {prior})")
        else:
            body = {**content(incoming), **({"note": incoming["note"]} if incoming.get("note") else {})}
            self.st.sections.save_annotation(sid, kind, body, str(incoming.get("author") or "из архива"), local)
        return True

    def atlas(self, pid: str, old: dict, incoming: dict) -> bool:
        if self.choose(pid, pid, pid, "atlas", old, incoming):
            return True
        path = self.st.workspace / "atlas_edits" / "history" / f"{pid}-incoming-{version_key(incoming)}.json"
        _keep(path, incoming)
        return False


def histories(files: dict[str, Path], folder: Path) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {}
    for name, path in files.items():
        head, _, base = name.partition("/")
        if head == "history" and (match := HISTORY.fullmatch(base)):
            d = json.loads(path.read_text(encoding="utf-8"))
            _revision(d)
            target = folder / "history" / base
            if target.is_file():
                _keep(target, d)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(path.read_bytes())
            groups.setdefault(match[1], []).append(d)
    return groups
