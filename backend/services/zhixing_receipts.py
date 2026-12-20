"""Zhixing instance graph. Source records remain in Command Center, never in the portable model."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

if __package__:
    from .zhixing_guidance import DOMAIN_IDS, approved_step_guidance
    from . import zhixing_rules
else:
    from zhixing_guidance import DOMAIN_IDS, approved_step_guidance
    import zhixing_rules

STORE = Path.home() / "Library/Application Support/zhixing-graph/receipts.sqlite3"
MAX_AGE = 180
SCHEMA = """
CREATE TABLE IF NOT EXISTS sync_state (
    id INTEGER PRIMARY KEY CHECK(id=1), synced_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS receipts (
    scope TEXT PRIMARY KEY, owner TEXT NOT NULL, project TEXT NOT NULL, mission TEXT NOT NULL,
    version INTEGER NOT NULL, digest TEXT NOT NULL, body TEXT NOT NULL,
    UNIQUE(owner,project,mission,version)
);
CREATE TABLE IF NOT EXISTS edges (
    scope TEXT REFERENCES receipts(scope) ON DELETE CASCADE, src TEXT, relation TEXT, dst TEXT,
    PRIMARY KEY(scope,src,relation,dst)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS by_owner ON receipts(owner,project);
"""


def _pack(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def _sha(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _obj(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            return {}
    return value if isinstance(value, dict) else {}


def _field(value, limit=180):
    return value.strip()[:limit] if isinstance(value, str) else ""


def _text(value, limit=420):
    # Never mirror full output, credentials, URLs, query strings or local file paths.
    value = _field(value, 4096)
    value = re.sub(r"""(?i)(?:bearer\s+|(?:password|secret|api[_-]?key|token|密码|密钥|口令|authorization|cookie)["']?\s*[:=：]\s*).*|sk-[\w-]{12,}""", "[已隐藏]", value)
    value = re.sub(r"(?i)(?:[a-z][a-z+.-]*://|[A-Z]:[\\/]|(?<!\w)/(?:Users|home|tmp|var|private|opt|Volumes)/)\S+", "[原系统引用]", value)
    return " ".join(value.split())[:limit]


def _gate(row):
    if not row:
        return None
    try:
        reasons = json.loads(row["blockers_json"])
    except (TypeError, ValueError):
        reasons = None
    if not isinstance(reasons, list):
        reasons = ["验收记录格式异常"]
    return {**{k: row[k] for k in ("id", "mode", "status", "score", "evaluated_at")},
            "enforced": row["enforced"] == 1, "accepted": row["accepted"] == 1,
            "blockers": [_text(s, 180) for s in reasons[:8]]}


def _verified_gate(gate):
    return bool(gate and gate["mode"] in ("strict", "pilot") and gate["enforced"]
                and gate["accepted"] and gate["status"] == "pass" and not gate["blockers"])


def _scope(mission, step, result, ctx):
    binding = _obj(result.get("receipt_binding"))
    policy = _obj(_obj(_obj(ctx.get("retrieval_health_json")).get("agent_policy")).get("receipt"))
    if not binding or not ctx.get("context_pack_id") or not step["work_run_id"]:
        return None
    expected = dict(mission_id=mission["id"], project_id=mission["project_id"], plan_version=step["plan_version"],
                    step_id=step["id"], work_run_id=step["work_run_id"], binding_id=ctx["id"],
                    context_pack_id=ctx["context_pack_id"], context_pack_version=ctx["context_pack_version"],
                    policy_version=policy.get("policy_version"), policy_hash=policy.get("policy_hash"))
    quality = _obj(result.get("execution_quality"))
    decision = _obj(result.get("completion_decision"))
    if (binding != expected or not policy.get("policy_version")
            or not re.fullmatch(r"[a-f0-9]{64}", _field(policy.get("policy_hash")))
            or ctx["agent_id"] != step["agent_id"] or ctx["status"] not in ("ready", "empty")
            or quality.get("scope_enforced") is not True or step["status"] != "completed"
            or decision.get("accepted") is not True or decision.get("retry_scheduled") is not False
            or decision.get("attempt") != step["attempt_count"] or quality.get("business_outcome") != "succeeded"):
        return None
    return binding


def _step(mission, step, ctx, gate, artifacts, evidence):
    result = _obj(step["result_json"])
    binding = _scope(mission, step, result, ctx)
    outputs, proofs, matched_ids = [], [], set()
    for artifact in artifacts:
        match = bool(binding and artifact["work_run_id"] == step["work_run_id"] and artifact["content_hash"]
                     and _obj(artifact["metadata_json"]).get("execution_binding") == binding)
        if match:
            matched_ids.add(artifact["id"])
        outputs.append({**{k: artifact[k] or "" for k in ("id", "artifact_type", "content_hash", "work_run_id")},
                        "title": _text(artifact["title"], 160), "matched": match})
    for proof in evidence:
        meta = _obj(proof["metadata_json"])
        match = bool(binding and meta.get("execution_binding") == binding and proof["fingerprint"]
                     and (not proof["artifact_id"] or proof["artifact_id"] in matched_ids))
        proofs.append({**{k: proof[k] or "" for k in ("id", "artifact_id", "evidence_type", "fingerprint", "collected_at")},
                       "summary": _text(proof["summary"]), "matched": match,
                       "requirement_id": _field(meta.get("requirement_id"))})
    summary = _obj(result.get("structured_output")).get("summary") or result.get("summary")
    if not result and step["status"] in ("ready", "running"):
        gate = None  # Feedback may reset a step but leave its old gate and evidence in place.
    return {**{k: step[k] or "" for k in ("id", "status", "agent_id", "work_run_id")},
            "completed_at": (step["completed_at"] or "") if step["status"] in ("completed", "failed") else "",
            "title": _text(step["title"], 160), "attempt": step["attempt_count"], "summary": _text(summary, 640),
            "result_hash": _sha(step["result_json"]) if result else "", "gate": _gate(gate),
            "artifacts": outputs, "evidence": proofs}


def _verdict(r, unsettled):
    if not r["current"]:
        return "superseded", ["已换版，历史证据不可用于当前计划"]
    if r["status"] == "cancelled":
        return "cancelled", ["任务已取消，保留已有执行记录"]
    steps = r["steps"]
    gates = [r["delivery"], *(s["gate"] for s in steps)]
    blocked = []
    if r.get("result_event_type") == "evaluation_failed":
        blocked.append("本版最终评估未通过")
    if r["status"] == "failed" or any(s["status"] == "failed" for s in steps):
        blocked.append("存在失败的执行步骤或任务")
    if any(g and (g["status"] == "blocked" or (g["enforced"] and not g["accepted"])) for g in gates):
        blocked.append("验收检查有阻断项")
    if unsettled:
        blocked.append("仍有未完成的补偿处理")
    if blocked:
        return "blocked", blocked
    pending = []
    if not r["project_id"]:
        pending.append("未关联项目，不参与后续项目指导")
    if r["status"] != "completed" or r["approval_status"] != "approved":
        pending.append("任务尚未审批并完成交付")
    if not steps or any(s["status"] != "completed" for s in steps):
        pending.append("尚有步骤未完成")
    if not all(_verified_gate(g) for g in gates):
        pending.append("执行与交付检查尚未全部强制通过")
    if not any(a["matched"] for s in steps for a in s["artifacts"]):
        pending.append("缺少与当前执行绑定的交付物")
    if not steps or any(not any(e["matched"] for e in s["evidence"]) for s in steps):
        pending.append("部分证据缺失或无法核对执行批次")
    return ("pending", pending) if pending else ("verified", ["执行与交付强制检查通过，证据已关联本次执行"])


def project_records(db, only_missions=None):
    """Read one consistent snapshot. Each relationship is scoped to one plan version."""
    def _select(db, table, fields, where=""):
        query = f"SELECT {fields} FROM {table} {where}"
        if only_missions is None:
            rows = db.execute(query)
        else:
            clause, order, tail = where.partition("ORDER BY")
            column = "id" if table == "orchestration_missions" else "mission_id"
            predicate = "AND" if clause.strip() else "WHERE"
            marks = ",".join("?" for _ in only_missions)
            query = f"SELECT {fields} FROM {table} {clause} {predicate} {column} IN ({marks}) {order}{tail}"
            rows = db.execute(query, tuple(only_missions))
        for row in rows:
            yield dict(row)

    steps, artifacts, proofs = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in _select(db, "mission_steps", "id,mission_id,plan_version,order_index,title,status,agent_id,attempt_count,work_run_id,completed_at,updated_at,result_json", "ORDER BY order_index,id"):
        steps[row["mission_id"], row["plan_version"]].append(row)
    for table, group, fields in (
        ("mission_artifacts", artifacts, "title,artifact_type,content_hash,work_run_id"),
        ("mission_evidence", proofs, "summary,evidence_type,artifact_id,fingerprint,collected_at"),
    ):
        for row in _select(db, table, "id,mission_id,plan_version,step_id,metadata_json," + fields, "ORDER BY id"):
            group[row["mission_id"],row["plan_version"],row["step_id"]].append(row)
    ctx = {(r["mission_id"], r["plan_version"], r["step_id"], r["purpose"]): r for r in
           _select(db, "mission_context_bindings", "id,mission_id,plan_version,step_id,purpose,agent_id,status,context_pack_id,context_pack_version,retrieval_health_json")}
    gates = {(r["mission_id"],r["plan_version"],r["step_id"],r["gate_type"]):r for r in
             _select(db,"mission_acceptance_gates","id,mission_id,plan_version,step_id,gate_type,mode,enforced,status,accepted,score,evaluated_at,blockers_json")}
    unsettled = {(r["mission_id"],r["plan_version"]) for r in _select(db,"mission_compensations","mission_id,plan_version","WHERE status<>'completed'")}
    plans = {(r["mission_id"], r["version"]):r for r in _select(db,"mission_plan_versions","mission_id,version,status,created_at")}
    events = {}
    for event in _select(db, "mission_events", "id,mission_id,event_type,detail,created_at", "WHERE event_type IN ('mission_completed','evaluation_failed') ORDER BY created_at,run_sequence"):
        events[event["mission_id"]] = event
    missions = {m["id"]:m for m in _select(db,"orchestration_missions","id,owner_user_id,project_id,title,status,mission_type,approval_status,plan_version,context_json,created_at,updated_at", "WHERE owner_user_id IS NOT NULL AND owner_user_id<>''")}
    for (mid, version), rows in steps.items():
        m = missions.get(mid)
        if not m or not version:
            continue
        current = m["plan_version"] == version
        plan = plans.get((mid, version), {})
        context = _obj(m["context_json"])
        project = m["project_id"] or ""
        user = _obj(context.get("user_context"))
        snap = _obj(user.get("zhixing"))
        graph = dict(version="", sha256="", domains=[], bound=False)
        planning = ctx.get((mid,version,"","planning"), {})
        if planning and isinstance(snap.get("domains"), list) and approved_step_guidance(
                {"context":context, "id":mid, "project_id":project, "plan_version":version,
                 "planning_context":{"plan_version":version,"retrieval_health":_obj(planning["retrieval_health_json"])}}, ""):
            graph = dict(version=_field(snap.get("version")), sha256=_field(snap.get("sha256")),
                         domains=[d for d in snap["domains"] if isinstance(d,str) and d in DOMAIN_IDS], bound=True)
            layer = _obj(snap.get("project_rules"))
            items = layer.get("items")
            if isinstance(items,list) and type(layer.get("revision")) is int:
                graph["rules_revision"] = layer["revision"]
                graph["rule_bindings"] = [{"id":item["id"], "revision":item["revision"],
                                           "content_hash":_sha(item["content"])} for item in items
                                          if isinstance(item,dict)
                                          and re.fullmatch("[a-f0-9]{64}",_field(item.get("id")))
                                          and type(item.get("revision")) is int
                                          and 0 < item["revision"] <= layer["revision"]
                                          and isinstance(item.get("content"),str) and item["content"]
                                          and item["content"] in snap["content"].splitlines()]
                graph["rules"] = [item["id"] for item in graph["rule_bindings"]]
        delivery = _gate(gates.get((mid,version,"","delivery_evidence")))
        details = []
        for s in rows:
            key = mid, version, s["id"]
            details.append(_step(m, s, ctx.get((*key,"execution"),{}), gates.get((*key,"execution_evidence")),
                                 artifacts.get(key, []), proofs.get(key, [])))
        if not delivery and not any(s["result_hash"] or s["gate"] or s["artifacts"] or s["evidence"] or
                                    s["status"] in ("failed","completed") for s in details):
            continue
        event = events.get(mid)
        if (not current or not event or event["created_at"] < plan.get("created_at","")
                or (event["event_type"],m["status"]) not in (("mission_completed","completed"),("evaluation_failed","waiting_feedback"))):
            event = None
        r = dict(mission_id=mid, project_id=project, project_name="", title=_text(m["title"],160),
                 mission_type=m["mission_type"] or "", status=m["status"] if current else "superseded",
                 approval_status=m["approval_status"] if current else plan.get("status",""),
                 current=current, plan_version=version, graph=graph, steps=details, delivery=delivery,
                 created_at=m["created_at"], plan_created_at=plan.get("created_at",""),
                 updated_at=max([m["updated_at"] if current else "", *(s["updated_at"] for s in rows)]),
                 summary=_text(event["detail"],720) if event else "", result_event_id=event["id"] if event else "",
                 result_event_type=event["event_type"] if event else "",
                 source_stamp=[m["updated_at"], max(s["updated_at"] for s in rows),
                               sum(len(s["evidence"]) for s in details), sum(len(s["artifacts"]) for s in details),
                               max((g["evaluated_at"] for g in [delivery, *(s["gate"] for s in details)] if g), default="")])
        r["unsettled"] = (mid,version) in unsettled
        r["verdict"], r["reasons"] = _verdict(r, r["unsettled"])
        yield m["owner_user_id"], r


def _links(r):
    plan = "plan:" + r["mission_id"] + ":" + str(r["plan_version"])
    task = "mission:" + r["mission_id"]
    if r["project_id"]:
        yield "project:" + r["project_id"], "has_mission", task
    yield task, "has_plan", plan
    if r["graph"]["bound"]:
        for domain in r["graph"]["domains"]:
            yield plan, "guided_by", "ontology:" + r["graph"]["sha256"] + "#" + domain
        for rule_id in r["graph"].get("rules",[]):
            yield plan, "applied_rule", "rule:" + rule_id
    if r["delivery"]:
        yield plan, "evaluated_by", "gate:" + r["delivery"]["id"]
    if r["result_event_id"]:
        yield plan, "has_result", "event:" + r["result_event_id"]
    for s in r["steps"]:
        step = "step:" + s["id"]
        yield plan, "has_step", step
        if s["agent_id"]:
            yield step, "assigned_to", "agent:" + s["agent_id"]
        if s["work_run_id"]:
            yield step, "executed_in", "run:" + s["work_run_id"]
        if s["gate"]:
            yield step, "evaluated_by", "gate:" + s["gate"]["id"]
        if s["result_hash"]:
            yield step, "has_result", "result:" + s["result_hash"]
        for a in s["artifacts"]:
            yield step, "has_artifact", "artifact:" + a["id"]
        for e in s["evidence"]:
            yield step, ("has_bound_evidence" if e["matched"] else "has_evidence"), "evidence:" + e["id"]
            if e["artifact_id"] and any(a["id"] == e["artifact_id"] for a in s["artifacts"]):
                yield "evidence:" + e["id"], "references", "artifact:" + e["artifact_id"]


def _age(value):
    try:
        return (datetime.now(timezone.utc)-datetime.fromisoformat(value)).total_seconds()
    except (TypeError,ValueError):
        return float("inf")


def sync(db, path, *, force=False):
    """Single writer, consistent source transaction, atomic graph changes and sync checkpoint."""
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or path.parent.is_symlink() or path.parent.stat().st_mode & 0o077:
        raise PermissionError("private graph directory required")
    if not path.exists():
        path.touch(mode=0o600, exist_ok=False)
    if path.stat().st_mode & 0o077:
        raise PermissionError("private graph database required")
    now = datetime.now(timezone.utc).isoformat()
    changed = 0
    with closing(sqlite3.connect(path, timeout=3)) as dest:
        dest.execute("PRAGMA foreign_keys=ON")
        dest.executescript(SCHEMA + zhixing_rules.SCHEMA)
        with dest:
            dest.execute("BEGIN IMMEDIATE")
            # In-place evidence edits need not advance any timestamp. Compare canonical records every pass.
            existing = {scope: digest if _sha(saved)==digest else None for scope,digest,saved in
                        dest.execute("SELECT scope,digest,body FROM receipts")}
            for owner, record in project_records(db):
                identity = (owner, record["project_id"], record["mission_id"], record["plan_version"])
                scope = _sha(_pack(identity))
                body = _pack(record)
                digest = _sha(body)
                if existing.pop(scope, None) == digest:
                    if not force or set(_links(record)) == set(dest.execute(
                            "SELECT src,relation,dst FROM edges WHERE scope=?", (scope,))):
                        continue
                dest.execute("DELETE FROM receipts WHERE scope=?", (scope,))
                dest.execute("INSERT INTO receipts VALUES(?,?,?,?,?,?,?)", (scope, *identity, digest, body))
                dest.executemany("INSERT OR IGNORE INTO edges VALUES(?,?,?,?)",
                                 ((scope, *edge) for edge in _links(record)))
                changed += 1
            # Superseded versions stay as history while present at source. Revocations are removed.
            dest.executemany("DELETE FROM receipts WHERE scope=?", ((scope,) for scope in existing))
            zhixing_rules.update_candidates(dest,now)
            dest.execute("INSERT OR REPLACE INTO sync_state VALUES(1,?)", (now,))
            return changed + len(existing)


def _read_store(owner, project=None):
    if not owner or not STORE.is_file() or STORE.is_symlink():
        return "", []
    with closing(sqlite3.connect(STORE.as_uri()+"?mode=ro", uri=True, timeout=.12)) as db:
        db.execute("BEGIN")
        state = db.execute("SELECT synced_at FROM sync_state WHERE id=1").fetchone()
        if not state:
            return "", []
        sql = "SELECT scope,project,mission,version,digest,body FROM receipts WHERE owner=?"
        params = [owner]
        if project is not None:
            sql += " AND project=?"
            params.append(project)
        items = []
        for scope, pid, mid, version, digest, body in db.execute(sql, params):
            r = json.loads(body)
            if (scope != _sha(_pack((owner,pid,mid,version))) or _sha(body) != digest or
                    (r["project_id"],r["mission_id"],r["plan_version"]) != (pid,mid,version)):
                raise ValueError("graph scope mismatch")
            items.append(r)
        return state[0], items


def receipt_view(conn, owner, project=None):
    """Enforce current ownership even between refreshes. No implicit administrator/all-owner mode."""
    empty = {"status":"unavailable","synced_at":"","items":[]}
    try:
        synced, records = _read_store(owner, project)
    except (sqlite3.Error, ValueError, KeyError, TypeError, OSError):
        return empty
    if not synced:
        return empty
    fresh = 0 <= _age(synced) <= MAX_AGE
    rows = conn.execute("""SELECT m.id, m.project_id,m.plan_version,m.status,m.approval_status,
                           m.updated_at, v.version AS source_version,
                           (SELECT MAX(updated_at) FROM mission_steps WHERE mission_id=m.id AND plan_version=v.version) AS steps_at,
                           (SELECT COUNT(*) FROM mission_evidence WHERE mission_id=m.id AND plan_version=v.version) AS proofs,
                           (SELECT COUNT(*) FROM mission_artifacts WHERE mission_id=m.id AND plan_version=v.version) AS artifacts,
                           (SELECT MAX(evaluated_at) FROM mission_acceptance_gates WHERE mission_id=m.id AND plan_version=v.version) AS gates_at
                           FROM orchestration_missions m JOIN mission_plan_versions v ON v.mission_id=m.id
                           WHERE m.owner_user_id=?""", (owner,)).fetchall()
    scope = {(row["id"],row["project_id"] or "",row["source_version"]):row for row in rows}
    # Revalidate positives against source bindings, gates and compensation even between ticks.
    mids = sorted({r["mission_id"] for r in records if fresh and r["verdict"] == "verified"
                   and (r["mission_id"],r["project_id"],r["plan_version"]) in scope})
    verified = {}
    for start in range(0, len(mids), 200):
        for uid, current in project_records(conn, mids[start:start+200]):
            if uid == owner and current["verdict"] == "verified":
                verified[current["mission_id"], current["plan_version"]] = current
    allowed = []
    for record in records:
        source = scope.get((record["mission_id"], record["project_id"], record["plan_version"]))
        if not source:
            continue
        stamp = record.get("source_stamp") or []
        if stamp[1:4] != [source["steps_at"], source["proofs"], source["artifacts"]]:
            continue
        if source["plan_version"] != record["plan_version"]:
            record.update(current=False,status="superseded", verdict="superseded",reasons=["已换版，仅供回查"])
        elif (record["status"] != source["status"] or record["approval_status"] != source["approval_status"]
              or source["updated_at"] != stamp[0]):
            continue
        if record["verdict"] == "verified" and (source["gates_at"] or "") != stamp[4]:
            continue
        if fresh and record["verdict"] == "verified" and verified.get(
                (record["mission_id"], record["plan_version"])) != record:
            continue
        if not fresh and record["verdict"] == "verified":
            record.update(verdict="pending", reasons=["回写已延迟，需复核来源"])
        allowed.append(record)
    return {"synced_at":synced, "status":"ready" if fresh else "stale",
            "items":sorted(allowed,key=lambda r:r["updated_at"],reverse=True)}


def project_feedback(conn, owner, project, mode):
    """Only allow controlled, point-in-time counts and identifiers. Never replay model prose."""
    if not owner or not project:
        return None
    result = receipt_view(conn, owner, project)
    if result["status"] != "ready":
        return None
    active = [r for r in result["items"] if r["current"] and r["mission_type"] == mode
              and r["verdict"] in ("verified","pending","blocked")][:8]
    if not active:
        return None
    counts = {s:sum(r["verdict"] == s for r in active) for s in ("verified","pending","blocked")}
    note = (f"同项目同类任务的最近 {len(active)} 份回执中，已核验 {counts['verified']} 份，"
            f"待核验 {counts['pending']} 份，受阻 {counts['blocked']} 份。")
    if counts["verified"]:
        checked = [s for r in active if r["verdict"] == "verified" for s in r["steps"]]
        proofs = sum(1 for s in checked for e in s["evidence"] if e["matched"])
        note += f"已核验任务的 {len(checked)} 个步骤共关联 {proofs} 条同批次证据。"
    note += "历史记录仅供规划参考，不作为本次通过依据或授权。"
    return {"note":note, "sources":[{"mission_id":r["mission_id"],"plan_version":r["plan_version"],
            "verdict":r["verdict"]} for r in active], "synced_at":result["synced_at"]}


def project_rules(owner, project, mode):
    return zhixing_rules.active_rules(STORE,owner,project,mode)

