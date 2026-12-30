"""Очередь задач на SQLite.

Правила, на которых держится надёжность:
- задача отдаётся вычислителю в аренду; каждая выдача получает новый lease_id;
- результат принимается только по действующей аренде, поэтому опоздавший вычислитель не испортит и не удвоит его;
- готовые файлы появляются в runs/<задача> одним переименованием: наполовину записанного результата не бывает.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from pydantic import ValidationError

from .. import tasks

WAITING, QUEUED, RUNNING, DONE, FAILED, CANCELLED = "waiting", "queued", "running", "done", "failed", "cancelled"
OPEN, FINAL = (WAITING, QUEUED, RUNNING), (DONE, FAILED, CANCELLED)
LEASE_S = 30.0  # вычислитель отмечается раз в 2 секунды
_JSON = ("params", "needs", "depends_on", "result", "extra")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, seq INTEGER, type TEXT NOT NULL, title TEXT NOT NULL, params TEXT NOT NULL, needs TEXT NOT NULL,
  local_only INTEGER NOT NULL, priority INTEGER NOT NULL, state TEXT NOT NULL, depends_on TEXT NOT NULL,
  group_id TEXT, section TEXT, created_by TEXT NOT NULL, created_at REAL NOT NULL, started_at REAL, finished_at REAL,
  attempt INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL, timeout_s INTEGER NOT NULL,
  lease_id TEXT, lease_until REAL, worker_id TEXT, worker_name TEXT, cancel INTEGER NOT NULL DEFAULT 0,
  progress REAL NOT NULL DEFAULT 0, stage TEXT NOT NULL DEFAULT '', error TEXT, exit_code INTEGER, result TEXT, extra TEXT NOT NULL DEFAULT '{}');
CREATE INDEX IF NOT EXISTS jobs_state ON jobs (state, priority, seq);
CREATE INDEX IF NOT EXISTS jobs_section ON jobs (section, seq);
CREATE INDEX IF NOT EXISTS jobs_type ON jobs (type, seq);
CREATE INDEX IF NOT EXISTS jobs_lease ON jobs (lease_id);
CREATE TABLE IF NOT EXISTS imports (operation TEXT PRIMARY KEY, receipt TEXT);
CREATE TABLE IF NOT EXISTS workers (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, host TEXT NOT NULL, caps TEXT NOT NULL, info TEXT NOT NULL, remote INTEGER NOT NULL,
  token_id TEXT, first_seen REAL NOT NULL, last_seen REAL NOT NULL);
CREATE TABLE IF NOT EXISTS worker_tokens (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, hash TEXT NOT NULL, created_by TEXT NOT NULL, created_at REAL NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
"""


