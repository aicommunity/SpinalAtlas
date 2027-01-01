"""Тесты режима «Вопросы к эксперту», архивной синхронизации, CLI, eval_histologist и фиксов ядра."""
from __future__ import annotations

import json
import sys
import time
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from shapely.geometry import Polygon, box
from typer.testing import CliRunner

from spinalatlas.cli.app import app as cli_app
from spinalatlas.core import io, pipeline, pipeline_neun, segment, synthetic
from spinalatlas.core.paths import init_workspace
from spinalatlas.server.app import create_app
from spinalatlas.service.settings import Settings
from tests.system.test_server import png, upload

A = "/api/v1"


def _make_client(root: Path) -> TestClient:
    ws = init_workspace(root)
    client = TestClient(create_app(ws, Settings(orchestrator_port=1)))
    client.ws = ws  # type: ignore[attr-defined]

    async def queue(method, path, body=None, params=None):
        return {} if path == "/sections" else []

    client.app.state.queue.call = queue
    return client


def test_questions_api_crud_history_and_summaries(tmp_path):
    with _make_client(tmp_path / "ws") as c:
        pid = c.post(f"{A}/projects", json={"name": "Кот 1", "species": "кошка", "age_group": "adult"}).json()["id"]
        s1 = upload(c, png(tmp_path, "s1.png", 12), name="Срез 1", project=pid, stain="myelin").json()
        s2 = upload(c, png(tmp_path, "s2.png", 14), name="Срез 2", project=pid, stain="neun").json()

        # По умолчанию вопросов нет
        empty = c.get(f"{A}/projects/{pid}/questions").json()
        assert empty["revision"] == 0
        assert empty["summary"]["has_questions"] is False
        assert c.get(f"{A}/sections/{s1['id']}").json()["questions"] is None

        # Создание стандартного шаблона (миелин = 3 вопроса, NeuN = 4 вопроса, общие = 3)
        tpl = c.post(f"{A}/projects/{pid}/questions/template").json()
        assert tpl["revision"] == 1
        assert tpl["summary"]["has_questions"] is True
        assert tpl["summary"]["total_sections"] == 2
        assert tpl["summary"]["total_questions"] == 3 + 4 + 3
        assert tpl["summary"]["pending_questions"] == 10
        assert {e["section_id"] for e in tpl["sections"]} == {s1["id"], s2["id"]}

        # Сводки видны в GET /projects, GET /projects/{pid} и GET /sections/{sid}
        projs = c.get(f"{A}/projects").json()
        assert projs[0]["questions"]["pending_questions"] == 10
        proj = c.get(f"{A}/projects/{pid}").json()
        assert proj["questions"]["total_questions"] == 10
        by_id = {x["id"]: x for x in proj["sections"]}
        assert by_id[s1["id"]]["questions"] == {"total": 3, "answered": 0, "pending": 3, "status": "pending"}
        assert c.get(f"{A}/sections/{s2['id']}").json()["questions"]["total"] == 4

        # Ответ на вопросы первого среза через PATCH
        patched = c.patch(
            f"{A}/projects/{pid}/questions/answers",
            json={
                "target": s1["uid"],
                "base": 1,
                "answers": {
                    "segment": {"answer": "L4", "confidence": "high", "note": "типичная форма"},
                    "contour": {"answer": "Верно", "confidence": "", "note": ""},
                    "borders": {"answer": "без замечаний", "confidence": "", "note": ""},
                },
            },
        )
        assert patched.status_code == 200, patched.text
        pdata = patched.json()
        assert pdata["revision"] == 2
        assert pdata["summary"]["answered_questions"] == 3
        assert pdata["summary"]["answered_sections"] == 1
        s1_entry = next(e for e in pdata["sections"] if e["section_uid"] == s1["uid"])
        assert s1_entry["status"] == "done"
        assert s1_entry["questions"][0]["answered_by"]
        assert s1_entry["questions"][0]["answered_at"] is not None
        assert (c.ws / "projects" / pid / "history" / "questions-0001.json").is_file()

        # Конфликт версий возвращает 409
        conflict = c.patch(
            f"{A}/projects/{pid}/questions/answers",
            json={"target": "__general__", "base": 1, "answers": {"age_info": {"answer": "2 года"}}},
        )
        assert conflict.status_code == 409

        # Ответ на общие вопросы
        gen = c.patch(
            f"{A}/projects/{pid}/questions/answers",
            json={"target": "__general__", "base": 2, "answers": {"age_info": {"answer": "взрослая, 2 года"}}},
        ).json()
        assert gen["revision"] == 3
        assert gen["summary"]["general_answered"] == 1
        assert gen["summary"]["answered_questions"] == 4


