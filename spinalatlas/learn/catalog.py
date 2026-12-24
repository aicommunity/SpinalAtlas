"""Состав курса. Ошибка в уроке останавливает сборку, а не обнаруживается учеником."""
from __future__ import annotations

import hashlib
import re
import sys
from functools import lru_cache
from pathlib import Path

from .markup import glossary_refs, image_refs, parse_glossary, prose_length

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

COURSES = Path(__file__).resolve().parents[1] / "courses"
TRACKS = {"researcher": "Исследователь", "developer": "Разработчик"}
KINDS = {"quiz", "system", "code"}
SECTIONS = ("Зачем это нужно", "Типичные ошибки", "Источники")  # есть в каждом уроке
MIN_PROSE = {"quiz": 2000, "system": 2000, "code": 1500}  # знаков без кода: в уроках с кодом часть объяснения — сам код
MIN_QUESTIONS, MIN_OPTIONS = 4, 3
_ID = re.compile(r"^[a-z0-9_]+$")


class CourseError(ValueError):
    pass


def _toml(p: Path) -> dict:
    return tomllib.loads(p.read_text(encoding="utf-8"))


@lru_cache(1)
def load() -> dict:
    """{groups, units: {id: урок с текстом и вопросами}, glossary}."""
    raw = _toml(COURSES / "course.toml")
    glossary = parse_glossary((COURSES / "glossary.toml").read_text(encoding="utf-8"))
    groups = {g["id"]: g["title"] for g in raw["groups"]}
    units = {}
    for u in raw["units"]:
        uid = u["id"]

        def need(ok, text, uid=uid):
            if not ok:
                raise CourseError(f"урок {uid}: {text}")
        need(_ID.match(uid) and uid not in units, "плохое или повторное имя")
        need(u["group"] in groups and set(u["tracks"]) <= set(TRACKS) and u["tracks"], "неизвестный раздел или маршрут")
        need(u["kind"] in KINDS, "неизвестный вид задания")
        text = (COURSES / "lessons" / f"{uid}.md").read_text(encoding="utf-8")
        for s in SECTIONS:
            need(f"\n## {s}\n" in f"\n{text}", f"нет раздела «{s}»")
        need(prose_length(text) >= MIN_PROSE[u["kind"]], f"слишком коротко: {prose_length(text)} знаков")
        for g in glossary_refs(text):
            need(g in glossary, f"нет термина {g} в глоссарии")
        for alt, path in image_refs(text):
            need(alt.strip() and path.startswith("illustrations/") and (COURSES / path).is_file(), f"рисунок {path} без подписи или файла")
        quiz = _toml(COURSES / "quizzes" / f"{uid}.toml")["questions"]
        need(len(quiz) >= MIN_QUESTIONS and len({q["id"] for q in quiz}) == len(quiz), "мало вопросов или повтор")
        for q in quiz:
            need(len(q["options"]) >= MIN_OPTIONS and sum(bool(o.get("right")) for o in q["options"]) == 1, f"вопрос {q['id']}: нужен один верный ответ из трёх и более")
            need(all(o.get("why") for o in q["options"]), f"вопрос {q['id']}: у каждого ответа должно быть пояснение")
        if u["kind"] == "code":
            need((COURSES / "starters" / uid / "main.py").is_file(), "нет заготовки main.py")
        if u["kind"] != "quiz":
            need(u.get("task") and u.get("hints"), "нет описания задания или подсказок")
        units[uid] = {**u, "version": u.get("version", 1), "text": text, "quiz": quiz}
    return {"groups": groups, "units": units, "glossary": glossary, "reviewed": raw.get("reviewed", False)}


def public_quiz(unit: dict) -> list[dict]:
    """Вопросы без отметок о верном ответе. Варианты перемешаны, но всегда одинаково: верный не угадать по месту."""
    def order(q, o):
        return hashlib.sha256(f"{unit['id']}/{q['id']}/{o['id']}".encode()).digest()
    return [{"id": q["id"], "text": q["text"], "options": [{"id": o["id"], "text": o["text"]} for o in sorted(q["options"], key=lambda o, q=q: order(q, o))]} for q in unit["quiz"]]
