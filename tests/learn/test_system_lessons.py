"""Задания «сделать в системе» и урок с консолью на настоящей работающей системе."""
import httpx
import pytest

from tests.learn.solutions import FILES
from tests.learn.test_course import edit, run
from tests.system import test_up

system = test_up.system


@pytest.fixture(scope="module")
def api(system):
    c = httpx.Client(base_url=system["url"], timeout=300)
    yield c
    c.close()


def check(api, uid):
    return api.post(f"/api/v1/learn/units/{uid}/check").json()


def test_developer_starts_from_a_working_system(api):
    assert check(api, "w1_system")["passed"]


def test_console_lesson(system, api):
    """Команды урока работают в учебной копии: в настоящих проектах следов не остаётся."""
    s = run(api, "p1_console")
    assert s["code"] != 0 and "допишите шаг 1" in s["text"]
    assert "--species кошка" in s["text"]
    edit(api, "p1_console", *FILES["p1_console"])
    s = run(api, "p1_console")
    assert s["code"] == 0, s["text"]
    assert "--project " in s["text"]
    r = check(api, "p1_console")
    assert r["passed"], r["lines"]
    assert api.get("/api/v1/sections").json() == []
