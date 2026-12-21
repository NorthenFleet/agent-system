"""Bounded remote attempt journal on the existing mission event stream.

One dedicated host.info plan per request. The server returns the whole small
history on refresh, so clients never need to trust an in-memory cursor.
"""
import hashlib
import json

from services.cluster_execution import ExecutionBlocked

EVENT = "remote_host_info"
LABEL = {
    "registered": "远程检查已登记",
    "dispatching": "已派发，等待远端回执",
    "confirmed": "远程执行已确认",
    "rejected": "远程执行结束，验收未通过",
    "unverified": "远端结果待核实",
    "stop_pending": "已取消，远端停止待确认",
    "not_started": "未派发",
    "late": "迟到回执已归档，未用于交付",
}


def registration_key(request_id):
    return "host.info:" + hashlib.sha256(request_id.encode()).hexdigest()


def history(conn, mid):
    rows = conn.execute(
        "SELECT metadata,created_at FROM mission_events WHERE mission_id=? AND event_type=? ORDER BY run_sequence",
        (mid, EVENT),
    ).fetchall()
    return [dict(json.loads(row["metadata"]), updated_at=row["created_at"]) for row in rows]


def append(cc, conn, mid, status, **fields):
    # Caller already holds the mission lock. Verify the insertion even on an
    # INSERT OR IGNORE sequence collision, never commit a silent audit gap.
    rows = history(conn, mid)
    if rows and rows[-1]["status"] == status:
        return
    data = {**(rows[-1] if rows else {}), **fields, "status": status, "sequence": len(rows)+1}
    data.pop("updated_at", None)
    key = registration_key(data["request_id"])
    if rows:
        key += ":" + str(data["sequence"])
    phase = cc._require_mission(conn, mid)["status"]
    for _ in range(3):
        cc._add_event(conn, mid, EVENT, phase, phase, "cluster-readonly-v1", LABEL[status], data, event_key=key)
        stored = conn.execute("SELECT metadata FROM mission_events WHERE mission_id=? AND event_key=?", (mid,key)).fetchone()
        if stored and json.loads(stored["metadata"]) == data:
            return
    raise ExecutionBlocked("remote_event_conflict")


def register(cc, conn, mid, version, sid, registration):
    req, digest = registration
    row = conn.execute("SELECT * FROM mission_steps WHERE id=? AND mission_id=?", (sid,mid)).fetchone()
    step = cc._serialize_step(row)
    cc._attach_plan_step_contract(conn, step)
    if version != 1 or step["input"] != {"cluster_operation": req.model_dump()}:
        raise ExecutionBlocked("remote_plan_changed")
    context = json.loads(cc._require_mission(conn, mid)["context_json"])
    context["remote_probe"] = True
    conn.execute("UPDATE orchestration_missions SET context_json=? WHERE id=?",
                 (json.dumps(context, ensure_ascii=False), mid))
    append(cc, conn, mid, "registered", request_id=req.request_id, node_id=req.node_id,
           operation=req.operation, step_id=sid, plan_version=version, run_id="", attempt=0,
           remote_outcome="not_sent", stop_status="none", summary="",
           contract_hash=cc._step_contract_hash(step), identity_digest=digest)


def project(conn, mission):
    if not (mission["context"].get("remote_probe") or any(
        s["task_type"] == "cluster_operation" for s in mission["steps"]
    )):
        return []
    rows = history(conn, mission["id"])
    if not rows:
        return []
    current = rows[-1]
    fields = ("request_id","node_id","operation","step_id","plan_version","attempt","run_id",
              "status","remote_outcome","stop_status","updated_at","sequence","summary")
    item = {key: current[key] for key in fields}
    item["label"] = LABEL[item["status"]]
    if item["stop_status"] == "pending":
        item["label"] = LABEL["stop_pending"]
    item["events"] = [dict(sequence=r["sequence"], label=LABEL[r["status"]], at=r["updated_at"]) for r in rows]
    return [item]


def interrupt(cc, conn, mid, *, cancelled=False):
    """Record stop intent independently of the local mission terminal state."""
    rows = history(conn, mid)
    if not rows:
        return
    state = rows[-1]
    if state["status"] == "registered":
        append(cc, conn, mid, "not_started", stop_status="not_sent")
        return
    if state["status"] == "dispatching":
        # Use the caller's transaction exclusively. No new database connection.
        from services.work_run_service import work_run_service
        run = work_run_service._get_run(conn, state["run_id"])
        fence = run["input_context"]["_cluster_step_fence"]
        if (fence["step_id"] != state["step_id"] or fence["mission_id"] != mid
                or fence["contract_hash"] != state["contract_hash"]):
            raise ExecutionBlocked("remote_run_changed")
        if run["status"] in {"running","claimed"}:
            work_run_service.transition(run["id"], "blocked", actor="cluster-reconciler",
                detail="Remote outcome unknown, never redispatch this request",
                failure_code="remote_outcome_unknown", _connection=conn, _step_fence=fence["lease_sha256"],
                execution_result={"schema_version":"cluster-execution-receipt.v1",
                    "request_id":state["request_id"],"run_id":run["id"],"operation":"host.info",
                    "node_id":state["node_id"],"status":"cancelled" if cancelled else "lease_lost",
                    "remote_outcome":"unknown","log":"","exit_code":None})
    elif not (cancelled and state["remote_outcome"] == "unknown"):
        return
    append(cc, conn, mid, "stop_pending" if cancelled else "unverified",
           remote_outcome="unknown", stop_status="pending" if cancelled else "none")


class DispatchJournal:
    """Hooks run in the fenced claim and completion transactions."""
    def __init__(self, cc, expected, credential):
        self.cc, self.expected, self.credential = cc, expected, credential

    def verify(self, conn, mission, step):
        from services.cluster_admission import binding_digest
        rows = history(conn, mission["id"])
        if (len(rows) != 1 or rows[0] != self.expected or self.expected["status"] != "registered"
                or self.expected["identity_digest"] != binding_digest(self.credential)
                or self.expected["contract_hash"] != self.cc._step_contract_hash(step)
                or step["attempt_count"] != 1):
            raise ExecutionBlocked("remote_authority_changed")

    def dispatched(self, conn, mid, run_id):
        append(self.cc, conn, mid, "dispatching", run_id=run_id, attempt=1, remote_outcome="unknown")

    def settled(self, conn, mid, receipt, accepted):
        current = history(conn, mid)[-1]
        if (current["status"] != "dispatching" or current["run_id"] != receipt["run_id"]
                or any(receipt.get(key) != current[key] for key in ("request_id","node_id","step_id","plan_version","operation"))
                or receipt.get("tailscale_id") != self.credential.tailscale_id):
            raise ExecutionBlocked("remote_receipt_mismatch")
        confirmed = receipt["remote_outcome"] == "confirmed"
        status = ("confirmed" if accepted else "rejected") if confirmed else "unverified"
        append(self.cc, conn, mid, status, remote_outcome=receipt["remote_outcome"],
               summary=receipt["log"] if confirmed else "", transport=receipt["status"])