class QueueError(Exception):
    """Запрос нельзя выполнить. status — код HTTP."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def replace_dir(src: Path, dst: Path, tries: int = 40) -> None:
    """Переименование папки. На Windows антивирус может держать только что записанный файл доли секунды."""
    for n in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if n == tries - 1:
                raise
            time.sleep(0.1)


class Queue:
    def __init__(self, workspace: Path, clock=time.time):
        self.ws, self.clock = Path(workspace), clock
        self.runs, self.logs, self.work = self.ws / "runs", self.ws / "state" / "logs", self.ws / "runs" / ".work"
        for p in (self.runs, self.logs, self.work):
            p.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.ws / "state" / "queue.sqlite", check_same_thread=False, isolation_level=None, timeout=15)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.executescript(SCHEMA)
        if "extra" not in {r["name"] for r in self._db.execute("PRAGMA table_info(jobs)")}:  # очередь прежней сборки
            self._db.execute("ALTER TABLE jobs ADD COLUMN extra TEXT NOT NULL DEFAULT '{}'")
        # Оркестратор мог стоять дольше срока аренды. Вычислителям даётся время отметиться, прежде чем задачи вернутся в очередь
        self._db.execute("UPDATE jobs SET lease_until=? WHERE state=?", (self.clock() + 2 * LEASE_S, RUNNING))

    def close(self) -> None:
        with self._lock:
            self._db.close()

    @contextmanager
    def _tx(self):
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    # --- чтение ---
    def _view(self, r: sqlite3.Row) -> dict:
        d = dict(r)
        for k in _JSON:
            d[k] = json.loads(d[k]) if d[k] is not None else None
        d["local_only"], d["cancel"] = bool(d["local_only"]), bool(d["cancel"])
        d.pop("lease_id"), d.pop("lease_until")
        return d

    def job(self, job_id: str) -> dict:
        with self._lock:
            r = self._db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if r is None:
            raise QueueError("нет такой задачи", 404)
        return self._view(r)

    def by_section(self) -> dict[str, dict]:
        """Для каждого среза: последний готовый расчёт карты, сколько расчётов идёт и чем закончился последний неудачный."""
        out: dict[str, dict] = {}
        at = lambda s: out.setdefault(s, {"done": None, "open": 0, "failed": None})
        with self._lock:
            done = self._db.execute("SELECT id, section, type, result, finished_at, seq FROM jobs WHERE section IS NOT NULL AND state=? AND type LIKE 'section.%' AND json_extract(extra, '$.repeat_of') IS NULL ORDER BY seq", (DONE,)).fetchall()
            openn = self._db.execute(f"SELECT section, COUNT(*) FROM jobs WHERE section IS NOT NULL AND state IN ({','.join('?' * len(OPEN))}) GROUP BY section", OPEN).fetchall()
            bad = self._db.execute("SELECT id, section, error, seq FROM jobs WHERE section IS NOT NULL AND state=? ORDER BY seq", (FAILED,)).fetchall()
        latest_done: dict[str, sqlite3.Row] = {}
        last: dict[str, int] = {}
        for r in done:
            latest_done[r["section"]] = r
            last[r["section"]] = r["seq"]
        for sid, r in latest_done.items():
            at(sid)["done"] = {"id": r["id"], "type": r["type"], "result": json.loads(r["result"]) if r["result"] else None, "finished_at": r["finished_at"]}
        for r in openn:
            at(r[0])["open"] = r[1]
        for r in bad:
            if r["seq"] > last.get(r["section"], 0):  # после удачного расчёта прежняя ошибка не важна
                at(r["section"])["failed"] = {"id": r["id"], "error": r["error"]}
        return out

    def jobs(self, states: list[str] | None = None, section: str | None = None, group: str | None = None, type_: str | None = None,
             limit: int = 100, before: int | None = None) -> list[dict]:
        q, a = "SELECT * FROM jobs WHERE 1=1", []
        if states:
            q += f" AND state IN ({','.join('?' * len(states))})"
            a += states
        for column, v in (("section", section), ("group_id", group), ("type", type_)):
            if v:
                q += f" AND {column}=?"
                a.append(v)
        if before:
            q += " AND seq<?"
            a.append(before)
        with self._lock:
            return [self._view(r) for r in self._db.execute(q + " ORDER BY seq DESC LIMIT ?", (*a, min(limit, 500)))]

    def counts(self) -> dict[str, int]:
        with self._lock:
            return {r[0]: r[1] for r in self._db.execute("SELECT state, COUNT(*) FROM jobs GROUP BY state")}

    # --- постановка ---
    def submit(self, items: list[dict], created_by: str) -> list[dict]:
        """Ставит одну или несколько связанных задач. after — номера задач этого же списка, depends_on — готовые id.

        В строковых параметрах «@0/cells.npz» заменяется на путь к файлу результата задачи с этим номером.
        """
        if not items:
            raise QueueError("пустой список задач")
        ids = [uuid.uuid4().hex[:16] for _ in items]
        rows = []
        for n, it in enumerate(items):
            try:
                task = tasks.get(it["type"])
            except KeyError as e:
                raise QueueError(str(e.args[0]), 422) from e
            after = it.get("after") or []
            if any(not isinstance(k, int) or not 0 <= k < n for k in after):
                raise QueueError("after ссылается на задачу, которой ещё нет в списке", 422)

            def link(v, after=after):
                if isinstance(v, str) and v.startswith("@"):
                    k, _, rest = v[1:].partition("/")
                    if not k.isdigit() or int(k) not in after or not rest:
                        raise QueueError(f"ссылка {v} не соответствует списку after", 422)
                    return f"runs/{ids[int(k)]}/{rest}"
                return v
            try:
                params = task.params.model_validate({k: link(v) for k, v in (it.get("params") or {}).items()})
            except ValidationError as e:
                text = "; ".join(f"{'.'.join(map(str, q['loc']))}: {q['msg']}" for q in e.errors())
                raise QueueError(f"параметры задачи: {text}", 422) from e
            rows.append((task, params, [ids[k] for k in after] + list(it.get("depends_on") or []), it))
        now, group = self.clock(), uuid.uuid4().hex[:16] if len(items) > 1 else None
        with self._tx() as db:
            seq = (db.execute("SELECT MAX(seq) FROM jobs").fetchone()[0] or 0) + 1
            for n, (task, params, deps, it) in enumerate(rows):
                known = {r[0]: r[1] for d in deps for r in db.execute("SELECT id, state FROM jobs WHERE id=?", (d,))}
                if set(deps) - set(known):
                    raise QueueError("нет задачи, от которой зависит эта", 422)
                if any(s in (FAILED, CANCELLED) for s in known.values()):
                    raise QueueError("задача, от которой зависит эта, не выполнена", 409)
                state = QUEUED if all(s == DONE for s in known.values()) else WAITING
                db.execute("INSERT INTO jobs (id,seq,type,title,params,needs,local_only,priority,state,depends_on,group_id,section,created_by,created_at,max_attempts,timeout_s,extra)"
                           " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (ids[n], seq + n, task.name, (it.get("title") or task.title)[:200], params.model_dump_json(), json.dumps(task.needs), int(not task.remote),
                            int(it.get("priority") or 0), state, json.dumps(deps), group, it.get("section"), created_by, now, task.max_attempts, task.timeout_s, json.dumps(it.get("extra") or {}, ensure_ascii=False)))
        return [self.job(i) for i in ids]

    def resolve_import(self, operation: str) -> bool:
        """Есть квитанция — перенесено. Иначе запомним отмену, в том числе для запоздалого запроса."""
        with self._tx() as db:
            db.execute("INSERT OR IGNORE INTO imports(operation) VALUES (?)", (operation,))
            return db.execute("SELECT receipt FROM imports WHERE operation=?", (operation,)).fetchone()[0] is not None

    def adopt(self, items: list[dict], operation: str | None = None) -> list[str]:
        """Записывает готовые расчёты, принесённые архивом. Их файлы уже лежат в runs. Известные не трогает."""
        rows = []
        for it in items:
            if not re.fullmatch(r"[0-9a-f]{16}", str(it.get("id"))) or not (self.runs / it["id"]).is_dir():
                raise QueueError("у перенесённого расчёта нет файлов", 422)
            try:
                task = tasks.get(it["type"])
                rows.append((it, task, task.params.model_validate(it["params"])))
            except (KeyError, ValidationError) as e:
                raise QueueError(f"расчёт «{it.get('title')}» не подходит этой сборке: {str(e)[:300]}", 422) from e
        now = self.clock()
        with self._tx() as db:
            if operation:
                previous = db.execute("SELECT receipt FROM imports WHERE operation=?", (operation,)).fetchone()
                if previous:
                    if previous[0] is None or json.loads(previous[0]) != [it["id"] for it in items]:
                        raise QueueError("эта операция переноса отменена или уже занята", 409)
                    return json.loads(previous[0])
            known = {r[0] for r in db.execute("SELECT id FROM jobs")}
            seq = (db.execute("SELECT MAX(seq) FROM jobs").fetchone()[0] or 0) + 1
            new = [r for r in rows if r[0]["id"] not in known]
            if operation and len(new) != len(items):
                raise QueueError("номер расчёта уже занят, проверьте историю заданий", 409)
            known |= {r[0]["id"] for r in new}
            for n, (it, task, params) in enumerate(new):
                deps = [d for d in it.get("depends_on") or [] if d in known]
                if operation and len(deps) != len(it.get("depends_on") or []):
                    raise QueueError("в очереди нет исходного расчёта", 409)
                db.execute("INSERT INTO jobs (id,seq,type,title,params,needs,local_only,priority,state,depends_on,section,created_by,created_at,started_at,finished_at,attempt,max_attempts,timeout_s,worker_name,progress,result,extra)"
                           " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (it["id"], seq + n, task.name, str(it["title"])[:200], params.model_dump_json(), json.dumps(task.needs), int(not task.remote), 0, DONE, json.dumps(deps), it.get("section"),
                            str(it["created_by"]), float(it.get("created_at") or now), it.get("started_at"), float(it.get("finished_at") or now), int(it.get("attempt") or 1), task.max_attempts, task.timeout_s,
                            it.get("worker_name"), 1.0, json.dumps(it.get("result"), ensure_ascii=False), json.dumps(it.get("extra") or {}, ensure_ascii=False)))
            if operation:
                db.execute("INSERT INTO imports VALUES (?,?)", (operation, json.dumps([it["id"] for it in items])))
        return [it["id"] for it, _, _ in new]

    # --- вычислители ---
    def register_worker(self, worker_id: str, name: str, host: str, caps: list[str], info: dict, remote: bool, token_id: str | None = None, fresh: bool = False) -> None:
        """fresh — процесс вычислителя новый: задачи, выданные прежнему, возвращаются в очередь сразу, без ожидания аренды."""
        now = self.clock()
        with self._tx() as db:
            db.execute("INSERT INTO workers VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name, host=excluded.host, caps=excluded.caps,"
                       " info=excluded.info, remote=excluded.remote, token_id=excluded.token_id, last_seen=excluded.last_seen",
                       (worker_id, name[:80], host[:80], json.dumps(caps), json.dumps(info, ensure_ascii=False), int(remote), token_id, now, now))
            if fresh:
                db.execute("UPDATE jobs SET lease_until=0 WHERE state=? AND worker_id=?", (RUNNING, worker_id))
        if fresh:
            self.sweep()

    def workers(self) -> list[dict]:
        now = self.clock()
        with self._lock:
            rows = [dict(r) for r in self._db.execute("SELECT * FROM workers ORDER BY name")]
            busy: dict[str, list[str]] = {}
            for r in self._db.execute("SELECT worker_id, id FROM jobs WHERE state=?", (RUNNING,)):
                busy.setdefault(r[0], []).append(r[1])
        return [{**r, "caps": json.loads(r["caps"]), "info": json.loads(r["info"]), "remote": bool(r["remote"]), "online": now - r["last_seen"] < LEASE_S,
                 "jobs": busy.get(r["id"], [])} for r in rows]

    def forget_worker(self, worker_id: str) -> None:
        with self._tx() as db:
            if db.execute("SELECT 1 FROM jobs WHERE worker_id=? AND state=?", (worker_id, RUNNING)).fetchone():
                raise QueueError("вычислитель занят задачей", 409)
            db.execute("DELETE FROM workers WHERE id=?", (worker_id,))

    def lease(self, worker_id: str, caps: list[str], only: list[str] | None = None) -> dict | None:
        """Следующая задача, которую может выполнить вычислитель, или None. only — типы задач, кроме которых он ничего не умеет."""
        self.sweep()
        now = self.clock()
        with self._tx() as db:
            w = db.execute("SELECT * FROM workers WHERE id=?", (worker_id,)).fetchone()
            if w is None:
                raise QueueError("вычислитель не зарегистрирован", 404)
            db.execute("UPDATE workers SET last_seen=? WHERE id=?", (now, worker_id))
            # Задачи, которым нужны редкие возможности, вперёд: обычные может взять кто угодно
            rows = db.execute("SELECT * FROM jobs WHERE state=? ORDER BY priority DESC, needs='[]', seq", (QUEUED,)).fetchall()
            r = next((r for r in rows if set(json.loads(r["needs"])) <= set(caps) and not (r["local_only"] and w["remote"]) and (not only or r["type"] in only)), None)
            if r is None:
                return None
            lease_id = uuid.uuid4().hex
            db.execute("UPDATE jobs SET state=?, lease_id=?, lease_until=?, worker_id=?, worker_name=?, attempt=attempt+1, started_at=?, finished_at=NULL,"
                       " progress=0, stage='', error=NULL, exit_code=NULL WHERE id=?", (RUNNING, lease_id, now + LEASE_S, worker_id, w["name"], now, r["id"]))
        out = self.work / lease_id
        out.mkdir(parents=True)
        job = self.job(r["id"])
        return {"lease_id": lease_id, "job": job, "out": str(out), "workspace": str(self.ws)}

    def _held(self, db, lease_id: str) -> sqlite3.Row:
        r = db.execute("SELECT * FROM jobs WHERE lease_id=? AND state=?", (lease_id, RUNNING)).fetchone()
        if r is None:
            raise QueueError("аренда задачи закончилась", 409)
        return r

    def lease_owner(self, lease_id: str) -> str | None:
        """Идентификатор токена вычислителя, владеющего активной арендой (None — локальный вычислитель)."""
        with self._lock:
            r = self._db.execute(
                "SELECT w.token_id FROM jobs j LEFT JOIN workers w ON w.id = j.worker_id WHERE j.lease_id=? AND j.state=?",
                (lease_id, RUNNING),
            ).fetchone()
            if r is None:
                raise QueueError("аренда задачи закончилась", 409)
            return r["token_id"]

    def input_files(self, lease_id: str) -> list[str]:
        with self._lock:
            r = self._held(self._db, lease_id)
        task = tasks.get(r["type"])
        return task.inputs(task.params.model_validate_json(r["params"]), self.ws)

    def heartbeat(self, lease_id: str, progress: float | None = None, stage: str | None = None) -> dict:
        now = self.clock()
        with self._tx() as db:
            r = self._held(db, lease_id)
            db.execute("UPDATE jobs SET lease_until=?, progress=COALESCE(?,progress), stage=COALESCE(?,stage) WHERE id=?",
                       (now + LEASE_S, progress, stage[:200] if stage else None, r["id"]))
            db.execute("UPDATE workers SET last_seen=? WHERE id=?", (now, r["worker_id"]))
            return {"cancel": bool(r["cancel"]), "timeout": now - r["started_at"] > r["timeout_s"]}

    def finish(self, lease_id: str, ok: bool, result: dict | None = None, error: str | None = None, exit_code: int | None = None, retry: bool = False) -> dict:
        now = self.clock()
        old_dir: Path | None = None
        with self._tx() as db:
            r = self._held(db, lease_id)
            out = self.work / lease_id
            if ok and not r["cancel"]:
                final = self.runs / r["id"]
                if final.exists():  # повторный запуск: прежний результат убирается переименованием, а удаление идёт вне транзакции
                    old_dir = self.work / f"old-{uuid.uuid4().hex}"
                    replace_dir(final, old_dir)
                replace_dir(out, final)
                db.execute("UPDATE jobs SET state=?, progress=1, stage='Готово', result=?, exit_code=?, finished_at=?, lease_id=NULL, lease_until=NULL WHERE id=?",
                           (DONE, json.dumps(result or {}, ensure_ascii=False), exit_code, now, r["id"]))
                self._release_waiting(db, r["id"])
            elif r["cancel"]:
                db.execute("UPDATE jobs SET state=?, stage='', error='Отменена', finished_at=?, lease_id=NULL, lease_until=NULL WHERE id=?", (CANCELLED, now, r["id"]))
                self._fail_dependents(db, r["id"], now)
            else:
                self._failed(db, r, error or "задача завершилась с ошибкой", exit_code, retry, now)
            job_id = r["id"]
        if old_dir is not None:
            shutil.rmtree(old_dir, ignore_errors=True)
        shutil.rmtree(self.work / lease_id, ignore_errors=True)
        return self.job(job_id)

    def give_back(self, lease_id: str) -> None:
        """Вычислитель останавливается сам: задача возвращается в очередь, попытка не засчитывается."""
        with self._tx() as db:
            r = self._held(db, lease_id)
            if r["cancel"]:
                db.execute("UPDATE jobs SET state=?, stage='', error='Отменена', finished_at=?, lease_id=NULL, lease_until=NULL WHERE id=?", (CANCELLED, self.clock(), r["id"]))
                self._fail_dependents(db, r["id"], self.clock())
            else:
                db.execute("UPDATE jobs SET state=?, stage='', progress=0, attempt=attempt-1, lease_id=NULL, lease_until=NULL WHERE id=?", (QUEUED, r["id"]))
        shutil.rmtree(self.work / lease_id, ignore_errors=True)

    def _failed(self, db, r, error: str, exit_code: int | None, retry: bool, now: float) -> None:
        if retry and r["attempt"] < r["max_attempts"]:
            db.execute("UPDATE jobs SET state=?, stage='', progress=0, error=?, exit_code=?, lease_id=NULL, lease_until=NULL WHERE id=?", (QUEUED, error, exit_code, r["id"]))
            return
        db.execute("UPDATE jobs SET state=?, error=?, exit_code=?, finished_at=?, lease_id=NULL, lease_until=NULL WHERE id=?", (FAILED, error[:4000], exit_code, now, r["id"]))
        self._fail_dependents(db, r["id"], now)

    def _release_waiting(self, db, job_id: str) -> None:
        for r in db.execute("SELECT id, depends_on FROM jobs WHERE state=?", (WAITING,)).fetchall():
            deps = json.loads(r["depends_on"])
            if job_id in deps and all(db.execute("SELECT state FROM jobs WHERE id=?", (d,)).fetchone()[0] == DONE for d in deps):
                db.execute("UPDATE jobs SET state=? WHERE id=?", (QUEUED, r["id"]))

    def _fail_dependents(self, db, job_id: str, now: float) -> None:
        for r in db.execute("SELECT id, depends_on FROM jobs WHERE state IN (?,?)", (WAITING, QUEUED)).fetchall():
            if job_id in json.loads(r["depends_on"]):
                db.execute("UPDATE jobs SET state=?, error='Не выполнена предыдущая задача', finished_at=? WHERE id=?", (FAILED, now, r["id"]))
                self._fail_dependents(db, r["id"], now)

    def sweep(self) -> int:
        """Возвращает в очередь задачи пропавших вычислителей."""
        now, gone = self.clock(), []
        with self._tx() as db:
            for r in db.execute("SELECT * FROM jobs WHERE state=? AND lease_until<?", (RUNNING, now)).fetchall():
                gone.append(r["lease_id"])
                if r["cancel"]:
                    db.execute("UPDATE jobs SET state=?, stage='', error='Отменена', finished_at=?, lease_id=NULL, lease_until=NULL WHERE id=?", (CANCELLED, now, r["id"]))
                    self._fail_dependents(db, r["id"], now)
                else:
                    self._failed(db, r, "вычислитель перестал отвечать", None, True, now)
        for lease_id in gone:
            shutil.rmtree(self.work / lease_id, ignore_errors=True)
        return len(gone)

    # --- управление ---
    def cancel(self, job_id: str) -> dict:
        now = self.clock()
        with self._tx() as db:
            r = db.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
            if r is None:
                raise QueueError("нет такой задачи", 404)
            if r["state"] in FINAL:
                raise QueueError("задача уже завершена", 409)
            if r["state"] == RUNNING:  # файлы и процессы убирает вычислитель, поэтому здесь только просьба
                db.execute("UPDATE jobs SET cancel=1, stage='Останавливается' WHERE id=?", (job_id,))
            else:
                db.execute("UPDATE jobs SET state=?, cancel=1, error='Отменена', finished_at=? WHERE id=?", (CANCELLED, now, job_id))
                self._fail_dependents(db, job_id, now)
        return self.job(job_id)

    def retry(self, job_id: str) -> dict:
        with self._tx() as db:
            r = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if r is None:
                raise QueueError("нет такой задачи", 404)
            if r["state"] not in (FAILED, CANCELLED):
                raise QueueError("повторить можно только неудавшуюся или отменённую задачу", 409)
            deps = [db.execute("SELECT state FROM jobs WHERE id=?", (d,)).fetchone() for d in json.loads(r["depends_on"])]
            if any(d is None or d[0] in (FAILED, CANCELLED) for d in deps):
                raise QueueError("сначала повторите предыдущую задачу", 409)
            state = QUEUED if all(d[0] == DONE for d in deps) else WAITING
            db.execute("UPDATE jobs SET state=?, cancel=0, error=NULL, exit_code=NULL, progress=0, stage='', started_at=NULL, finished_at=NULL,"
                       " max_attempts=attempt+? WHERE id=?", (state, tasks.get(r["type"]).max_attempts, job_id))
        return self.job(job_id)

    def delete(self, job_id: str) -> None:
        """Удаляет завершённую задачу вместе с файлами результата."""
        with self._tx() as db:
            r = db.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
            if r is None:
                raise QueueError("нет такой задачи", 404)
            if r["state"] not in FINAL:
                raise QueueError("сначала остановите задачу", 409)
            if any(job_id in json.loads(q[0]) for q in db.execute("SELECT depends_on FROM jobs WHERE depends_on LIKE ?", (f'%"{job_id}"%',))):
                raise QueueError("результат нужен другой задаче: удалите сначала её", 409)
            db.execute("DELETE FROM jobs WHERE id=?", (job_id,))
        shutil.rmtree(self.runs / job_id, ignore_errors=True)
        for p in self.logs.glob(f"{job_id}.*.log"):
            p.unlink(missing_ok=True)

    # --- журнал и файлы ---
    def write_log(self, lease_id: str, offset: int, data: bytes, max_bytes: int = 64 << 20) -> int:
        """Пишет кусок журнала по смещению: повторная отправка того же куска ничего не портит."""
        with self._lock:
            r = self._held(self._db, lease_id)
            p = self.logs / f"{r['id']}.{r['attempt']}.log"
            size = p.stat().st_size if p.exists() else 0
            if offset > size:
                raise QueueError(f"пропущен кусок журнала: ожидалось {size}", 409)
            if offset + len(data) > max_bytes:
                raise QueueError("журнал задачи превысил предельный размер", 413)
            if offset == 0:
                # Пустую папку могли убрать после старта. Не восстанавливаем отсутствующее состояние очереди.
                self.logs.mkdir(exist_ok=True)
            with open(p, "r+b" if p.exists() else "w+b") as f:
                f.seek(offset)
                f.write(data)
                return f.tell()

    def read_log(self, job_id: str, attempt: int | None = None, offset: int = 0, limit: int = 262144) -> dict:
        job = self.job(job_id)
        attempt = attempt or job["attempt"]
        p = self.logs / f"{job_id}.{attempt}.log"
        data = b""
        if p.exists():
            with open(p, "rb") as f:
                f.seek(offset)
                data = f.read(limit)
        if job["state"] == RUNNING and attempt == job["attempt"]:  # не резать строку и букву пополам
            data = data[:data.rfind(b"\n") + 1]
        return {"attempt": attempt, "attempts": job["attempt"], "offset": offset + len(data), "text": data.decode("utf-8", "replace"), "final": job["state"] in FINAL}

    def out_path(self, lease_id: str, relative: str) -> Path:
        with self._lock:
            self._held(self._db, lease_id)
        return inside(self.work / lease_id, relative)


def inside(root: Path, relative: str) -> Path:
    """Путь внутри папки. Защита от «..», абсолютных путей и ссылок наружу."""
    if not relative or "\\" in relative or ":" in relative or relative.startswith("/"):
        raise QueueError("недопустимое имя файла", 400)
    root = root.resolve()
    p = (root / relative).resolve()
    if p == root or not p.is_relative_to(root):
        raise QueueError("недопустимое имя файла", 400)
    return p
