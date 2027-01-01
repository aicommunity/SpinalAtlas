"""Результаты расчётов: из чего получены, не изменились ли с тех пор входы, совпал ли повтор."""
from __future__ import annotations

import json
import zipfile
from functools import lru_cache
from pathlib import Path

import numpy as np

from ..core import compare, io, map_quality, neurons, section_edit
from ..core.paths import use_workspace
from ..core.regions import current_edits
from ..core.segments import about
from ..orchestrator.store import QueueError
from ..tasks.inputs import ATLAS, FILE, IMAGE, used_resources
from .projects import AGES, Projects
from .sections import SectionError, Sections, content

_UNSET = object()


@lru_cache(256)
def _frozen(run: Path, stamp: float) -> tuple[dict, dict, dict]:
    """Описание входов, разметка из копий и правки атласа для позиций, из которых построена карта. Готовый результат не меняется."""
    d = json.loads((run / FILE).read_text(encoding="utf-8"))
    copies = {k: json.loads((run / f["copy"]).read_text(encoding="utf-8")) for k, f in d["files"].items() if f.get("copy", "").endswith(".json")}
    edits = copies.pop(ATLAS, {})
    try:
        used = list(json.loads((run / "result.json").read_text(encoding="utf-8"))["candidates"])
    except (OSError, ValueError, KeyError):
        used = []
    return d, copies, {i: edits.get(i) for i in used}


@lru_cache(8)
def _base(run: Path, stamp: float) -> section_edit.Base:
    return section_edit.load(run / "contours.geojson", run / "result.json")


@lru_cache(1024)
def _image_hash(path: Path, size: int, modified: int, changed: int) -> str:
    return io.sha256(path)


