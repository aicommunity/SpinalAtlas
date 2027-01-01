"""Автоматические стражи выпуска 0.0.3: версии, веб-бандл, документация, справка, check_open, ресурсы и legacy-архивы."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from spinalatlas import __version__
from spinalatlas.core import io, synthetic
from spinalatlas.core.paths import RESOURCES
from spinalatlas.server.help import articles
from tests.system.test_frozen import finished, live, ws  # noqa: F401
from tests.system.test_server import upload

ROOT = Path(__file__).resolve().parents[2]
A = "/api/v1"


def test_version_strings_match():
    """Версия синхронизирована в __init__.py, CITATION.cff, package.json и package-lock.json."""
    cff = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    m = re.search(r"^version:\s*(\S+)", cff, re.M)
    assert m and m.group(1) == __version__
    pkg = json.loads((ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))
    lock = json.loads((ROOT / "frontend" / "package-lock.json").read_text(encoding="utf-8"))
    assert pkg["version"] == __version__
    assert lock["version"] == __version__
    assert lock["packages"][""]["version"] == __version__


def test_web_bundle_is_complete_and_no_raw_fetch():
    """Собранный бандл spinalatlas/web цельный, без сиротских ассетов и сырых fetch() в pages/."""
    web = ROOT / "spinalatlas" / "web"
    index = (web / "index.html").read_text(encoding="utf-8")
    refs = set(re.findall(r'(?:src|href)="/(assets/[^"]+)"', index))
    assert len(refs) >= 2, f"ожидались JS и CSS ассеты в index.html, найдено: {refs}"
    for rel in refs:
        assert (web / rel).is_file(), f"отсутствует ассет {rel}, указанный в index.html"
    actual = {f"assets/{p.name}" for p in (web / "assets").iterdir() if p.is_file()}
    assert actual == refs, f"лишние/устаревшие файлы в spinalatlas/web/assets: {actual ^ refs}"

    # Во всех страницах запросы должны идти через api.ts, а не через сырой fetch()
    raw_fetch = []
    for p in sorted((ROOT / "frontend" / "src" / "pages").glob("*.tsx")):
        text = p.read_text(encoding="utf-8")
        if re.search(r"\bfetch\s*\(", text):
            raw_fetch.append(p.name)
    assert not raw_fetch, f"найден сырой fetch() в {raw_fetch}"


def test_docs_build_clean_zero_broken_links(tmp_path):
    """docs/build.py собирает всю документацию и справку без битых ссылок и расхождений с pages.toml."""
    spec = importlib.util.spec_from_file_location("docs_build", ROOT / "docs" / "build.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = tmp_path / "docs-html"
    count = mod.build(out)
    assert count >= 25
    assert (out / "index.html").is_file()
    assert (out / "release-0.0.3.html").is_file()
    assert (out / "release-0.0.4.html").is_file()


def test_app_routes_covered_by_help_topics():
    """Каждый рабочий маршрут в App.tsx сопоставлен теме в topics.ts, и каждая тема существует в spinalatlas/help."""
    app_src = (ROOT / "frontend" / "src" / "App.tsx").read_text(encoding="utf-8")
    topics_src = (ROOT / "frontend" / "src" / "topics.ts").read_text(encoding="utf-8")

    # Извлекаем пары [regex, 'topic'] из topics.ts
    rules: list[tuple[re.Pattern, str]] = []
    for pattern, topic in re.findall(r"\[/((?:\\/|[^/\r\n])+)/,\s*'([^']+)'\]", topics_src):
        rules.append((re.compile(pattern.replace(r"\/", "/")), topic))
    assert len(rules) >= 15, f"не удалось разобрать правила topics.ts: {rules}"

    known_articles = {a["id"] for a in articles()}
    for _, topic in rules:
        assert topic in known_articles, f"тема '{topic}' в topics.ts не имеет файла в spinalatlas/help/"

    # Проверяем все маршруты из App.tsx (кроме редиректов, самого /help и catch-all '*')
    skip = {"/", "/sections", "/help", "/help/:topic", "*"}
    routes = re.findall(r"path:\s*'([^']+)'", app_src)
    assert len(routes) >= 25
    for route in routes:
        if route in skip:
            continue
        sample = re.sub(r":\w+", "sample", route)
        matched = next((topic for rx, topic in rules if rx.search(sample)), None)
        assert matched is not None, f"маршрут {route} (пример {sample}) не покрыт ни одним правилом в topics.ts"


def test_check_open_passes():
    """Репозиторий не содержит закрытых лабораторных идентификаторов и данных."""
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "check_open.py")], cwd=str(ROOT), capture_output=True, text=True, check=False)
    assert r.returncode == 0, f"check_open failed:\n{r.stdout}\n{r.stderr}"
    assert "закрытого нет" in r.stdout


def test_deterministic_resources_and_v4_integrity():
    """v4.json, v4_gm.json и model_v2.json актуальны, согласованы по SHA-256 и не ломают кэш 0.0.4."""
    v4_bytes = (RESOURCES / "section" / "v4.json").read_bytes().replace(b"\r\n", b"\n")
    v4_sha = hashlib.sha256(v4_bytes).hexdigest()
    # Закрепляем SHA-256 миелинового v4.json из 0.0.4, чтобы принятые миелиновые карты 0.0.4 не устаревали при обновлении
    assert v4_sha == "d9a8f9e2741274f49f991f83356e399af601e5db60ba2edc2db3713aca4529e1"
    v4 = json.loads(v4_bytes.decode("utf-8"))
    donors_sha = hashlib.sha256((RESOURCES / "evidence" / "donors.npz").read_bytes()).hexdigest()
    assert v4["version"] == 4
    assert v4["donors_sha256"] == donors_sha
    assert len(v4["active_horn_names"]) == 16
    assert len(v4["levels"]) == 33
    assert "gm_only" not in v4

    v4_gm = json.loads((RESOURCES / "section" / "v4_gm.json").read_text(encoding="utf-8"))
    assert v4_gm["version"] == 4 and v4_gm["mode"] == "gm_only"
    assert v4_gm["donors_sha256"] == donors_sha
    assert len(v4_gm["levels"]) == 33

    # Миелин не включает v4_gm.json в ресурсы; 0.0.4 NeuN (research_version=None) не включает research
    from spinalatlas.tasks.inputs import resources, used_resources
    myelin_r4 = resources("section.myelin", research_version=4)["research"]
    assert "section/v4.json" in myelin_r4 and "section/v4_gm.json" not in myelin_r4
    neun_004 = used_resources("section.neurons", {"map_version": 2})
    assert "research" not in neun_004
    neun_005 = used_resources("section.neurons", {"map_version": 2, "research_version": 4})
    assert "section/v4_gm.json" in neun_005["research"]

    seq = json.loads((RESOURCES / "sequence" / "model_v2.json").read_text(encoding="utf-8"))
    ref_sha = hashlib.sha256((RESOURCES / "sequence" / "reference.csv").read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    assert seq["schema"] == 1
    assert seq["reference_sha256"] == ref_sha
    assert len(seq["levels"]) == 33

    for mod_name in ("spinalatlas.build.evidence_bank", "spinalatlas.build.series_reference", "spinalatlas.build.section_v4"):
        r = subprocess.run([sys.executable, "-m", mod_name, "--check"], cwd=str(ROOT), capture_output=True, text=True, check=False)
        assert r.returncode == 0, f"{mod_name} --check failed:\n{r.stdout}\n{r.stderr}"


@pytest.mark.parametrize(
    ("label", "map_version", "research_version"),
    [("0.0.1", None, None), ("0.0.2", 1, 3)],
)
def test_legacy_001_002_archive_import_and_exact_repeat(live, ws, tmp_path, label, map_version, research_version):  # noqa: F811
    """Архивы, собранные с параметрами 0.0.1 (map=None, res=None) и 0.0.2 (map=1, res=3), импортируются и точно повторяются."""
    c = live
    p = c.post(f"{A}/projects", json={"name": f"Legacy {label}", "animal": label, "species": "кошка", "age_group": "adult"}).json()["id"]
    img_path = tmp_path / f"legacy_{label}.png"
    io.imwrite(img_path, synthetic.section("L4_M", "myelin", 3)[0])
    s = upload(c, img_path, name=f"Срез {label}", project=p, stain="myelin", um_per_px=4.0).json()
    sid = s["id"]

    # Ставим задачу напрямую в оркестратор с историческими параметрами 0.0.1 / 0.0.2 (как в импортированном старом расчёте)
    params = {
        "name": s["name"],
        "image": s["image"],
        "um_per_px": 4.0,
        "quarter_turns": 0,
        "age_group": "adult",
        "specimen": c.app.state.results.specimen(s),
        "level_from": "L3",
        "level_to": "L5",
        "map_version": map_version,
        "research_version": research_version,
    }
    submitted = c.portal.call(
        c.app.state.queue.call,
        "POST",
        "/jobs",
        {"items": [{"type": "section.myelin", "title": f"Карта {label}", "section": sid, "params": params}], "created_by": "локально"},
    )[0]
    j = finished(c, submitted["id"])
    assert j["state"] == "done", j.get("error")

    # Проверяем, что в 0.0.1 нет research, а в 0.0.2 записана именно версия v3
    res_before = json.loads((ws / "runs" / j["id"] / "result.json").read_text(encoding="utf-8"))
    if research_version is None:
        assert "research" not in res_before["level"]
    else:
        assert res_before["level"]["research"]["version"] == 3

    # Экспортируем архив, удаляем локальные данные, восстанавливаем проект/срез и импортируем архив обратно
    archive_bytes = c.get(f"{A}/archive", params={"project": p}).content
    assert c.delete(f"{A}/jobs/{j['id']}").status_code == 204
    assert c.delete(f"{A}/sections/{sid}").status_code == 204
    assert c.delete(f"{A}/projects/{p}").status_code == 204
    trash = {q["kind"]: q["id"] for q in c.get(f"{A}/trash").json()}
    for kind in ("project", "section"):
        assert c.post(f"{A}/trash/{trash[kind]}/restore").status_code == 200

    imp = c.post(f"{A}/archive", files={"file": (f"legacy-{label}.zip", archive_bytes, "application/zip")})
    assert imp.status_code == 201, imp.text
    assert imp.json()["jobs"] == 1

    # Точный повтор импортированного legacy-расчёта сохраняет map_version/research_version и даёт совпадение чисел
    rep = finished(c, c.post(f"{A}/jobs/{j['id']}/repeat").json()["id"])
    assert rep["state"] == "done", rep.get("error")
    inp = c.get(f"{A}/jobs/{rep['id']}/inputs").json()
    assert inp["recorded"]["params"]["map_version"] == map_version
    assert inp["recorded"]["params"]["research_version"] == research_version
    assert inp["repeat"]["numbers"] is True
    assert inp["repeat"]["same"] is True


def test_compare_numbers_matches_legacy_002_without_labels_scale(tmp_path):
    """Сборки 0.0.1/0.0.2 не писали labels_scale в result.json; повтор в 0.0.3 должен подтверждать совпадение чисел."""
    from spinalatlas.core import compare

    a, b = tmp_path / "run_002", tmp_path / "run_003"
    a.mkdir()
    b.mkdir()
    base = {"id": "s1", "fraction": 0.22, "level": {"best_segment": "L4", "refused": False, "mass_within_1": 0.98}, "regions": []}
    (a / "result.json").write_text(json.dumps(base), encoding="utf-8")
    (b / "result.json").write_text(json.dumps({**base, "labels_scale": 0.59}), encoding="utf-8")
    res = compare.compare(a, b)
    assert res["numbers"] is True
    assert res["same"] is False
