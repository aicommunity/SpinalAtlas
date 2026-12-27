import pytest

from spinalatlas.core.paths import init_workspace
from spinalatlas.orchestrator.store import LEASE_S, Queue, QueueError


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def q(tmp_path, clock):
    q = Queue(init_workspace(tmp_path / "ws"), clock)
    q.register_worker("worker-local", "л", "h", ["nets"], {}, False)
    q.register_worker("worker-remote", "у", "h", ["nets"], {}, True, "t1")
    yield q
    q.close()


def one(q, **kw):
    return q.submit([{"type": "system.selftest", "params": {"seconds": 0}, **kw}], "тест")[0]


def test_import_commit_and_cancel_are_mutually_exclusive(q):
    item = {"id": "0"*16, "type": "system.selftest", "title": "тест", "params": {"seconds": 0}, "created_by": "тест"}
    (q.runs / item["id"]).mkdir()
    assert not q.resolve_import("aborted")
    with pytest.raises(QueueError):
        q.adopt([item], "aborted")
    assert not q.jobs()
    assert q.adopt([item], "published") == [item["id"]]
    assert q.resolve_import("published")
    assert q.adopt([item], "published") == [item["id"]]
    assert len(q.jobs()) == 1
    with pytest.raises(QueueError):
        q.adopt([item], "another")
    assert not q.resolve_import("another")


def test_result_appears_only_when_job_is_finished(q):
    j = one(q)
    got = q.lease("worker-local", [])
    (q.work / got["lease_id"] / "out.txt").write_text("x", encoding="utf-8")
    assert q.job(j["id"])["state"] == "running" and not (q.runs / j["id"]).exists()
    done = q.finish(got["lease_id"], True, {"a": 1})
    assert done["state"] == "done" and done["result"] == {"a": 1} and (q.runs / j["id"] / "out.txt").read_text(encoding="utf-8") == "x"
    assert q.lease("worker-local", []) is None


def test_restarted_worker_gives_its_jobs_back_at_once(q):
    j, other = one(q), one(q)
    q.lease("worker-local", [])
    q.lease("worker-remote", [])
    q.register_worker("worker-local", "л", "h", ["nets"], {}, False)  # связь восстановилась, процесс прежний: задача его
    assert q.job(j["id"])["state"] == "running"
    q.register_worker("worker-local", "л", "h", ["nets"], {}, False, fresh=True)
    assert q.job(j["id"])["state"] == "queued" and q.job(other["id"])["state"] == "running"


def test_lost_worker_returns_job_and_late_answer_is_rejected(q, clock):
    j = one(q)
    first = q.lease("worker-local", [])
    clock.now += LEASE_S + 1
    second = q.lease("worker-remote", [])
    assert second["job"]["id"] == j["id"] and second["job"]["attempt"] == 2 and second["lease_id"] != first["lease_id"]
    for call in (lambda: q.finish(first["lease_id"], True, {"late": 1}), lambda: q.heartbeat(first["lease_id"]), lambda: q.write_log(first["lease_id"], 0, b"x"),
                 lambda: q.out_path(first["lease_id"], "a.txt")):
        with pytest.raises(QueueError) as e:
            call()
        assert e.value.status == 409
    assert q.finish(second["lease_id"], True, {"ok": 1})["result"] == {"ok": 1}


def test_job_fails_after_last_attempt(q, clock):
    j = one(q)
    for _ in range(2):
        assert q.lease("worker-local", [])
        clock.now += LEASE_S + 1
    assert q.lease("worker-local", []) is None
    assert q.job(j["id"])["state"] == "failed" and "перестал отвечать" in q.job(j["id"])["error"]


def test_heartbeat_keeps_long_job(q, clock):
    one(q)
    got = q.lease("worker-local", [])
    for _ in range(10):
        clock.now += LEASE_S * 0.9
        assert q.heartbeat(got["lease_id"], 0.5, "шаг") == {"cancel": False, "timeout": False}
        assert q.sweep() == 0


def test_orchestrator_restart_keeps_running_job(tmp_path, clock):
    ws = init_workspace(tmp_path)
    q = Queue(ws, clock)
    q.register_worker("worker-local", "л", "h", [], {}, False)
    j = one(q)
    lease = q.lease("worker-local", [])["lease_id"]
    q.close()
    clock.now += 3600  # оркестратор долго стоял
    q = Queue(ws, clock)
    assert q.sweep() == 0 and q.finish(lease, True, {})["id"] == j["id"]
    q.close()


def test_chain_links_files_and_stops_on_failure(q):
    a, b, c = q.submit([{"type": "system.selftest", "params": {"seconds": 0}},
                        {"type": "system.selftest", "params": {"copy_input": "@0/out.txt"}, "after": [0]},
                        {"type": "system.selftest", "after": [1]}], "тест")
    assert (a["state"], b["state"], c["state"]) == ("queued", "waiting", "waiting") and a["group_id"] == c["group_id"]
    assert b["params"]["copy_input"] == f"runs/{a['id']}/out.txt"
    q.finish(q.lease("worker-local", [])["lease_id"], False, error="не вышло")
    assert [q.job(i["id"])["state"] for i in (a, b, c)] == ["failed", "failed", "failed"]
    with pytest.raises(QueueError):
        q.retry(b["id"])
    q.retry(a["id"]), q.retry(b["id"])
    q.finish(q.lease("worker-local", [])["lease_id"], True, {})
    assert q.job(b["id"])["state"] == "queued"