class Results:
    def __init__(self, workspace: Path, sections: Sections, projects: Projects):
        self.ws, self.sections, self.projects = Path(workspace), sections, projects

    def folder(self, job_id: str) -> Path:
        return self.ws / "runs" / job_id

    def frozen(self, job_id: str) -> tuple[dict, dict, dict] | None:
        """None — расчёт сделан сборкой, которая входы ещё не записывала."""
        p = self.folder(job_id) / FILE
        return _frozen(p.parent, p.stat().st_mtime) if p.is_file() else None

    def edits(self) -> dict:
        with use_workspace(self.ws):
            return current_edits()

    def specimen(self, section: dict) -> dict:
        p = self.projects.get(section["project"])
        return {"uid": section["uid"], "project_uid": p["uid"], "sha256": section["sha256"],
                "stain": section["stain"], "animal": p.get("animal", ""), "species": p.get("species", "").strip().casefold(),
                "age_group": p.get("age_group", ""), "age_days": p.get("age_days"), "age": p.get("age", "")}

    def matches(self, job_id: str, section: dict) -> bool:
        """Имя папки и совпадающие пиксели без идентификатора среза не доказывают тождество."""
        try:
            got = self.frozen(job_id)
            if got is None:
                return False
            data = got[0]
            before = data["params"].get("specimen")
            if not before or before.get("uid") != section["uid"] or before.get("sha256") != section["sha256"]:
                return False
            if data["files"][IMAGE]["sha256"] != section["sha256"]:
                return False
            path = self.ws / section["image"]
            stat = path.stat()
            return _image_hash(path, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns) == section["sha256"]
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def supported(self, section: dict) -> bool:
        return self.specimen(section)["species"] == about()["species"].casefold()

    def age(self, section: dict) -> str | None:
        """Возраст животного из проекта, если он меняет расчёт. Поправка измерена на кошках, поэтому для другого вида её нет."""
        try:
            p = self.projects.get(section["project"])
        except SectionError:
            return None
        cat = (p.get("species") or "").strip().casefold() == about()["species"].casefold()
        if not cat:
            return None
        if p.get("age_group") in AGES:
            return p["age_group"]
        if p.get("age_days") is not None:
            return "adult" if int(p["age_days"]) >= 180 else "young"
        return None

    def age_days(self, section: dict) -> int | None:
        """Точный постнатальный возраст в днях для кошки (уточняет гладкую кривую GM/WM в v2)."""
        try:
            p = self.projects.get(section["project"])
        except SectionError:
            return None
        cat = (p.get("species") or "").strip().casefold() == about()["species"].casefold()
        return int(p["age_days"]) if cat and p.get("age_days") is not None else None

    def exclusion(self, job_id: str, section: dict, level: str | None = None, edits: dict | None = None, *, stale=_UNSET) -> str:
        """Единый допуск в заключение, совместную оценку и аналитические выгрузки."""
        try:
            if not self.supported(section):
                return "для этого вида нет проверенной модели переноса"
            stale_val = self.stale(job_id, section, edits) if stale is _UNSET else stale
            if stale_val is None:
                return "не подтверждены входы прежнего расчёта"
            if stale_val:
                return "изменились входы расчёта, пересчитайте карту"
            task = self.frozen(job_id)[0]
            if task["type"] == "section.borders":
                task = self.frozen(task["params"]["base"])[0]
            expected = {"section.myelin": "myelin", "section.neurons": "neun"}.get(task["type"])
            if not expected or expected != section["stain"]:
                return "окраска среза не соответствует расчёту, уточните окраску и запустите подходящий расчёт"
            result = json.loads((self.folder(job_id) / "result.json").read_text(encoding="utf-8"))
            if reason := map_quality.saved_reason(result, self.folder(job_id) / "contours.geojson"):
                return reason
            position = result.get("position")
            used = position.split("_")[0] if position else result["level"]["best_segment"]
            if level and level != used:
                return f"карта рассчитана для {used}, пересчитайте её для {level}"
            if not used or not result.get("regions"):
                return "нет проверяемой карты областей"
        except (OSError, KeyError, ValueError, TypeError):
            return "не удалось подтвердить данные расчёта"
        return ""

    def stale(self, job_id: str, section: dict, edits: dict | None = None) -> list[dict] | None:
        """Что изменилось после расчёта. Пустой список — результат свежий, None — входы не записаны."""
        got = self.frozen(job_id)
        if got is None:
            return None
        d, copies, atlas = got
        if not self.matches(job_id, section):
            return [{"what": "image"}]
        p, out = d["params"], []
        before = p.get("specimen")
        if not before or not d.get("resources") or not d.get("age_source"):
            return None
        if d["resources"] != used_resources(d["type"], p):
            out.append({"what": "resources"})
        current = self.specimen(section)
        for key in ("project_uid", "animal", "species", "age_group", "age_days", "stain"):
            if before.get(key) != current[key]:
                out.append({"what": key, "was": before.get(key), "now": current[key]})
        if d["type"] == "section.borders":
            base = self.frozen(p["base"])
            if not base or base[0]["type"] not in ("section.myelin", "section.neurons"):
                return None
            previous = self.stale(p["base"], section, edits)
            if previous is None:
                return None
            tracked = {"um_per_px", *(r["what"] for r in out)}
            out += [q for q in previous if q["what"] not in tracked]
            now = self.sections.annotation(section["id"], "borders")
            if now and now["job"] == p["base"] and content(now) != content(copies["borders"]):
                out.append({"what": "borders", "was": copies["borders"].get("revision"), "now": now.get("revision")})
            return out + ([{"what": "um_per_px", "was": p["um_per_px"], "now": section["um_per_px"]}] if p["um_per_px"] != section["um_per_px"] else [])
        for k in ("quarter_turns", "um_per_px"):
            if k in p and p[k] != section[k]:
                out.append({"what": k, "was": p[k], "now": section[k]})
        for kind in ("gray", "points"):
            if kind not in p or (kind == "points" and not p[kind]):
                continue
            now = self.sections.annotation(section["id"], kind)
            if content(copies.get(kind)) != content(now):
                out.append({"what": kind, "was": (copies.get(kind) or {}).get("revision"), "now": (now or {}).get("revision")})
        if atlas:
            edits = self.edits() if edits is None else edits
            if moved := [i for i, was in atlas.items() if edits.get(i) != was]:
                out.append({"what": ATLAS, "positions": moved})
        return out

    def repeat(self, job: dict) -> dict:
        """Задача с теми же входами. Файлы берутся из копий рядом с результатом, поэтому новые правки её не касаются."""
        got = self.frozen(job["id"])
        if job["state"] != "done" or got is None:
            raise QueueError("у этого расчёта не записаны входы: он сделан прежней сборкой, точно повторить его нельзя" if job["state"] == "done" else "повторить с теми же входами можно только готовый расчёт", 409)
        if job.get("section"):
            try:
                current = self.sections.get(job["section"])
            except SectionError:
                current = None
            if not current or not self.matches(job["id"], current):
                raise QueueError("снимок с тех пор удалён или заменён: повторить расчёт нельзя", 409)
        d, params = got[0], dict(got[0]["params"])
        if d["type"] in ("section.myelin", "section.neurons", "section.borders"):
            # Версию определяют фактические входы, в том числе у повторов, а не вновь провалидированная заявка очереди.
            params.setdefault("map_version", None)
        if d["type"] in ("section.myelin", "section.neurons"):
            params.setdefault("research_version", None)
        if job.get("section") and (not params.get("specimen") or not d.get("resources")):
            raise QueueError("у старого расчёта не подтверждены условия. Выберите новый расчёт", 409)
        if d.get("resources") and d["resources"] != used_resources(d["type"], params):
            raise QueueError("изменились встроенные ресурсы. Выберите новый расчёт", 409)
        if "fraction_log_sd" in params and not params.get("measure"):  # какой мерой считали на самом деле, сказано в результате
            made = json.loads((self.ws / "runs" / job["id"] / "result.json").read_text(encoding="utf-8"))
            if made["level"].get("calibration"):
                params["measure"] = made["level"]["calibration"].get("measure", "iou_shape")
        if job["type"] == "section.myelin" and not params.get("contour"):  # и чем искали контуры
            params["contour"] = json.loads((self.ws / "runs" / job["id"] / "result.json").read_text(encoding="utf-8")).get("contour", "rules")
        for name, f in d["files"].items():
            if "copy" in f:
                copy = self.folder(job["id"]) / f["copy"]
                if not copy.is_file() or io.sha256(copy) != f["sha256"]:
                    raise QueueError("сохранённый вход отсутствует или изменён. Выберите новый расчёт", 409)
                params[name] = f"runs/{job['id']}/{f['copy']}"
            elif name == IMAGE and (not (self.ws / f["path"]).is_file() or io.sha256(self.ws / f["path"]) != f["sha256"]):
                raise QueueError("снимок с тех пор удалён или заменён: повторить расчёт нельзя", 409)
        return {"type": job["type"], "title": f"{job['title']}, повтор"[:200], "params": params, "section": job["section"], "depends_on": [job["id"]],
                "extra": {"repeat_of": job["id"]}}

    def base(self, job: dict) -> str:
        """Расчёт, с карты которого начинается правка границ: у карты с правкой это её исходный расчёт."""
        return job["params"]["base"] if job["type"] == "section.borders" else job["id"]

    def borders(self, base: str) -> section_edit.Base:
        p = self.folder(base) / "contours.geojson"
        if not p.is_file():
            raise QueueError("у этого расчёта нет карты", 404)
        if reason := map_quality.saved_reason(json.loads((p.parent / "result.json").read_text(encoding="utf-8")), p):
            raise QueueError(reason, 409)
        return _base(p.parent, p.stat().st_mtime)

    def with_borders(self, base: dict, s: dict) -> dict:
        """Задача: карта базового расчёта с нынешней правкой границ."""
        run, here = f"runs/{base['id']}", self.folder(base["id"])
        return {"type": "section.borders", "title": self.sections.title(s, "section.borders"), "section": s["id"], "depends_on": [base["id"]], "extra": {"after": base["id"]},
                "params": {"name": s["name"], "image": s["image"], "specimen": self.specimen(s), "um_per_px": s["um_per_px"], "quarter_turns": base["params"].get("quarter_turns", 0), "min_agreement": base["params"].get("min_agreement", 0.7),
                           "base": base["id"], "geometry": f"{run}/contours.geojson", "numbers": f"{run}/result.json", "neurons": f"{run}/neurons.csv" if (here / "neurons.csv").is_file() else None,
                           "borders": self.sections.freeze(s["id"], "borders")}}

    def score(self, cells_job: str, control: dict, tol: float) -> dict:
        try:
            with np.load(self.folder(cells_job) / "cells.npz") as npz:
                lab = npz["labels"].astype(np.int32)
        except (OSError, KeyError, ValueError, zipfile.BadZipFile) as e:
            raise QueueError("файл масок cells.npz недоступен или повреждён", 409) from e
        xy, _, ids = neurons.labeled_centers(lab)
        return neurons.by_areas(xy, control["points"], control["areas"], tol, labels=lab, ids=ids)

    def calibrate(self, cells_job: str, section: dict, control: dict, tol: float, params: dict | None = None) -> dict:
        p = params or {}
        try:
            with np.load(self.folder(cells_job) / "cells.npz") as npz:
                lab = npz["labels"].astype(np.int32)
                dark_mean = npz["dark_mean"].astype(np.float32) if "dark_mean" in npz else None
                dark_scale = float(npz["dark_scale"]) if "dark_scale" in npz else None
        except (OSError, KeyError, ValueError, zipfile.BadZipFile) as e:
            raise QueueError("файл масок cells.npz недоступен или повреждён", 409) from e
        img_path = self.ws / section["image"] if dark_mean is None else None
        cur_min_dark = float(p.get("min_dark", 0.0))
        cur_min_area = int(p.get("min_area", 60))
        job_um = p.get("um_per_px")
        if job_um and float(job_um) > 0 and p.get("min_area_um2"):
            cur_min_area = max(4, int(round(float(p["min_area_um2"]) / (float(job_um) * float(job_um)))))
        return neurons.calibrate_thresholds(
            lab,
            control,
            dark_mean=dark_mean,
            dark_scale=dark_scale,
            image_path=img_path,
            tol=tol,
            current_min_dark=cur_min_dark,
            current_min_area=cur_min_area,
            um_per_px=section.get("um_per_px"),
        )

    def compare(self, a: str, b: str) -> dict:
        for i in (a, b):
            if not (self.folder(i) / "result.json").is_file() and not (self.folder(i) / FILE).is_file():
                raise QueueError("у расчёта нет результата", 404)
        left, right = self.frozen(a), self.frozen(b)
        if not left or not right:
            raise QueueError("связь расчётов со срезом не подтверждена", 409)
        sample = left[0]["params"].get("specimen") or {}
        section = next((s for s in self.sections.all() if s["uid"] == sample.get("uid")), None)
        if not section or not self.matches(a, section) or not self.matches(b, section):
            raise QueueError("сравнивать можно только расчёты одного исходного снимка", 409)
        return compare.compare(self.folder(a), self.folder(b))
