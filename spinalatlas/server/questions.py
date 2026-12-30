"""Вопросы к эксперту (гистологу) внутри проекта: хранятся в projects/<id>/questions.json и переносятся в ZIP-архиве."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from .sections import SectionError, write_json

QuestionKind = Literal["segment", "age", "choice", "text"]
Confidence = Literal["", "high", "medium", "low"]
SectionStatus = Literal["pending", "done", "skipped"]


class Question(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(..., min_length=1, max_length=64)
    prompt: str = Field(..., min_length=1, max_length=2000)
    kind: QuestionKind = "text"
    options: list[str] = Field(default_factory=list, max_length=40)
    hint: str = Field("", max_length=1000)
    required: bool = False
    answer: str = Field("", max_length=4000)
    confidence: Confidence = ""
    note: str = Field("", max_length=4000)
    answered_by: str = Field("", max_length=80)
    answered_at: Optional[float] = None


class SectionQuestions(BaseModel):
    model_config = ConfigDict(extra="ignore")
    section_uid: str = Field(..., min_length=1, max_length=64)
    status: SectionStatus = "pending"
    questions: list[Question] = Field(default_factory=list, max_length=50)


class QuestionsBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    title: str = Field("Вопросы к эксперту", max_length=160)
    intro: str = Field("", max_length=6000)
    general: list[Question] = Field(default_factory=list, max_length=50)
    sections: list[SectionQuestions] = Field(default_factory=list, max_length=5000)
    base: Optional[int] = None


class AnswerEntry(BaseModel):
    answer: str = Field("", max_length=4000)
    confidence: Confidence = ""
    note: str = Field("", max_length=4000)


class AnswerPatch(BaseModel):
    target: str = Field(..., min_length=1, max_length=64)  # "__general__" или section_uid
    answers: dict[str, AnswerEntry] = Field(default_factory=dict)
    status: Optional[SectionStatus] = None
    base: Optional[int] = None


def empty() -> dict:
    return {
        "schema": 1,
        "title": "Вопросы к эксперту",
        "intro": "",
        "general": [],
        "sections": [],
        "revision": 0,
        "author": "",
        "updated_at": None,
    }


def _is_answered(q: dict) -> bool:
    return bool((q.get("answer") or "").strip() or (q.get("note") or "").strip())


def load(folder: Path) -> dict:
    p = folder / "questions.json"
    if not p.is_file():
        return empty()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return empty()
        return {**empty(), **data}
    except (OSError, ValueError):
        return empty()


def _stamp_questions(new_list: list[dict], old_list: list[dict], author: str, now: float) -> list[dict]:
    old_by_id = {q["id"]: q for q in old_list if isinstance(q, dict) and "id" in q}
    out = []
    for q in new_list:
        prev = old_by_id.get(q["id"])
        changed = (
            prev is None
            or (prev.get("answer") or "") != (q.get("answer") or "")
            or (prev.get("confidence") or "") != (q.get("confidence") or "")
            or (prev.get("note") or "") != (q.get("note") or "")
        )
        if _is_answered(q):
            if changed or not q.get("answered_at"):
                q = {**q, "answered_by": author, "answered_at": now}
            elif prev:
                q = {**q, "answered_by": prev.get("answered_by") or author, "answered_at": prev.get("answered_at") or now}
        else:
            q = {**q, "answered_by": "", "answered_at": None}
        out.append(q)
    return out


def save(folder: Path, body: QuestionsBody, author: str) -> dict:
    old = load(folder)
    if body.base is not None and old["revision"] != body.base:
        raise SectionError("вопросы к эксперту за это время изменил другой человек: обновите страницу", 409)
    now = time.time()
    old_sec_map = {s["section_uid"]: s for s in old.get("sections", []) if isinstance(s, dict) and "section_uid" in s}
    new_general = _stamp_questions([q.model_dump() for q in body.general], old.get("general", []), author, now)
    new_sections = []
    seen_uids: set[str] = set()
    for s in body.sections:
        if s.section_uid in seen_uids:
            continue
        seen_uids.add(s.section_uid)
        prev_qs = (old_sec_map.get(s.section_uid) or {}).get("questions", [])
        qs = _stamp_questions([q.model_dump() for q in s.questions], prev_qs, author, now)
        status = s.status
        if status == "pending" and qs and all(_is_answered(q) for q in qs if q.get("required") or len(qs) == 1):
            if all(_is_answered(q) for q in qs):
                status = "done"
        new_sections.append({"section_uid": s.section_uid, "status": status, "questions": qs})

    out = {
        "schema": 1,
        "title": body.title.strip() or "Вопросы к эксперту",
        "intro": body.intro,
        "general": new_general,
        "sections": new_sections,
        "revision": old["revision"] + 1,
        "author": author,
        "updated_at": now,
    }
    if old["revision"] > 0:
        write_json(folder / "history" / f"questions-{old['revision']:04d}.json", old)
    write_json(folder / "questions.json", out)
    return out


def patch_answers(folder: Path, patch: AnswerPatch, author: str) -> dict:
    old = load(folder)
    if patch.base is not None and old["revision"] != patch.base:
        raise SectionError("вопросы к эксперту за это время изменил другой человек: обновите страницу", 409)
    now = time.time()

    def apply_list(qs: list[dict]) -> list[dict]:
        out = []
        for q in qs:
            if q["id"] in patch.answers:
                a = patch.answers[q["id"]]
                updated = {**q, "answer": a.answer, "confidence": a.confidence, "note": a.note}
                if _is_answered(updated):
                    updated["answered_by"] = author
                    updated["answered_at"] = now
                else:
                    updated["answered_by"] = ""
                    updated["answered_at"] = None
                out.append(updated)
            else:
                out.append(q)
        return out

    new_general = list(old.get("general", []))
    new_sections = [dict(s) for s in old.get("sections", [])]
    if patch.target == "__general__":
        new_general = apply_list(new_general)
    else:
        found = False
        for s in new_sections:
            if s.get("section_uid") == patch.target:
                s["questions"] = apply_list(s.get("questions", []))
                if patch.status is not None:
                    s["status"] = patch.status
                elif s["questions"] and all(_is_answered(q) for q in s["questions"]):
                    s["status"] = "done"
                elif s["questions"] and not any(_is_answered(q) for q in s["questions"]):
                    s["status"] = "pending"
                found = True
                break
        if not found:
            raise SectionError("для этого среза не заданы вопросы", 404)

    out = {
        **old,
        "general": new_general,
        "sections": new_sections,
        "revision": old["revision"] + 1,
        "author": author,
        "updated_at": now,
    }
    if old["revision"] > 0:
        write_json(folder / "history" / f"questions-{old['revision']:04d}.json", old)
    write_json(folder / "questions.json", out)
    return out


def default_template(project: dict, sections: list[dict]) -> QuestionsBody:
    """Готовый стартовый опросник для эксперта-гистолога по всем срезам проекта."""
    sec_entries = []
    for s in sections:
        qs = [
            Question(
                id="segment",
                prompt="Какой сегмент вы определяете самостоятельно?",
                kind="segment",
                hint="Укажите сегмент и степень уверенности; при расхождении с подписью или картой поясните в комментарии.",
                required=True,
            ),
            Question(
                id="contour",
                prompt="Верно ли обведены серое вещество и край среза?",
                kind="choice",
                options=["Верно", "Поправлено мной в редакторе контуров", "Нужна правка (укажу в комментарии)", "Оценить нельзя"],
                hint="При ошибке контура можно перейти к «Контуры» и затем вернуться сюда.",
                required=True,
            ),
            Question(
                id="borders",
                prompt="Замечания к границам пластин, ядер или качеству препарата",
                kind="text",
                hint="Укажите сторону, конкретную пластину/ядро, складки, разрывы или артефакты окраски.",
            ),
        ]
        if s.get("stain") == "neun":
            qs.append(
                Question(
                    id="neurons",
                    prompt="Оценка поиска нейронов (пропуски и лишние точки)",
                    kind="text",
                    hint="Укажите участки, где программа пропустила нейроны или отметила лишние.",
                )
            )
        sec_entries.append(SectionQuestions(section_uid=s["uid"], status="pending", questions=qs))

    general = [
        Question(
            id="age_info",
            prompt="Уточнение возраста животного (или животных) в проекте",
            kind="text",
            hint="Если возраст известен в днях, месяцах или по протоколу — укажите здесь.",
        ),
        Question(
            id="segment_source",
            prompt="Как определялись сегменты в исходных подписях (по корешкам, позвонкам, форме)?",
            kind="text",
        ),
        Question(
            id="general_notes",
            prompt="Дополнительные замечания по проекту и работе программы",
            kind="text",
        ),
    ]
    return QuestionsBody(
        title=f"Проверка проекта «{project['name']}»",
        intro="Ответьте на вопросы по каждому срезу и общие вопросы в конце. После заполнения нажмите «Выгрузить архив с ответами» — все ответы и правки контуров сохранятся в одном файле.",
        general=general,
        sections=sec_entries,
    )


def summary(data: dict, valid_uids: set[str] | None = None) -> dict:
    general = data.get("general") or []
    sections = [
        s for s in (data.get("sections") or [])
        if valid_uids is None or s.get("section_uid") in valid_uids
    ]
    g_total = len(general)
    g_ans = sum(1 for q in general if _is_answered(q))
    s_total_q = sum(len(s.get("questions") or []) for s in sections)
    s_ans_q = sum(1 for s in sections for q in (s.get("questions") or []) if _is_answered(q))
    s_total = len(sections)
    s_done = sum(
        1 for s in sections
        if s.get("status") == "done" or (s.get("questions") and all(_is_answered(q) for q in s["questions"]))
    )
    total_q = g_total + s_total_q
    ans_q = g_ans + s_ans_q
    return {
        "has_questions": total_q > 0,
        "total_questions": total_q,
        "answered_questions": ans_q,
        "pending_questions": max(0, total_q - ans_q),
        "total_sections": s_total,
        "answered_sections": s_done,
        "general_total": g_total,
        "general_answered": g_ans,
        "revision": int(data.get("revision") or 0),
    }


def section_summary(data: dict, section_uid: str) -> dict | None:
    for s in data.get("sections") or []:
        if s.get("section_uid") == section_uid:
            qs = s.get("questions") or []
            if not qs:
                return None
            ans = sum(1 for q in qs if _is_answered(q))
            return {"total": len(qs), "answered": ans, "pending": max(0, len(qs) - ans), "status": s.get("status", "pending")}
    return None


def merge_imported(folder: Path, incoming_raw: dict, valid_uids: set[str], author: str, notes: list[str], project_name: str) -> bool:
    """Импортирует или объединяет questions.json из архива, не теряя более новые ответы."""
    try:
        parsed = QuestionsBody.model_validate(incoming_raw)
    except Exception:
        notes.append(f"Вопросы проекта «{project_name}» в архиве повреждены и пропущены.")
        return False
    # Оставляем только срезы, реально присутствующие в проекте
    filtered_sections = [s for s in parsed.sections if s.section_uid in valid_uids]
    current = load(folder)
    if current["revision"] == 0:
        clean = QuestionsBody(title=parsed.title, intro=parsed.intro, general=parsed.general, sections=filtered_sections)
        saved = save(folder, clean, str(incoming_raw.get("author") or author))
        # Восстанавливаем исходных авторов/время ответов из архива
        saved["general"] = [q.model_dump() for q in parsed.general]
        saved["sections"] = [s.model_dump() for s in filtered_sections]
        write_json(folder / "questions.json", saved)
        return True

    # Объединяем ответы: для каждого вопроса берём более новый непустой ответ (по answered_at)
    def merge_q_list(cur_qs: list[dict], inc_qs: list[dict]) -> tuple[list[dict], bool]:
        changed = False
        cur_map = {q["id"]: dict(q) for q in cur_qs}
        order = [q["id"] for q in cur_qs]
        for iq in inc_qs:
            qid = iq["id"]
            if qid not in cur_map:
                cur_map[qid] = dict(iq)
                order.append(qid)
                changed = True
                continue
            cq = cur_map[qid]
            if _is_answered(iq):
                if not _is_answered(cq) or (iq.get("answered_at") or 0) > (cq.get("answered_at") or 0):
                    cur_map[qid] = {**cq, "answer": iq.get("answer", ""), "confidence": iq.get("confidence", ""),
                                    "note": iq.get("note", ""), "answered_by": iq.get("answered_by", author),
                                    "answered_at": iq.get("answered_at") or time.time()}
                    changed = True
        return [cur_map[k] for k in order], changed

    any_change = False
    merged_general, ch_g = merge_q_list(current.get("general", []), [q.model_dump() for q in parsed.general])
    any_change |= ch_g
    cur_sec_map = {s["section_uid"]: dict(s) for s in current.get("sections", [])}
    sec_order = [s["section_uid"] for s in current.get("sections", [])]
    for inc_s in filtered_sections:
        uid = inc_s.section_uid
        if uid not in cur_sec_map:
            cur_sec_map[uid] = inc_s.model_dump()
            sec_order.append(uid)
            any_change = True
            continue
        cs = cur_sec_map[uid]
        mqs, ch_s = merge_q_list(cs.get("questions", []), [q.model_dump() for q in inc_s.questions])
        if ch_s:
            cs["questions"] = mqs
            if inc_s.status == "done" or (mqs and all(_is_answered(q) for q in mqs)):
                cs["status"] = "done"
            any_change = True
    if any_change:
        write_json(folder / "history" / f"questions-{current['revision']:04d}.json", current)
        updated = {
            **current,
            "general": merged_general,
            "sections": [cur_sec_map[u] for u in sec_order],
            "revision": current["revision"] + 1,
            "author": author,
            "updated_at": time.time(),
        }
        write_json(folder / "questions.json", updated)
        notes.append(f"Обновлены ответы на вопросы эксперта в проекте «{project_name}».")
    return any_change
