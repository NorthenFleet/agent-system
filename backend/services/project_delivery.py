"""Project delivery. User-entered dates are calendar dates in Asia/Shanghai.

The existing project ledger stays authoritative. Delivery adds only append-only
history, explicit links, weekly captures and review records. No task status,
approval or agent assignment is changed by any delivery endpoint.
"""
from __future__ import annotations

import asyncio
from collections import defaultdict, deque
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import json
import logging
import sqlite3
from uuid import uuid4

logger = logging.getLogger(__name__)
BJ = timezone(timedelta(hours=8))
DAY = timedelta(days=1)


class DeliveryError(ValueError):
    def __init__(self, message, code=422):
        self.code = code
        super().__init__(message)


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _date(raw):
    value = _text(raw)
    if len(value) == 10:
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            pass
    return ""


def _created(raw):
    try:
        stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if not stamp.tzinfo:
            stamp = stamp.replace(tzinfo=BJ)
        return stamp.astimezone(BJ).date().isoformat()
    except (AttributeError, TypeError, ValueError):
        return ""


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _read(value, default):
    if isinstance(value, type(default)):
        return value
    try:
        obj = json.loads(value)
        return obj if isinstance(obj, type(default)) else default
    except (TypeError, ValueError):
        return default


def _list(a):
    return [s for s in a if _text(s)] if isinstance(a, list) else []


def _today():
    return datetime.now(BJ)


def monday(week_start=None):
    if week_start:
        if not _date(week_start) or date.fromisoformat(week_start).weekday() or week_start > "9999-12-25":
            raise DeliveryError("周期起始日须为有效的周一")
        return date.fromisoformat(week_start)
    today = _today().date()
    return today - DAY * today.weekday()


def ensure_schema(db):
    # All tables are additive. Never rewrite historical project records on startup.
    db.executescript("""
    CREATE TABLE IF NOT EXISTS project_delivery_weeks (
      project_id TEXT NOT NULL, week_start TEXT NOT NULL,
      captured_at TEXT NOT NULL, plan TEXT NOT NULL,
      PRIMARY KEY (project_id, week_start)
    );
    CREATE TABLE IF NOT EXISTS project_delivery_history (
      id INTEGER PRIMARY KEY, project_id TEXT NOT NULL, task_id TEXT NOT NULL,
      at TEXT NOT NULL, actor TEXT NOT NULL, before_json TEXT NOT NULL,
      after_json TEXT NOT NULL, reason TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_delivery_history ON project_delivery_history(project_id,task_id);
    CREATE TABLE IF NOT EXISTS project_delivery_links (
      project_id TEXT NOT NULL, task_id TEXT NOT NULL, mission_id TEXT NOT NULL,
      linked_version INTEGER NOT NULL, actor TEXT NOT NULL, at TEXT NOT NULL,
      PRIMARY KEY (project_id, mission_id)
    );
    CREATE TABLE IF NOT EXISTS project_delivery_actions (
      id TEXT PRIMARY KEY, project_id TEXT NOT NULL, task_id TEXT NOT NULL,
      issue TEXT NOT NULL, action TEXT NOT NULL, owner TEXT NOT NULL,
      reviewer TEXT NOT NULL, due_on TEXT NOT NULL, created_at TEXT NOT NULL, actor TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_delivery_actions ON project_delivery_actions(project_id,task_id);
    CREATE TABLE IF NOT EXISTS project_delivery_reviews (
      id INTEGER PRIMARY KEY, action_id TEXT NOT NULL REFERENCES project_delivery_actions(id),
      passed INTEGER NOT NULL, evidence TEXT NOT NULL, verified_at TEXT NOT NULL, actor TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_delivery_reviews ON project_delivery_reviews(action_id);
    """)


@contextmanager
def connection(write=False):
    from unified_data_manager import unified_data_manager
    with unified_data_manager.connect() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='project_delivery_reviews'").fetchone():
            ensure_schema(db)
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db