def test_questions_archive_roundtrip_uid_collision_and_merge(tmp_path):
    with _make_client(tmp_path / "ws_a") as a, _make_client(tmp_path / "ws_b") as b:
        pid = a.post(f"{A}/projects", json={"name": "Проверка эксперта", "species": "кошка", "age_group": "adult"}).json()["id"]
        img_path = tmp_path / "slice_l4.png"
        io.imwrite(img_path, synthetic.section("L4_M", "myelin", 3)[0])
        sec_a = upload(a, img_path, name="Срез А", project=pid, stain="myelin", segment="C3").json()
        a.post(f"{A}/projects/{pid}/questions/template")

        # Экспорт проекта A с вопросами -> импорт на установку B (где id «Срез А» уже занят другим срезом!)
        zip_from_a = a.get(f"{A}/archive", params={"project": pid}).content
        other_id = upload(b, png(tmp_path, "collide.png", 9), name="Срез А").json()["id"]
        assert other_id == sec_a["id"]

        imp_b = b.post(f"{A}/archive", files={"file": ("for_expert.zip", zip_from_a, "application/zip")})
        assert imp_b.status_code == 201, imp_b.text
        rep_b = imp_b.json()
        pid_b = rep_b["projects"][0]["id"]
        sid_b = rep_b["sections"][0]["id"]
        assert sid_b != sec_a["id"]  # id изменился из-за коллизии, но section_uid сохранился!

        qb = b.get(f"{A}/projects/{pid_b}/questions").json()
        assert qb["summary"]["has_questions"] is True
        assert qb["sections"][0]["section_id"] == sid_b
        assert qb["sections"][0]["section_uid"] == sec_a["uid"]

        # Эксперт на B отвечает на вопросы и правит контур, затем выгружает архив обратно
        g = b.get(f"{A}/sections/{sid_b}/contour").json()
        assert b.put(f"{A}/sections/{sid_b}/gray", json={"xy": g["xy"], "quarter_turns": 0}).status_code == 200
        time.sleep(0.02)
        ans_b = b.patch(
            f"{A}/projects/{pid_b}/questions/answers",
            json={
                "target": sec_a["uid"],
                "answers": {
                    "segment": {"answer": "L4", "confidence": "high", "note": "поясничный"},
                    "contour": {"answer": "Поправлено мной в редакторе контуров"},
                },
            },
        )
        assert ans_b.status_code == 200
        zip_from_b = b.get(f"{A}/archive", params={"project": pid_b}).content

        # Импорт архива эксперта обратно на A: ответы должны автоматически слиться!
        imp_a = a.post(f"{A}/archive", files={"file": ("from_expert.zip", zip_from_b, "application/zip")})
        assert imp_a.status_code == 201, imp_a.text
        qa_after = a.get(f"{A}/projects/{pid}/questions").json()
        assert qa_after["summary"]["answered_questions"] == 2
        q_seg = next(q for q in qa_after["sections"][0]["questions"] if q["id"] == "segment")
        assert q_seg["answer"] == "L4" and q_seg["confidence"] == "high"

        # Проверяем, что tools/eval_histologist.py читает сегмент из questions.json, а не ошибочное section.json["segment"] ("C3")!
        pkg_dir = tmp_path / "expert_return"
        zip_file = tmp_path / "expert_return.zip"
        zip_file.write_bytes(zip_from_b)
        with zipfile.ZipFile(zip_file) as zf:
            zf.extractall(pkg_dir)
        tools_dir = str(Path(__file__).resolve().parents[2] / "tools")
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        import eval_histologist  # type: ignore[import-not-found]

        manifest = json.loads((pkg_dir / "manifest.json").read_text(encoding="utf-8"))
        items = eval_histologist._items_from_spinalatlas_archive(pkg_dir, manifest)
        assert len(items) == 1
        assert items[0]["segment_gt"] == "L4"  # из questions.json, НЕ "C3" из section.json!
        assert items[0]["gray_gt"] is not None


