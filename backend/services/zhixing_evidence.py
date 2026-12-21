"""Read-only task guidance, exact-version evidence and related project rules."""
from contextlib import closing
import sqlite3

from . import zhixing_impact as impact
from . import zhixing_receipts as receipts
from . import zhixing_rules as rules
from .zhixing_guidance import approved_step_guidance


def _guidance(conn, mission, version):
    """A creation snapshot alone does not establish that a given plan used it."""
    row = conn.execute(
        """SELECT retrieval_health_json FROM mission_context_bindings
           WHERE mission_id=? AND plan_version=? AND purpose='planning' AND step_id=''
             AND status IN ('ready','empty')""",
        (mission["id"], version),
    ).fetchone()
    if not row:
        return {}
    ctx = receipts._obj(mission["context_json"])
    task = dict(id=mission["id"], project_id=mission["project_id"], context=ctx, plan_version=version,
                planning_context=dict(plan_version=version, retrieval_health=receipts._obj(row["retrieval_health_json"])))
    if not approved_step_guidance(task, ""):
        return {}
    return ctx["user_context"]["zhixing"]


def _applied(snapshot, body, revision):
    layer = receipts._obj(snapshot.get("project_rules"))
    if not (type(revision) is int and type(layer.get("revision")) is int
            and 0 < revision <= layer["revision"] and isinstance(layer.get("items"), list)
            and body["content"] in snapshot["content"].splitlines()):
        return False
    return any(isinstance(item, dict) and type(item.get("revision")) is int
               and item["revision"] == revision and item.get("id") == body["id"]
               and item.get("content") == body["content"] and item.get("domain") == body["domain"]
               for item in layer["items"])


def _check(record, pattern):
    # A general delivery pass is not evidence of compliance with subjective instructions.
    if not record or not impact._eligible(record):
        return "暂无可用于逐条核对的本版终态回执。"
    if pattern.startswith("video/"):
        return "视频规则需按下方验证方法复核，统计指标不能替代逐项判断。"
    if impact._target(pattern, record):
        if pattern.startswith("pair/"):
            return "强制验收通过，已匹配本次执行的同批次产物和对应证据。"
        if pattern == "independent_check":
            return "多个执行角色参与且已通过强制验收，请核对复核记录。"
        if pattern in rules.PATTERNS:
            return "需复核 · " + rules.PATTERNS[pattern][2] + "。"
    return "本版无足够的逐条遵循证据，请结合步骤记录复核。"


def _execution(record):
    if not record:
        return None
    steps = []
    for item in record["steps"]:
        steps.append(dict(
            id=item["id"], title=item["title"], proofs=len(item["evidence"]),
            matched=sum(e["matched"] for e in item["evidence"]),
            passed=receipts._verified_gate(item["gate"]),
        ))
    return dict(verdict=record["verdict"], reasons=record["reasons"], steps=steps,
                passed=receipts._verified_gate(record["delivery"]))


def _related(owner, project, mode, snapshot, record):
    with closing(rules._open(receipts.STORE)) as db:
        db.execute("BEGIN")
        status, synced = rules._stamp(db)
        items = []
        rows = db.execute(
            """SELECT c.*, d.revision AS approved_revision FROM rule_candidates c
               LEFT JOIN rule_decisions d ON d.actor=c.owner AND d.rule_id=c.id
                 AND d.action='approve' AND d.token=c.token AND d.snapshot=c.body
               WHERE c.owner=? AND c.project=? AND c.state IN ('active','pending','revoked')
                 AND (? IS NULL OR c.mode=?)
               ORDER BY c.created_at DESC,c.id""",
            (owner, project, mode, mode),
        )
        for row in rows:
            body = rules._read(row)
            revision = row["approved_revision"]
            state = row["state"]
            if state == "active" and revision != row["revision"]:
                raise rules.RulesUnavailable()
            bound = state != "pending" and _applied(snapshot, body, revision)
            if not bound and state == "revoked":
                continue
            report = impact.public_report(db, row["id"])
            if report:
                report.pop("token", None)
            item = {k: body[k] for k in ("id", "title", "content", "domain", "reason", "mission_type")}
            sources = [{k: s[k] for k in ("mission_id", "plan_version", "verdict")} for s in body["sources"]]
            items.append(dict(**item, state=state, applied=bound, revision=revision,
                              check=_check(record, body["pattern"]) if bound else "",
                              video=body.get("video"), impact=report, sources=sources))
        items.sort(key=lambda r: (not r["applied"], r["state"] == "pending", not r["video"]))
        return dict(status=status, synced_at=synced, items=items)


def guidance_evidence(conn, owner, project_id="", mission_id="", plan_version=None):
    """Resolve source scope first, then read the private rule projection without publishing anything."""
    if owner != rules.OWNER or not (mission_id or project_id):
        return None
    snapshot, record, mode, current = {}, None, None, False
    if mission_id:
        mission = conn.execute(
            """SELECT id,project_id,plan_version,mission_type,context_json
                 FROM orchestration_missions WHERE id=? AND owner_user_id=?""",
            (mission_id, owner),
        ).fetchone()
        if not mission or (project_id and project_id != mission["project_id"]):
            return None
        project_id = mission["project_id"] or ""
        mode = mission["mission_type"] or ""
        if plan_version is None:
            plan_version = mission["plan_version"] or 0
        current = plan_version == (mission["plan_version"] or 0)
        if plan_version:
            plan = conn.execute("SELECT 1 FROM mission_plan_versions WHERE mission_id=? AND version=?",
                                (mission_id, plan_version)).fetchone()
            if not plan:
                return None
            snapshot = _guidance(conn, mission, plan_version)
            record = next((r for actor, r in receipts.project_records(conn, [mission_id])
                           if actor == owner and r["plan_version"] == plan_version
                           and r["project_id"] == project_id), None)
        elif not current:
            return None
    elif plan_version is not None:
        return None
    result = dict(project_id=project_id, mission_id=mission_id, plan_version=plan_version,
                  current=current, execution=_execution(record),
                  guidance={k: snapshot.get(k) for k in ("version", "domains", "content")} if snapshot else None)
    try:
        return {**result, **_related(owner, project_id, mode, snapshot, record)}
    except (rules.RulesUnavailable, sqlite3.Error, OSError, ValueError, KeyError, TypeError):
        return dict(**result, status="unavailable", synced_at="", items=[])