def test_cancel(q):
    a, b = one(q), one(q)
    assert q.cancel(b["id"])["state"] == "cancelled"
    got = q.lease("worker-local", [])
    assert q.cancel(a["id"])["state"] == "running" and q.heartbeat(got["lease_id"])["cancel"]
    # расчёт успел закончиться раньше, чем дошла просьба: пользователь всё равно видит отмену
    assert q.finish(got["lease_id"], True, {})["state"] == "cancelled" and not (q.runs / a["id"]).exists()


def test_worker_gets_only_suitable_jobs(q):
    ws = q.ws
    (ws / "images" / "a.png").write_bytes(b"1")
    check, = q.submit([{"type": "check.run", "params": {"check": "atlas"}}], "т")
    cells, = q.submit([{"type": "cells.segment", "params": {"image": "images/a.png"}}], "т")
    assert q.lease("worker-remote", []) is None  # одна задача местная, другой нужны сети
    assert q.lease("worker-remote", ["nets"])["job"]["id"] == cells["id"]
    assert q.lease("worker-local", ["nets"])["job"]["id"] == check["id"]


def test_priority_then_order(q):
    ids = [one(q, priority=p)["id"] for p in (0, 5, 0)]
    assert [q.lease("worker-local", [])["job"]["id"] for _ in ids] == [ids[1], ids[0], ids[2]]


def test_returned_job_keeps_its_attempts(q):
    j = one(q)
    for _ in range(5):
        q.give_back(q.lease("worker-local", [])["lease_id"])
    assert q.job(j["id"])["state"] == "queued" and q.job(j["id"])["attempt"] == 0


def test_first_log_recreates_missing_empty_log_directory(q):
    j = one(q)
    lease = q.lease("worker-local", [])["lease_id"]
    q.logs.rmdir()  # пустой каталог исчез после запуска очереди
    line = "начало\n".encode()
    with pytest.raises(QueueError) as error:
        q.write_log(lease, 3, line)
    assert error.value.status == 409 and not q.logs.exists()
    assert q.write_log(lease, 0, line) == len(line)
    assert q.read_log(j["id"])["text"] == "начало\n"
    assert not q.heartbeat(lease)["cancel"]
    assert q.finish(lease, True, {"ok": 1})["state"] == "done"


def test_log_resend_is_harmless(q):
    j = one(q)
    lease = q.lease("worker-local", [])["lease_id"]
    line = "шаг один\n".encode()
    assert q.write_log(lease, 0, line) == q.write_log(lease, 0, line) == len(line)
    q.write_log(lease, len(line), "нач".encode())
    r = q.read_log(j["id"])
    assert r["text"] == "шаг один\n" and not r["final"]  # незаконченная строка ждёт продолжения
    with pytest.raises(QueueError):
        q.write_log(lease, 999, b"x")


@pytest.mark.parametrize("bad", ["../x", "/etc/passwd", "a/../../x", "C:/x", "a\\..\\..\\x", "", "."])
def test_outputs_stay_inside_job_folder(q, bad):
    one(q)
    lease = q.lease("worker-local", [])["lease_id"]
    with pytest.raises(QueueError):
        q.out_path(lease, bad)


@pytest.mark.parametrize("item", [{"type": "нет"}, {"type": "system.selftest", "params": {"seconds": -1}}, {"type": "system.selftest", "params": {"лишнее": 1}},
                                  {"type": "system.selftest", "after": [0]}, {"type": "system.selftest", "params": {"copy_input": "@0/x"}}, {"type": "system.selftest", "depends_on": ["нет"]}])
def test_wrong_jobs_are_refused(q, item):
    with pytest.raises(QueueError):
        q.submit([item], "т")
    assert q.jobs() == []


def test_delete_removes_files_but_not_needed_ones(q):
    a, b = q.submit([{"type": "system.selftest", "params": {"seconds": 0}}, {"type": "system.selftest", "params": {"seconds": 0}, "after": [0]}], "т")
    with pytest.raises(QueueError):
        q.delete(a["id"])
    for _ in range(2):
        q.finish(q.lease("worker-local", [])["lease_id"], True, {})
    with pytest.raises(QueueError):
        q.delete(a["id"])
    q.delete(b["id"]), q.delete(a["id"])
    assert not (q.runs / a["id"]).exists() and q.jobs() == []


def test_work_by_section(q):
    a = one(q, section="s1")
    assert q.by_section() == {"s1": {"done": None, "open": 1, "failed": None}}
    q.finish(q.lease("worker-local", [])["lease_id"], False, error="плохой снимок")
    assert q.by_section()["s1"]["failed"] == {"id": a["id"], "error": "плохой снимок"}


def test_worker_that_can_do_only_one_thing(q):
    """Учебный поиск нейронов берёт только его, а не любую задачу, которой не нужны нейросети."""
    q.register_worker("w" * 8, "учебный", "h", ["nets"], {}, False)
    a = q.submit([{"type": "system.selftest", "params": {"seconds": 0}}, {"type": "cells.segment", "params": {"image": "x.png"}}], "кто-то")
    got = q.lease("w" * 8, ["nets"], ["cells.segment"])
    assert got["job"]["id"] == a[1]["id"] and q.lease("w" * 8, ["nets"], ["cells.segment"]) is None
    assert q.lease("w" * 8, ["nets"])["job"]["id"] == a[0]["id"]
