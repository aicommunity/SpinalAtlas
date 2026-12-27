"""Возраст животного: у котёнка белого вещества меньше, чем в атласе взрослой кошки, и без возраста поясничный срез похож на крестцовый."""
import numpy as np
import pytest
from shapely.affinity import scale

from spinalatlas.core import atlas, compare, io, level, pipeline, report, segments, synthetic
from spinalatlas.core.paths import init_workspace, use_workspace
from spinalatlas.tasks.builtin import AGE_NOTES, MyelinParams, NeuronParams

AT = atlas.load()
REF = {i: level.from_atlas(v) for i, v in AT.items()}
LEVEL = {"fraction_log_sd": 0.6, "min_mass": 0.5, "measure": "iou_stretch"}


def cat(position, age="adult"):
    """Другое животное: серое вещество шире и ниже, чем в атласе. У котёнка белого вокруг него в 2,9 раза меньше."""
    f = REF[position]["fraction"]
    odds = f / (1 - f) * np.exp(level.load_ages()[age]["log_shift"])
    return {**level.from_polygon(scale(AT[position]["gray_matter"], 1.3, 0.85, origin=(0, 0)), 1.0), "fraction": odds / (1 + odds)}


def kitten(position):
    return cat(position, "young")


def estimate(half, trust=True, **cfg):
    return pipeline.estimate_level({"left": half, "right": half}, REF, {**LEVEL, **cfg}, trust)


def test_age_compares_gray_with_white_and_stays_below_the_whole():
    ref, ages = np.array([0.15, 0.30, 0.45]), level.load_ages()
    best = lambda f, age: int(level.age_likelihood([f], ref, **ages[age])[0].argmax())
    assert [best(f, "young") for f in (0.33, 0.55, 0.70)] == [0, 1, 2]  # 0,45 превращается в 0,70, а не в 0,90
    assert [best(f, "adult") for f in ref] == [0, 1, 2]
    assert np.isfinite(level.age_likelihood([0.0, 1.0], ref, **ages["young"])).all()


@pytest.mark.parametrize("position", ["C7_M", "L2_R", "L3_R", "L4_M", "L6_M"])
def test_known_age_helps_and_a_wrong_one_is_noticed(position):
    segment, young = position.split("_")[0], kitten(position)
    blind, right, wrong = estimate(young, age=""), estimate(young, age="young"), estimate(young, age="adult")
    assert right["best_segment"] == segment and right["segments"][segment] > blind["segments"][segment] > wrong["segments"][segment]
    assert blind["extra"]["age"] == {"seems": "young"} and wrong["extra"]["age"]["seems"] == "young" and "seems" not in right["extra"]["age"]
    assert right["extra"]["age"] == {"group": "young", **level.load_ages()["young"]}
    blind, grown = estimate(cat(position), age=""), estimate(cat(position), age="adult")
    assert grown["best_segment"] == segment and grown["segments"][segment] > blind["segments"][segment] and blind["extra"] == {} and "seems" not in grown["extra"]["age"]
    assert estimate(cat(position), age="young")["extra"]["age"]["seems"] == "adult"


def test_kitten_is_not_doubted_without_a_margin():
    """Поясничный срез котёнка похож на крестцовый взрослой кошки: небольшого перевеса мало, чтобы спорить с человеком."""
    ages, ref = level.load_ages(), np.array([0.5])
    middle = lambda more: 1 / (1 + np.exp(-(ages["young"]["log_shift"] / 2 - np.log(more) * ages["adult"]["log_sd"] ** 2 / ages["young"]["log_shift"])))  # здесь взрослое правдоподобнее в more раз
    seems = lambda more, given: level.seems(np.ones(1), middle(more), ref, given)
    assert seems(2, "young") == "young" and seems(2, "") == seems(2, "adult") == "adult"  # перевес есть, но мал
    assert seems(level.GROWN * 1.1, "young") == "adult" and seems(0.9, "") == seems(0.9, "adult") == "young"


