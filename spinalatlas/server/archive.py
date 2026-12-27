"""Перенос проектов и правок атласа между установками одним архивом .zip.

В архиве лежат обычные файлы в папках с понятными именами, а manifest.json говорит, что есть что, и хранит контрольные суммы.
При загрузке ничего своего не теряется: снимок узнаётся по содержимому, разметка добавляется новой версией, результаты — рядом с прежними.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
import zipfile
from pathlib import Path, PurePosixPath

from pydantic import ValidationError

from .. import __version__, tasks
from .._build import build
from ..core import io
from ..orchestrator.store import replace_dir
from .projects import ProjectMeta
from .routes.jobs import Borders
from .routes.sections import Conclusion, Gray, Points
from .sections import Meta as SectionMeta
from .sections import SectionError, content, identity, write_json

FORMAT, SCHEMA = "spinalatlas-archive", 3  # 2 — возраст животного, 3 — постоянные идентификаторы и граф расчётов
MANIFEST = "manifest.json"
KINDS = {"gray": Gray, "points": Points, "control": Points, "borders": Borders, "conclusion": Conclusion}
TYPES = ("section.", "cells.segment")
HISTORY = re.compile(r"^(gray|points|control|borders|conclusion)-\d{4,}-[0-9a-f]{8}\.json$")
JOB = re.compile(r"^[0-9a-f]{16}$")
SNAPSHOT = re.compile(r"^[0-9a-f]{16}\.json$")
PACKED = (".jpg", ".jpeg", ".png", ".npz")  # сжимать ещё раз бесполезно
ROW = ("id", "type", "title", "params", "depends_on", "section", "created_by", "created_at", "started_at", "finished_at", "attempt", "worker_name", "result", "extra")


def safe(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", name).strip(" .")[:60].strip(" .") or "без имени"


def dependencies(j: dict) -> list[str]:
    """Источники карты и точного повтора. Ссылка after указывает лишь предыдущую версию."""
    refs = set(j.get("depends_on") or [])
    for v in (j["params"].get("base"), (j.get("extra") or {}).get("repeat_of")):
        if v:
            refs.add(v)
    for v in j["params"].values():
        if isinstance(v, str) and (match := re.match(r"^runs/([0-9a-f]{16})/", v)):
            refs.add(match[1])
    return sorted(refs)


def needed(jobs: list[dict], accepted: set[str], *, all_runs: bool = False) -> list[dict]:
    """Последний и принятый результат каждого среза и всё, из чего они получены."""
    by = {j["id"]: j for j in jobs}
    latest = {}
    for j in jobs:  # новые первыми
        if j["type"].startswith("section.") and not j["extra"].get("repeat_of"):
            latest.setdefault(j["section"], j["id"])
    todo = list(accepted | (set(by) if all_runs else set(latest.values())))
    keep = set()
    while todo:
        i = todo.pop()
        if i in keep:
            continue
        keep.add(i)
        if i not in by:
            raise SectionError(f"неполная история: нет принятого или исходного расчёта {i}", 409)
        todo += dependencies(by[i])
    return [j for j in jobs if j["id"] in keep]


def pack(st, out: Path, projects: list[dict], jobs: list[dict], author: str, tables: dict[str, str], atlas: bool = False, about: str = "") -> dict:
    """Пишет архив. jobs — готовые расчёты, которые в него войдут; tables — таблицы для людей по id проекта."""
    m: dict = {"format": FORMAT, "schema": SCHEMA, "about": about, "created_at": time.time(), "created_by": author, "program": {"version": __version__, "build": build()},
               "projects": [], "sections": [], "jobs": [], "snapshots": [], "atlas": [], "files": {}}
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
        def put(p: Path, at: str) -> str:
            z.write(p, at, zipfile.ZIP_STORED if p.suffix.lower() in PACKED else None)
            m["files"][at] = {"size": p.stat().st_size, "sha256": io.sha256(p)}
            return at

        def tree(root: Path, at: str) -> None:
            for p in sorted(root.rglob("*")) if root.is_dir() else []:
                if p.is_file():
                    put(p, f"{at}/{p.relative_to(root).as_posix()}")
        mine = {p["id"]: p["uid"] for p in projects}
        for p in projects:
            at = f"проекты/{safe(p['name'])} ({p['id']})"
            tree(st.projects.root / p["id"], at)
            if p["id"] in tables:
                csv = tables[p["id"]].encode("utf-8")
                z.writestr(f"{at}/итоги.csv", csv)
                m["files"][f"{at}/итоги.csv"] = {"size": len(csv), "sha256": hashlib.sha256(csv).hexdigest()}
            m["projects"].append({"id": p["id"], "uid": p["uid"], "name": p["name"], "path": at})
        sections = {q["id"]: q for q in st.sections.all() if q["project"] in mine}
        for s in sections.values():
            at = f"срезы/{safe(s['name'])} ({s['id']})"
            tree(st.sections.root / s["id"], f"{at}/снимок")
            tree(st.workspace / "annotations" / s["id"], f"{at}/разметка")
            if m["files"].get(f"{at}/снимок/{s['file']}", {}).get("sha256") != s["sha256"]:
                raise SectionError(f"не совпадает контрольная сумма снимка «{s['name']}»", 409)
            m["sections"].append({"id": s["id"], "uid": s["uid"], "name": s["name"], "project": s["project"], "project_uid": mine[s["project"]], "sha256": s["sha256"], "path": at})
        for j in jobs:
            if j["section"] not in sections or not st.results.matches(j["id"], sections[j["section"]]):
                raise SectionError(f"не подтверждена связь расчёта {j['id']} со снимком: проверьте сохранённые входы", 409)
            at = f"расчёты/{safe(j['title'])} ({j['id']})"
            run = st.workspace / "runs" / j["id"]
            output = "cells.npz" if j["type"] == "cells.segment" else "result.json"
            if not (run / output).is_file():
                raise SectionError(f"неполная история: у расчёта {j['id']} нет {output}", 409)
            tree(run, at)
            logs = {}
            for attempt in range(1, int(j.get("attempt") or 1) + 1):
                log = st.workspace / "state" / "logs" / f"{j['id']}.{attempt}.log"
                if log.is_file():
                    logs[str(attempt)] = put(log, f"журналы/{log.name}")
            row = {k: j.get(k) for k in ROW} | {"params": {k: v for k, v in j["params"].items() if v is not None}}  # пустого не пишем: прежняя сборка не знает новых имён
            m["jobs"].append({**row, "path": at, "section_uid": sections[j["section"]]["uid"],
                              "log": logs.get(str(j.get("attempt") or 1)), "logs": logs, "dependencies": dependencies(j)})
        for rel in sorted({j["params"].get("atlas") for j in jobs} - {None}):
            if rel.startswith("atlas_edits/snapshots/") and not (st.workspace / rel).is_file():
                raise SectionError(f"неполная история: нет снимка атласа {rel}", 409)
            if rel.startswith("atlas_edits/snapshots/"):
                m["snapshots"].append(put(st.workspace / rel, f"атлас/для расчётов/{Path(rel).name}"))
        if atlas:
            for p in sorted((st.workspace / "atlas_edits").glob("*.json")):
                m["atlas"].append({"id": p.stem, "path": put(p, f"атлас/правки/{p.name}")})
        z.writestr(MANIFEST, json.dumps(m, ensure_ascii=False, indent=1))
    return m


class Unpacked:
    """Архив, распакованный во временную папку под короткими именами. Каждый файл сверен с манифестом."""

    def __init__(self, archive: Path, folder: Path):
        self.dir, self.files = folder, {}
        try:
            z = zipfile.ZipFile(archive)
        except zipfile.BadZipFile as e:
            raise SectionError("это не архив .zip", 422) from e
        with z:
            try:
                info = z.getinfo(MANIFEST)
                if info.file_size > 200 << 20:
                    raise SectionError("манифест архива слишком велик", 422)
                self.m = json.loads(z.read(info).decode("utf-8"))
            except (KeyError, ValueError) as e:
                raise SectionError("в архиве нет manifest.json: он создан не SpinalAtlas", 422) from e
            if not isinstance(self.m, dict) or self.m.get("format") != FORMAT:
                raise SectionError("архив создан не SpinalAtlas", 422)
            if type(self.m.get("schema")) is not int or self.m["schema"] < 1:
                raise SectionError("неизвестная версия формата архива", 422)
            if self.m["schema"] > SCHEMA:
                raise SectionError("архив создан более новой сборкой: обновите программу", 422)
            names = {i.filename: i for i in z.infolist()}
            listed = self.m.get("files") or {}
            total = sum(int(f["size"]) for f in listed.values())
            if 2 * total + (1 << 30) > shutil.disk_usage(folder).free:
                raise SectionError(f"не хватит места: для проверки и переноса нужно {2 * total / 1e9:.1f} ГБ и резерв в 1 ГБ", 507)
            for n, (name, f) in enumerate(listed.items()):
                at = PurePosixPath(name)
                if name not in names or names[name].file_size != f["size"] or at.is_absolute() or ".." in at.parts:
                    raise SectionError(f"архив повреждён: {name}", 422)
                p, h, size = folder / f"{n:06d}", hashlib.sha256(), 0
                with z.open(name) as src, open(p, "wb") as dst:
                    while block := src.read(1 << 20):
                        size += len(block)
                        if size > f["size"]:
                            break
                        h.update(block)
                        dst.write(block)
                if size != f["size"] or h.hexdigest() != f["sha256"]:
                    raise SectionError(f"архив повреждён: {name}", 422)
                self.files[name] = p

    def under(self, path: str) -> dict[str, Path]:
        head = path.rstrip("/") + "/"
        return {k[len(head):]: p for k, p in self.files.items() if k.startswith(head)}

    def json(self, path: str) -> dict:
        d = json.loads(self.files[path].read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            raise ValueError(path)
        return d


def _inventory(a: Unpacked) -> None:
    """Проверяем связи до подготовки изменений. В старых архивах нет постоянных ключей."""
    m = a.m
    for key in ("projects", "sections", "jobs", "atlas"):
        if not isinstance(m[key], list) or len({entry["id"] for entry in m[key]}) != len(m[key]):
            raise SectionError(f"неверный список или повторяющиеся записи: {key}", 422)
    if not isinstance(m["snapshots"], list):
        raise SectionError("неверный список снимков атласа", 422)
    for key, kind, rel in (("projects", "project", "project.json"), ("sections", "section", "снимок/section.json")):
        seen = set()
        for item in m[key]:
            d = a.json(f"{item['path']}/{rel}")
            uid = identity(kind, item["id"], d)
            if uid in seen or (m["schema"] >= 3 and item.get("uid") != uid):
                raise SectionError(f"неоднозначный идентификатор: {item['name']}", 422)
            item["uid"] = uid
            seen.add(uid)
    projects = {p["id"]: p for p in m["projects"]}
    sections = {s["id"]: s for s in m["sections"]}
    jobs = {j["id"]: j for j in m["jobs"]}
    images = {}
    for s in sections.values():
        d = a.json(f"{s['path']}/снимок/section.json")
        images[s["id"]] = f"images/{s['id']}/{d['file']}"
        if s["project"] != d["project"] or (m["schema"] >= 3 and s["project_uid"] != projects[s["project"]]["uid"]):
            raise SectionError(f"у среза «{s['name']}» не совпадает проект", 422)
        if s["sha256"] != d["sha256"] or m["files"][f"{s['path']}/снимок/{d['file']}"]["sha256"] != d["sha256"]:
            raise SectionError(f"не совпадает снимок среза «{s['name']}»", 422)
        rel = f"{s['path']}/разметка/conclusion.json"
        if rel in a.files and (job := a.json(rel).get("job")):
            if job not in jobs or jobs[job]["section"] != s["id"] or not jobs[job]["type"].startswith("section."):
                raise SectionError(f"нет принятой карты {job} для среза «{s['name']}»", 422)
    for rel in m["snapshots"]:
        name = PurePosixPath(rel).name
        if not SNAPSHOT.fullmatch(name) or name[:16] != m["files"][rel]["sha256"][:16]:
            raise SectionError(f"неверный снимок атласа {name}", 422)
    for job, j in jobs.items():
        s = sections[j["section"]]
        if not JOB.fullmatch(job) or not j["type"].startswith(TYPES):
            raise SectionError(f"неподдерживаемый расчёт {job}", 422)
        try:
            tasks.get(j["type"]).params.model_validate(j["params"])
        except (KeyError, ValidationError) as e:
            raise SectionError(f"параметры расчёта {job} не подходят этой сборке: {str(e)[:200]}", 422) from e
        deps = dependencies(j)
        if m["schema"] >= 3 and (j["section_uid"] != s["uid"] or j["dependencies"] != deps):
            raise SectionError(f"противоречие в описании расчёта {job}", 422)
        if any(dep not in jobs or jobs[dep]["section"] != s["id"] or dep == job for dep in deps):
            raise SectionError(f"нет исходного расчёта для {job} на том же срезе", 422)
        at = j["path"]
        output = "cells.npz" if j["type"] == "cells.segment" else "result.json"
        if f"{at}/{output}" not in a.files or f"{at}/inputs.json" not in a.files:
            raise SectionError(f"у расчёта {job} не хватает результата или сохранённых входов", 422)
        used = a.json(f"{at}/inputs.json")
        specimen = used["params"].get("specimen")
        image = images[s["id"]]
        if (used["type"] != j["type"] or used["files"]["image"]["sha256"] != s["sha256"] or
                used["files"]["image"]["path"] != image or j["params"]["image"] != image or
                specimen != j["params"].get("specimen") or specimen and (specimen["uid"] != s["uid"] or specimen["sha256"] != s["sha256"])):
            raise SectionError(f"входы расчёта {job} не относятся к этому срезу", 422)
        for f in used["files"].values():
            if f.get("copy") and m["files"][f"{at}/{f['copy']}"]["sha256"] != f["sha256"]:
                raise SectionError(f"в архиве изменены входы расчёта {job}", 422)
        for rel in (j.get("logs") or {}).values():
            if rel not in a.files:
                raise SectionError(f"отсутствует журнал расчёта {job}", 422)


def unpack(archive: Path, folder: Path) -> Unpacked:
    try:
        data = Unpacked(archive, folder)
        _inventory(data)
        return data
    except SectionError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, zipfile.BadZipFile) as e:
        raise SectionError(f"архив повреждён или неполон: {str(e)[:200]}", 422) from e


def place(st, a: Unpacked, author: str) -> tuple[dict, list[dict]]:
    out: dict = {"about": str(a.m.get("about") or ""), "projects": [], "sections": [], "jobs": 0, "known_jobs": 0, "atlas": [], "notes": []}
    present = {s["uid"]: s for s in st.sections.all()}
    hashes = {s["sha256"]: s for s in present.values()}
    projects = {p["uid"]: p for p in st.projects.all()}
    names = {p["name"].casefold() for p in projects.values()}
    if a.m["schema"] < 3:
        out["notes"].append("Старый формат архива. Постоянные номера восстановлены по исходным записям.")
    where: dict[str, str] = {}  # срез в архиве → срез здесь
    homes: dict[str, str] = {}
    for p in a.m["projects"]:
        d = a.json(f"{p['path']}/project.json")
        old = projects.get(p["uid"])
        if old is None:
            title = name = d["name"].strip()
            n = 1
            while name.casefold() in names:
                n += 1
                suffix = f" ({n})"
                name = title[:120-len(suffix)] + suffix
            if name != title:
                out["notes"].append(f"Название «{title}» уже занято. Для другого животного выделен проект «{name}».")
            names.add(name.casefold())
            meta = ProjectMeta.model_validate({**{k: d[k] for k in ProjectMeta.model_fields if k in d}, "name": name})
            old = st.projects.add(meta, str(d.get("created_by") or author), d.get("created_at"), uid=p["uid"])
            out["projects"].append({"id": old["id"], "name": old["name"], "state": "new"})
        else:
            if any((old.get(k) or "").strip().casefold() != (d.get(k) or "").strip().casefold() for k in ("animal", "species", "sex", "age_group", "age", "group")):
                raise SectionError(f"совпал идентификатор проекта «{old['name']}», но сведения о животном различаются", 409)
            out["projects"].append({"id": old["id"], "name": old["name"], "state": "known"})
        homes[p["id"]] = old["id"]
    for s in a.m["sections"]:
        d = a.json(f"{s['path']}/снимок/section.json")
        known = s["uid"] in present
        if known:
            here = present[s["uid"]]
            if here["sha256"] != s["sha256"] or here["project"] != homes[s["project"]]:
                raise SectionError(f"у среза «{s['name']}» с таким номером другой снимок или проект", 409)
            if not (st.existing / here["image"]).is_file() or io.sha256(st.existing / here["image"]) != s["sha256"]:
                raise SectionError(f"здешний снимок «{here['name']}» изменился, перенос остановлен", 409)
        else:
            if s["sha256"] in hashes:
                raise SectionError(f"этот снимок уже есть под другим постоянным номером: «{hashes[s['sha256']]['name']}». Проверьте происхождение среза", 409)
            image = a.files[f"{s['path']}/снимок/{d['file']}"]
            meta = SectionMeta.model_validate({**{k: d[k] for k in SectionMeta.model_fields if k in d}, "project": homes[s["project"]]})
            here = st.sections.add(image, str(d["original_name"]), meta, str(d.get("created_by") or author), uid=s["uid"])
            if here["sha256"] != s["sha256"]:
                raise SectionError(f"снимок «{s['name']}» не тот, что описан в архиве", 422)
            p = st.sections.root / here["id"] / "section.json"
            write_json(p, {**json.loads(p.read_text(encoding="utf-8")), "created_at": float(d.get("created_at") or time.time()), **({"scale_from": "файл"} if d.get("scale_from") else {})})
        where[s["id"]] = here["id"]
        out["sections"].append({"id": here["id"], "name": here["name"], "state": "known" if known else "new", "marks": _marks(st, a, s, here["id"], known, out["notes"])})
    for p in a.m["projects"]:
        order = f"{p['path']}/series.json"
        if order in a.files:
            current = st.projects.series(homes[p["id"]])
            series = [where[i] for i in a.json(order)["order"] if i in where]
            if len(series) != len(a.json(order)["order"]):
                out["notes"].append(f"В порядке серии «{p['name']}» пропущены отсутствующие срезы.")
            if not current["revision"]:
                st.projects.save_series(homes[p["id"]], series, author, 0)
            elif current["order"] != series:
                out["notes"].append(f"Сохранён местный порядок серии «{p['name']}».")
    for rel in a.m["snapshots"]:
        name, text = PurePosixPath(rel).name, a.files[rel].read_bytes()
        to = st.workspace / "atlas_edits" / "snapshots" / name
        if SNAPSHOT.match(name) and hashlib.sha256(text).hexdigest()[:16] == name[:16] and not to.exists():
            to.parent.mkdir(parents=True, exist_ok=True)
            to.write_bytes(text)
    rows = _runs(st, a, where, author, out)
    for e in a.m["atlas"]:
        out["atlas"].append({"id": e["id"], "state": st.atlas.adopt(e["id"], a.json(e["path"]))})
    return out, rows


def _marks(st, a: Unpacked, s: dict, sid: str, known: bool, notes: list[str]) -> list[str]:
    """Разметка среза. Своя не затирается: чужая становится новой версией, а если своя новее — остаётся своя."""
    files, done = a.under(f"{s['path']}/разметка"), []
    folder = st.workspace / "annotations" / sid
    for kind, model in KINDS.items():
        if f"{kind}.json" not in files:
            continue
        d = a.json(f"{s['path']}/разметка/{kind}.json")
        try:
            model.model_validate(content(d))
        except ValidationError:
            notes.append(f"{s['name']}: разметка «{kind}» в архиве испорчена, пропущена")
            continue
        old = st.sections.annotation(sid, kind) if known else None
        if old is None or not old.get("revision"):
            write_json(folder / f"{kind}.json", d)
            st.sections.freeze(sid, kind)
        elif content(old) == content(d):
            continue
        elif (old.get("updated_at") or 0) >= (d.get("updated_at") or 0):
            notes.append(f"{s['name']}: здесь разметка новее, чем в архиве, оставлена своя ({kind})")
            continue
        else:
            st.sections.save_annotation(sid, kind, {**content(d), **({"note": d["note"]} if d.get("note") else {})}, str(d.get("author") or "из архива"), old["revision"])
        done.append(kind)
    for name, p in files.items():
        head, _, base = name.partition("/")
        if head == "history" and HISTORY.match(base) and not (folder / "history" / base).exists():
            (folder / "history").mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, folder / "history" / base)
    return done


def _runs(st, a: Unpacked, where: dict[str, str], author: str, out: dict) -> list[dict]:
    def here(v):
        """Путь к файлу среза: здесь у среза может быть другой номер."""
        if isinstance(v, str) and (q := re.match(r"^(images|annotations)/([a-z0-9-]+)/(.+)$", v)) and q[2] in where:
            return f"{q[1]}/{where[q[2]]}/{q[3]}"
        return v
    rows = []
    for j in a.m["jobs"]:
        to = st.workspace / "runs" / j["id"]
        existing = st.existing / "runs" / j["id"]
        d = a.json(f"{j['path']}/inputs.json")
        d["params"] = {k: here(v) for k, v in d["params"].items()}
        for f in d["files"].values():
            f["path"] = here(f.get("path"))
        if existing.exists():
            inputs = existing / "inputs.json"
            output = "cells.npz" if j["type"] == "cells.segment" else "result.json"
            if (not inputs.is_file() or json.loads(inputs.read_text(encoding="utf-8")) != d or
                    not (existing / output).is_file() or io.sha256(existing / output) != a.m["files"][f"{j['path']}/{output}"]["sha256"]):
                raise SectionError(f"у существующего расчёта {j['id']} другие входы или результаты", 409)
            st.known.setdefault(where[j["section"]], {})[j["id"]] = j["type"]
            out["known_jobs"] += 1
            continue
        work = st.workspace / "runs" / ".work" / f"import-{j['id']}"
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        for name, p in a.under(j["path"]).items():
            if "\\" in name or ":" in name or ".." in PurePosixPath(name).parts:
                raise SectionError(f"недопустимое имя файла: {name}", 422)
            (work / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, work / name)
        write_json(work / "inputs.json", d)
        replace_dir(work, to)
        logs = j.get("logs") or ({str(j.get("attempt") or 1): j["log"]} if j.get("log") else {})
        for attempt, path in logs.items():
            folder = st.workspace / "state" / "logs"
            folder.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(a.files[path], folder / f"{j['id']}.{int(attempt)}.log")
        rows.append({**{k: j.get(k) for k in ROW}, "section": where[j["section"]], "params": {k: here(v) for k, v in j["params"].items()}, "created_by": author,
                     "extra": {**(j.get("extra") or {}), "imported": {"by": author, "at": time.time(), "from": str(j.get("created_by") or "")}}})
    out["jobs"] = len(rows)
    return sorted(rows, key=lambda r: r["created_at"] or 0)