@contextmanager
def locked_project():
    """Serialize context edits with ProjectManager's read/modify/write cycle."""
    import fcntl
    from project_manager import project_manager
    with open(project_manager._lock_path(), "a", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        with connection(write=True) as db:
            yield db


def _project_ids(db):
    return [r[0] for r in db.execute("SELECT id FROM projects ORDER BY id")]


def _tasks(db, project_id):
    if not db.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
        raise DeliveryError("项目不存在", 404)
    tasks = {}
    for record in db.execute("""SELECT id,title,status,created_at,updated_at,dependencies,context
        FROM project_tasks WHERE project_id=? ORDER BY created_at,id""", (project_id,)):
        t = dict(record)
        t["ctx"] = _read(t["context"], {})
        t["deps"] = _list(_read(t["dependencies"], []))
        tasks[t["id"]] = t
    return tasks


def _actual(t):
    ctx = t["ctx"]
    if t["status"] != "accepted" or not _text(ctx.get("acceptance_evidence")):
        return ""
    version = str(ctx.get("plan_version") or "")
    receipt_version = str(ctx.get("acceptance_plan_version") or "")
    if version and version != receipt_version:
        return ""
    return _date(ctx.get("accepted_on"))


def _schedule(ctx):
    return {
        "start_on": _date(ctx.get("planned_start_on")),
        "end_on": _date(ctx.get("planned_end_on")),
    }


def _due(ctx):
    return (_date(ctx.get("planned_end_on")) or _date(ctx.get("milestone_on"))
            or _date(ctx.get("acceptance_due_on")) or _date(ctx.get("deadline")))


def _meta(ctx):
    return {
        "owner": _text(ctx.get("owner")),
        "next": _text(ctx.get("next", ctx.get("next_step"))),
        "next_follow_up_on": _date(ctx.get("next_follow_up_on")),
        "blocker": _text(ctx.get("blocker")),
        **_schedule(ctx),
    }



def _mission_connection():
    # Command Center can run on PostgreSQL even when project data lives
    # in the unified SQLite ledger. Never fall back to a stale local mirror.
    from services.command_center_service import command_center_service
    return command_center_service.connect()


def _missions(actor, project_id=None):
    """Persisted owner + project are mandatory, even for admin accounts."""
    if not actor:
        return {}
    sql = """SELECT m.id AS mission_id,m.project_id,m.title,m.status,m.plan_version,
             m.context_json, s.agent_id AS agent,s.title AS step
             FROM orchestration_missions m LEFT JOIN mission_steps s
             ON s.id=m.current_step_id AND s.mission_id=m.id AND s.plan_version=m.plan_version
             WHERE m.owner_user_id=? AND m.project_id IS NOT NULL AND m.project_id<>''"""
    params = [actor]
    if project_id:
        sql += " AND m.project_id=?"
        params.append(project_id)
    records = defaultdict(dict)
    with _mission_connection() as source:
        rows = source.execute(sql + " ORDER BY m.updated_at DESC,m.id", tuple(params)).fetchall()
    for row in rows:
        record = dict(row)
        ctx = _read(record.pop("context_json"), {})
        metadata = ctx.get("metadata")
        paths = [ctx]
        if isinstance(metadata, dict):
            paths.append(metadata)
            if isinstance(metadata.get("context"), dict):
                paths.append(metadata["context"])
        ids = {_text(item.get(key)) for item in paths for key in ("project_task_id", "task_id")}
        ids.discard("")
        record["_task"] = ids.pop() if len(ids) == 1 else ""
        record["agent"] = record["agent"] or ""
        record["step"] = record["step"] or ""
        records[record.pop("project_id")][record["mission_id"]] = record
    return records


def _link_map(db, project_id, tasks, missions):
    links = defaultdict(list)
    for row in db.execute("""SELECT task_id,mission_id FROM project_delivery_links
                              WHERE project_id=?""", (project_id,)):
        if row["mission_id"] in missions and row["task_id"] in tasks:
            links[row["mission_id"]].append(row["task_id"])
    for mid, m in missions.items():
        if m["_task"] in tasks:
            links[mid].append(m["_task"])
    for tid, task in tasks.items():
        ctx = task["ctx"]
        for mid in [*(_list(ctx.get("mission_ids"))), _text(ctx.get("mission_id"))]:
            if mid in missions:
                links[mid].append(tid)
    # An ambiguous legacy mapping never associates by title or by guess.
    return {mid: tids[0] for mid, tids in links.items() if len(set(tids)) == 1}


def _public(m):
    return {k: v for k, v in m.items() if not k.startswith("_")}


def _history(db, project_id):
    by_task = defaultdict(list)
    for row in db.execute("""SELECT * FROM project_delivery_history
                         WHERE project_id=? ORDER BY id""", (project_id,)):
        before, after = (_read(row[k], {}) for k in ("before_json", "after_json"))
        if _schedule_fields(before) == _schedule_fields(after):
            continue
        by_task[row["task_id"]].append({
            "at": row["at"], "reason": row["reason"],
            **_schedule_fields(after), "previous": _schedule_fields(before),
        })
    return by_task


def _schedule_fields(meta):
    return {k: meta.get(k, "") for k in ("start_on", "end_on")}


def _forecast(extra, today):
    # Earliest finish under finish-to-start dependencies, calendar days.
    left = {}
    for tid, item in extra.items():
        deps = item["depends_on"]
        left[tid] = len(deps)
        for dep in deps:
            if dep in extra:
                extra[dep]["affects"].append(tid)
    ready = deque(tid for tid in extra if not left[tid])
    while ready:
        tid = ready.popleft()
        item = extra[tid]
        if item["actual_on"]:
            item["forecast_reason"] = "已按项目验收日期及回执核对"
        elif not (item["start_on"] and item["end_on"] and item["end_on"] >= item["start_on"]):
            item["forecast_reason"] = "缺少有效计划起止日，暂不预测"
        else:
            start, end = map(date.fromisoformat, (item["start_on"], item["end_on"]))
            new_start = start
            reasons = []
            for dep in item["depends_on"]:
                finish = extra[dep]["actual_on"] or extra[dep]["forecast_end_on"]
                if not finish:
                    item["forecast_reason"] = "前置任务 " + dep + " 尚无可核对日期"
                    break
                dt = date.fromisoformat(finish)
                if dt >= new_start:
                    new_start = dt + DAY if dt < date.max else dt
                    reasons.append(dep + " 于 " + finish + " 结束，次日可开始")
            else:
                # An overdue, unaccepted task has no trustworthy remaining duration.
                if (date.max - new_start) < (end - start):
                    item["forecast_reason"] = "预计日期超出范围"
                elif new_start + (end - start) < today:
                    item["forecast_reason"] = "计划已过，尚无验收回执，请更新预计日期"
                else:
                    item["forecast_start_on"] = new_start.isoformat()
                    item["forecast_end_on"] = (new_start + (end - start)).isoformat()
                    item["forecast_reason"] = "；".join(reasons + ["沿用最新排期工期，按自然日"])
        for next_id in item["affects"]:
            left[next_id] -= 1
            if not left[next_id]:
                ready.append(next_id)
    for tid, item in extra.items():
        if left[tid]:
            item["forecast_reason"] = "依赖不存在或包含循环，需核对"
        end = item["actual_on"] or item["forecast_end_on"]
        baseline = item["baseline_end_on"] or item["deadline"]
        if end and baseline:
            item["delay_days"] = (date.fromisoformat(end) - date.fromisoformat(baseline)).days


def _extras(db, project_id, tasks, missions):
    links = _link_map(db, project_id, tasks, missions)
    revisions = _history(db, project_id)
    result = {}
    for tid, t in tasks.items():
        ctx = t["ctx"]
        history = revisions[tid]
        original = _schedule(ctx)
        for revision in history:
            candidates = [revision["previous"], revision]
            first = next((s for s in candidates if s["start_on"] and s["end_on"]), None)
            if first:
                original = first
                break
        result[tid] = {
            **_meta(ctx),
            "deadline": _date(ctx.get("deadline")),
            "milestone": _text(ctx.get("milestone")),
            "missions": [_public(m) for mid, m in missions.items() if links.get(mid) == tid],
            "depends_on": list(dict.fromkeys(t["deps"])), "affects": [],
            "baseline_start_on": original["start_on"], "baseline_end_on": original["end_on"],
            "revisions": history, "actual_on": _actual(t), "delay_days": None,
            "forecast_start_on": "", "forecast_end_on": "", "forecast_reason": "",
        }
    _forecast(result, _today().date())
    return result


def capture_week(db, now):
    """Capture once on Monday only. A late startup cannot reconstruct midnight."""
    if now.weekday():
        return
    first = now.date().isoformat()
    last = (now.date() + 6 * DAY).isoformat()
    for pid in _project_ids(db):
        if db.execute("""SELECT 1 FROM project_delivery_weeks
                         WHERE project_id=? AND week_start=?""", (pid, first)).fetchone():
            continue
        plan = {}
        for tid, t in _tasks(db, pid).items():
            ctx = t["ctx"]
            due = _due(ctx)
            if not (first <= due <= last):
                continue
            if t["status"] in ("archived", "cancelled") or (_actual(t) and _actual(t) < first):
                continue
            if _created(t["created_at"]) >= first:
                continue
            plan[tid] = {"title": t["title"], "created_at": t["created_at"],
                         "updated_at": t["updated_at"], "plan_version": str(ctx.get("plan_version") or ""),
                         "due_on": due, **_schedule(ctx)}
        db.execute("""INSERT OR IGNORE INTO project_delivery_weeks
            (project_id,week_start,captured_at,plan) VALUES(?,?,?,?)""",
            (pid, first, now.isoformat(), _json(plan)))


def _initialize():
    with connection(write=True) as db:
        capture_week(db, _today())


async def snapshot_loop():
    while True:
        try:
            await asyncio.to_thread(_initialize)
            now = _today()
            next_week = (now + (7 - now.weekday()) * DAY).replace(
                hour=0, minute=0, second=0, microsecond=0)
            await asyncio.sleep(max(1, (next_week - now).total_seconds()))
        except Exception:
            logger.exception("Could not capture delivery week. Retrying in 60 seconds.")
            await asyncio.sleep(60)


def _weekly(db, project_id, tasks, start):
    first = start.isoformat()
    last = (start + DAY * 6).isoformat()
    row = db.execute("SELECT * FROM project_delivery_weeks WHERE project_id=? AND week_start=?",
                     (project_id, first)).fetchone()
    plan = _read(row["plan"], {}) if row else {}
    captured_at = row["captured_at"] if row else ""
    kind = "missing"
    if row:
        kind = "monday" if captured_at[11:16] == "00:00" else "late"
    added, accepted, carry, missing, verified, changed = [], [], [], [], [], []
    for tid, t in tasks.items():
        actual = _actual(t)
        created = _created(t["created_at"])
        if first <= created <= last:
            added.append(tid)
        if t["status"] in {"accepted", "completed", "done"} and not actual:
            missing.append(tid)
        if not first <= actual <= last:
            continue
        accepted.append(tid)
        if tid in plan:
            original = plan[tid]
            if (original["created_at"] == t["created_at"]
                    and original["plan_version"] == str(t["ctx"].get("plan_version") or "")):
                verified.append(tid)
            else:
                changed.append(tid)
        elif row and created and created < first:
            carry.append(tid)
    return dict(week_start=first, week_end=last, captured_at=captured_at, baseline_kind=kind,
                planned=list(plan), baseline=plan, accepted=accepted, added=added,
                planned_accepted=verified, version_changed=changed, carryover=carry,
                missing_evidence=missing,
                rate=round(len(verified) / len(plan) * 100, 1) if plan else None)


def _actions(db, pid):
    actions = []
    reviews = defaultdict(list)
    for row in db.execute("""SELECT r.* FROM project_delivery_reviews r
        JOIN project_delivery_actions a ON a.id=r.action_id WHERE a.project_id=?
        ORDER BY r.id DESC""", (pid,)):
        reviews[row["action_id"]].append(dict(row))
    for row in db.execute("""SELECT * FROM project_delivery_actions WHERE project_id=?
                             ORDER BY due_on, created_at""", (pid,)):
        history = reviews[row["id"]]
        most_recent = history[0] if history else {}
        status = ("verified" if most_recent["passed"] else "failed") if history else "open"
        actions.append({**dict(row), "status": status, "evidence": most_recent.get("evidence", ""),
                        "verified_at": most_recent.get("verified_at", ""), "reviews": history})
    return actions


def report(db, pid, actor, week):
    tasks = _tasks(db, pid)
    missions = _missions(actor, pid).get(pid, {})
    return dict(tasks=_extras(db, pid, tasks, missions), actions=_actions(db, pid),
                weekly=_weekly(db, pid, tasks, week), missions=[_public(m) for m in missions.values()])


def summary(db, actor):
    missions = _missions(actor)
    results, counts = [], {}
    for pid in _project_ids(db):
        tasks = _tasks(db, pid)
        counts[pid] = sum(a["status"] != "verified" for a in _actions(db, pid))
        for tid, extra in _extras(db, pid, tasks, missions.get(pid, {})).items():
            keys = ("owner", "next_follow_up_on", "next", "blocker", "actual_on",
                    "delay_days", "affects", "deadline")
            results.append(dict(project_id=pid, task_id=tid,
                                mission_ids=[m["mission_id"] for m in extra["missions"]],
                                **{key: extra[key] for key in keys}))
    return {"tasks": results, "open_actions": counts}


def create_action(db, pid, actor, data):
    if data["task_id"] not in _tasks(db, pid):
        raise DeliveryError("任务不属于当前项目", 404)
    if not _date(data["due_on"]) or not all(_text(data.get(k)) for k in ("issue", "action", "owner", "reviewer")):
        raise DeliveryError("请填写问题、改进措施、负责人、复验人和有效期限")
    aid = uuid4().hex
    db.execute("""INSERT INTO project_delivery_actions
        (id,project_id,task_id,issue,action,owner,reviewer,due_on,created_at,actor)
        VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (aid, pid, data["task_id"], data["issue"], data["action"], data["owner"],
         data["reviewer"], data["due_on"], _today().isoformat(), actor))
    return {"id": aid}


def verify_action(db, pid, aid, actor, passed, evidence):
    action = db.execute("""SELECT a.* FROM project_delivery_actions a JOIN project_tasks t
        ON a.project_id=t.project_id AND a.task_id=t.id WHERE a.project_id=? AND a.id=?""",
        (pid, aid)).fetchone()
    if not action:
        raise DeliveryError("复验事项不存在或任务已移除", 404)
    if db.execute("SELECT 1 FROM project_delivery_reviews WHERE action_id=? AND passed=1", (aid,)).fetchone():
        raise DeliveryError("该项已复验通过", 409)
    if not _text(evidence):
        raise DeliveryError("必须填写可核查的复验依据")
    stamp = _today().isoformat()
    db.execute("""INSERT INTO project_delivery_reviews
        (action_id,passed,evidence,verified_at,actor) VALUES(?,?,?,?,?)""",
        (aid, int(passed), evidence.strip(), stamp, actor))
    return {"id": aid, "verified_at": stamp, "status": "verified" if passed else "failed"}


def _check_dependencies(tasks, tid, requested):
    if any(i not in tasks for i in requested):
        raise DeliveryError("只能选择同一项目内的前置任务")
    seen, stack = set(), list(requested)
    while stack:
        other = stack.pop()
        if other == tid:
            raise DeliveryError("不能建立循环依赖")
        if other not in seen and other in tasks:
            seen.add(other)
            stack.extend(tasks[other]["deps"])


def _validate_links(db, pid, tid, tasks, actor, mission_ids):
    missions = _missions(actor, pid).get(pid, {})
    if not set(mission_ids).issubset(missions):
        raise DeliveryError("执行任务不存在、归属不同或无权限", 403)
    task = tasks[tid]
    legacy = {_text(task["ctx"].get("mission_id")), *_list(task["ctx"].get("mission_ids"))}
    legacy.update(mid for mid, item in missions.items() if item["_task"] == tid)
    if (legacy & set(missions)) - set(mission_ids):
        raise DeliveryError("已有来源记录中的明确关联不能在工作台解除", 409)
    for mid in mission_ids:
        source = missions[mid]["_task"]
        if source in tasks and source != tid:
            raise DeliveryError("执行记录已指向另一项任务", 409)
        for other_id, other in tasks.items():
            ctx = other["ctx"]
            if other_id != tid and mid in [_text(ctx.get("mission_id")), *_list(ctx.get("mission_ids"))]:
                raise DeliveryError("执行记录已指向另一项任务", 409)
    links = _link_map(db, pid, tasks, missions)
    before = [mid for mid in links if links[mid] == tid]
    if any(mid in links and links[mid] != tid for mid in mission_ids):
        raise DeliveryError("该执行已关联同项目内其他任务，请先解除原关联", 409)
    return missions, before


def update_task(db, pid, tid, actor, data):
    tasks = _tasks(db, pid)
    if tid not in tasks:
        raise DeliveryError("任务不属于当前项目", 404)
    t = tasks[tid]
    ctx = t["ctx"]
    if t["context"]:
        # Check valid JSON before replacing a legacy context.
        try:
            if not isinstance(json.loads(t["context"]), dict):
                raise ValueError()
        except ValueError:
            raise DeliveryError("原任务上下文格式异常，未做修改", 409)
    stamp = _today().isoformat()
    before = dict(**_meta(ctx), depends_on=t["deps"])
    if "next_follow_up_on" in data and data["next_follow_up_on"] and not _date(data["next_follow_up_on"]):
        raise DeliveryError("下次跟进日期格式无效")
    for field in ("owner", "next", "next_follow_up_on", "blocker"):
        if field in data:
            ctx[field] = _text(data[field])
    if "start_on" in data or "end_on" in data:
        start, end = data.get("start_on", before["start_on"]), data.get("end_on", before["end_on"])
        if bool(start) != bool(end) or (start and (not _date(start) or not _date(end) or start > end)):
            raise DeliveryError("请同时填写有效起止日，且结束日不能早于开始日")
        ctx["planned_start_on"], ctx["planned_end_on"] = start, end
    deps = t["deps"]
    if "depends_on" in data:
        deps = list(dict.fromkeys(data["depends_on"]))
        if deps != t["deps"]:
            _check_dependencies(tasks, tid, deps)
    after = dict(**_meta(ctx), depends_on=deps)
    task_changed = before != after
    if "mission_ids" in data:
        requested = list(dict.fromkeys(data["mission_ids"]))
        missions, current = _validate_links(db, pid, tid, tasks, actor, requested)
        before["mission_ids"], after["mission_ids"] = sorted(current), sorted(requested)
        for mid in set(current) - set(requested):
            db.execute("""DELETE FROM project_delivery_links WHERE project_id=? AND task_id=?
                          AND mission_id=?""", (pid, tid, mid))
        for mid in set(requested) - set(current):
            try:
                db.execute("""INSERT INTO project_delivery_links
                    (project_id,task_id,mission_id,linked_version,actor,at) VALUES(?,?,?,?,?,?)""",
                    (pid, tid, mid, missions[mid]["plan_version"], actor, stamp))
            except sqlite3.IntegrityError as exc:
                raise DeliveryError("该执行已有其他关联，请核对", 409) from exc
    if task_changed:
        db.execute("""UPDATE project_tasks SET context=?,dependencies=?,updated_at=?
                      WHERE id=? AND project_id=?""", (_json(ctx), _json(deps), stamp, tid, pid))
        db.execute("UPDATE projects SET updated_at=? WHERE id=?", (stamp, pid))
    if before != after:
        db.execute("""INSERT INTO project_delivery_history
            (project_id,task_id,at,actor,before_json,after_json,reason)
            VALUES (?,?,?,?,?,?,?)""",
            (pid, tid, stamp, actor, _json(before), _json(after), _text(data.get("reason"))))
    return {"ok": True, "task_id": tid}