def test_unknown_age_changes_nothing():
    old, new = estimate(REF["L5_M"]), estimate(REF["L5_M"], age="")
    assert np.array_equal(old["p"], new["p"]) and old["extra"] == new["extra"] == {}
    assert estimate(kitten("L2_R"))["extra"] == {}  # прежняя настройка о возрасте не знает и ничего о нём не говорит


def test_tiny_likelihood_survives_inside_protocol_only():
    q = cat("C3_M")
    r = estimate(q, fraction_log_sd=1e-8, limit=["L4", "L4"])
    allowed = [i for i in REF if i.startswith("L4_")]
    expected = min(allowed, key=lambda i: abs(np.log(q["fraction"] / REF[i]["fraction"])))
    assert r["ids"][r["p"].argmax()] == expected
    assert r["p"].sum() == pytest.approx(1.0)
    assert [i for i, p in zip(r["ids"], r["p"]) if p > 0] == allowed


def test_bad_outline_tells_nothing_about_age():
    q = estimate(kitten("L2_R"), trust=False, age="")
    assert q["refused"] and q["extra"] == {}
    q = estimate({**REF["L4_M"], "fraction": np.nan}, age="young")  # NeuN: край среза не виден
    assert q["best_segment"] == "L4" and "seems" not in q["extra"]["age"]


def test_age_goes_from_the_task_to_the_report(tmp_path):
    assert MyelinParams(image="a.png").level()["age"] == "" and "age" not in NeuronParams(image="a.png", points="b.json").level()
    with pytest.raises(ValueError):
        NeuronParams(image="a.png", points="b.json", age_group="young")
    with use_workspace(init_workspace(tmp_path / "ws")):
        io.imwrite("images/a.png", synthetic.section("L4_M", "myelin", 3)[0])
        cfg = {"id": "s", "image": "images/a.png", "stain": "myelin", "um_per_px": None, "candidates": 1, "min_agreement": 0.7}
        run = lambda name, age: pipeline.run_config({**cfg, "level": MyelinParams(image="a.png", age_group=age).level()}, tmp_path / name)["result"]
        none, adult, young = run("none", None), run("adult", "adult"), run("young", "young")
    assert "age" not in none["level"] and adult["level"]["best_segment"] == none["level"]["best_segment"] == "L4" and adult["level"]["age"]["group"] == "adult"
    assert young["level"]["age"]["seems"] == "adult"
    page = lambda name: (tmp_path / name / "report.html").read_text(encoding="utf-8")
    assert report.AGE_HINT["young", "adult"] in page("young") and "в 2,9 раза больше" in page("young") and AGE_NOTES["young"] in page("young")
    assert "Возраст учтён: взрослое животное" in page("adult") and "Возраст животного не указан" in page("none")


def test_zone_is_named_when_the_segment_is_not():
    """В грудном отделе сегменты неразличимы, но сам отдел виден."""
    refused = [q for i in REF if i.split("_")[0] in ("T5", "T6", "T7", "T8", "T9", "T10") and (q := estimate(cat(i), age="adult"))["refused"]]
    assert refused and all(q["extra"]["zone"]["name"] == "T2–L3" and q["extra"]["zone"]["mass"] >= 0.7 for q in refused)
    assert "zone" not in estimate(cat("L4_M"), age="adult")["extra"]
    p = dict.fromkeys(segments.SEGMENTS, 0.0)
    assert level.zone({**p, "L3": 0.5, "L4": 0.5}) is None and level.zone({**p, "C8": 0.4, "T1": 0.35, "T2": 0.25}) == {"name": "C5–T1", "mass": pytest.approx(0.75)}
    assert level.zone({"Ш1": 0.9, "Г1": 0.1}) is None  # у другого атласа отделы не заданы


def test_new_fields_do_not_spoil_the_repeat_of_an_old_result():
    old = {"level": {"best_segment": "L4"}, "sure_share": 0.5}
    assert compare._numbers(old) == compare._numbers({**old, "atlas": {"id": "x"}, "level": {"best_segment": "L4", "age": {"seems": "young"}, "zone": {"name": "T2–L3"}}})
    assert compare._numbers(old) != compare._numbers({**old, "level": {"best_segment": "L5"}})