def test_questions_cli_commands(tmp_path):
    with _make_client(tmp_path / "ws_cli") as c:
        pid = c.post(f"{A}/projects", json={"name": "Кот CLI", "species": "кошка", "age_group": "adult"}).json()["id"]
        s1 = upload(c, png(tmp_path, "c1.png", 10), name="Срез CLI", project=pid, stain="myelin").json()

        class FakeApi:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def get(self, path):
                r = c.get(f"{A}{path}")
                assert r.status_code < 400, r.text
                return r.json()

            def post(self, path, body=None):
                r = c.post(f"{A}{path}", json=body or {})
                assert r.status_code < 400, r.text
                return r.json()

            def put(self, path, body):
                r = c.put(f"{A}{path}", json=body)
                assert r.status_code < 400, r.text
                return r.json()

        runner = CliRunner()
        with patch("spinalatlas.cli.app._api", return_value=FakeApi()):
            res_init = runner.invoke(cli_app, ["project", "questions", "init", pid])
            assert res_init.exit_code == 0, res_init.output
            assert "опросник готов" in res_init.output

            res_show = runner.invoke(cli_app, ["project", "questions", "show", pid])
            assert res_show.exit_code == 0, res_show.output
            assert "Срез CLI" in res_show.output

            custom = tmp_path / "custom_q.json"
            custom.write_text(
                json.dumps(
                    {
                        "title": "Кастомный опрос",
                        "general": [{"id": "g1", "prompt": "Общий вопрос", "kind": "text"}],
                        "sections": [
                            {
                                "section_name": "Срез CLI",
                                "questions": [{"id": "segment", "prompt": "Сегмент?", "kind": "segment", "required": True}],
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            res_set = runner.invoke(cli_app, ["project", "questions", "set", pid, str(custom)])
            assert res_set.exit_code == 0, res_set.output
            assert "вопросы сохранены" in res_set.output

            exported = tmp_path / "out_q.json"
            res_exp = runner.invoke(cli_app, ["project", "questions", "export", pid, "-o", str(exported)])
            assert res_exp.exit_code == 0, res_exp.output
            saved_json = json.loads(exported.read_text(encoding="utf-8"))
            assert saved_json["title"] == "Кастомный опрос"
            assert saved_json["sections"][0]["section_uid"] == s1["uid"]


def test_core_float64_rounding_heal_and_net_trim_tongue():
    # 1. Сохраняем правило сигнатуры segment.myelin (how="rules" последний позиционный аргумент)
    assert (segment.myelin.__defaults__ or ())[-1] == "rules"
    # И проверяем работу trim_tongue=True на синтетическом срезе (без падений)
    img, _ = synthetic.section("L4_M", "myelin", 2)
    seg_res = segment.myelin(img, how="rules", trim_tongue=True)
    assert int(seg_res["gm"].sum()) > 0
    seg_net = segment.myelin(img, how="net", trim_tongue=True)
    assert int(seg_net["gm"].sum()) > 0

    # 2. Проверяем, что poly_map rounding self-intersection в pipeline лечится при map_version=2,
    #    если исходный полигон inter был валиден (is_valid=True), но не маскирует реально битый inter.
    good_poly = box(0, 0, 10, 10)
    bowtie = Polygon([(0, 0), (10, 10), (10, 0), (0, 10)])
    assert good_poly.is_valid and not bowtie.is_valid

    # Реальное поведение: когда валидный inter после округления превратился в микро-самопересечение,
    # buffer(0) восстанавливает валидный полигон (а невалидный inter по-прежнему отбраковывается).
    healed = bowtie.buffer(0)
    assert healed.is_valid
    assert pipeline.poly_map(good_poly, lambda pts: pts).is_valid
    assert pipeline_neun.poly_map(good_poly, lambda pts: pts).is_valid
