"""Operator-enabled single-node host.info. No queue worker may mint a principal."""
from __future__ import annotations

import asyncio
from contextlib import suppress

import uuid

from services import cluster_journal as journal
from services.cluster_admission import admission, binding_digest
from services.cluster_execution import ClusterExecutionAdapter, ExecutionBlocked, OperationRequest
from services.cluster_step_authority import ClusterStepAuthority
from services.command_center.errors import InvalidMissionTransition
from services.work_run_service import WorkRunService


class RemotePilot:
    def __init__(self, service, user, snapshot_provider, login_required):
        self.cc = service
        self.user = user
        self.snapshot = snapshot_provider
        self.login = login_required
        self.actor = str(user["sub"])

    def _target(self, req):
        snapshot = self.snapshot()
        report, credentials = admission(snapshot, login_required=self.login(), principal=self.user)
        credential = credentials.get(req.node_id)
        if not report["enabled"] or not credential:
            raise ExecutionBlocked("node_not_admitted")
        credential.validate(req)
        return snapshot, credential

    def plan(self, req):
        _, credential = self._target(req)
        digest = binding_digest(credential)
        key = journal.registration_key(req.request_id)
        with self.cc.connect() as conn:
            prior = conn.execute(
                "SELECT mission_id FROM mission_events WHERE event_type=? AND event_key=?", (journal.EVENT,key)
            ).fetchone()
        if prior:
            existing = self.cc.get_mission(prior["mission_id"], owner_user_id=self.actor)
            with self.cc.connect() as conn:
                first = journal.history(conn, existing["id"])[0]
            if (first["identity_digest"] != digest or not any(
                s["id"] == first["step_id"] and s["input"] == {"cluster_operation": req.model_dump()}
                for s in existing["steps"]
            )):
                raise ExecutionBlocked("request_binding_changed")
            return existing
        title = f"只读检查 {req.node_id} 系统版本"
        objective = f"{title}，仅执行 host.info，核实系统类型、内核版本与架构。"
        with self.cc.connect(immediate=True) as conn:
            self.cc.repository.lock_key(conn,key)
            return self._register(conn,req,digest,key,title,objective)

    def _register(self,conn,req,digest,key,title,objective):
        mission = self.cc.create_mission(
            objective=objective, title=title, requested_by=self.actor, profile_user_id=self.actor,
            reserve_planning=True, planning_owner=self.actor, idempotency_key=key.replace(":", "-").replace(".", "-"),
            context={"operation": req.model_dump()}, _connection=conn,
        )
        if mission.get("remote_executions"):
            return mission
        if mission["status"] != "planning" or mission["plan_version"] != 0:
            raise InvalidMissionTransition("远程请求已登记，无法替换计划")
        step = {
            "title":title, "objective":objective, "order_index":1, "task_type":"cluster_operation",
            "executor":"cluster-readonly-v1", "agent_id":"optimus", "depends_on":[],
            "approval_required":True, "risk_class":"L2", "side_effect":False, "max_attempts":1,
            "input":{"cluster_operation":req.model_dump()}, "evidence_required":["cluster_receipt"],
            "idempotency_key":key, "timeout_seconds":req.timeout_seconds,
        }
        return self.cc.save_plan(mission["id"], {"summary":objective,"steps":[step]},
                                  created_by_agent_id=self.actor, _remote_registration=(req,digest), _connection=conn)

    def execute(self, mid, sid, grant):
        cc = self.cc
        read = lambda: cc.get_mission(mid, owner_user_id=self.actor)
        mission = read()
        with cc.connect() as conn:
            events = journal.history(conn, mid)
        if not events or events[0]["step_id"] != sid or mission["owner_user_id"] != self.actor:
            raise ExecutionBlocked("no_matching_registration")
        if len(events) > 1:
            return read()
        step = next((s for s in mission["steps"] if s["id"] == sid), None)
        if (mission["status"] != "running" or not step or mission["plan_version"] != events[0]["plan_version"]
                or step["task_type"] != "cluster_operation" or step["executor"] != "cluster-readonly-v1"
                or cc._step_contract_hash(step) != events[0]["contract_hash"]):
            raise InvalidMissionTransition("请先批准原始检查计划，等待任务进入执行阶段")
        if step["status"] in {"running","awaiting_approval"}:
            return read()
        if step["status"] != "ready" or step["attempt_count"] != 0:
            raise InvalidMissionTransition("本次检查不可重复派发")
        approval = step.get("step_approval") or {}
        if approval.get("status") == "approved":
            if grant != (approval["id"],approval["contract_hash"]):
                raise InvalidMissionTransition("执行请求没有匹配当前批准")
        elif grant != ("",""):
            raise InvalidMissionTransition("请重新申请步骤审批")
        req = OperationRequest.model_validate(step["input"]["cluster_operation"])
        snapshot, credential = self._target(req)
        if binding_digest(credential) != events[0]["identity_digest"]:
            raise ExecutionBlocked("node_identity_changed")
        runs = WorkRunService(repository=cc.repository)
        owner = f"host-info-{uuid.uuid4().hex}"
        claims = cc.claim_ready_steps(owner, limit=1, cluster_step_id=sid, lease_seconds=60, remote_grant=grant)
        if not claims:
            # This also covers a freshly created pending approval or a concurrent claim.
            return read()
        authority = ClusterStepAuthority(
            command_center=cc, work_runs=runs, step_id=sid, lease_token=claims[0]["lease_token"],
            worker_id=owner, journal=journal.DispatchJournal(cc,events[0],credential),
        )
        async def start(*args,**kwargs):
            # Recheck authorization after the durable claim, before creating SSH.
            _, fresh = self._target(req)
            if binding_digest(fresh) != events[0]["identity_digest"]:
                raise ExecutionBlocked("node_identity_changed")
            with cc.connect(immediate=True) as conn:
                current, active = authority._locked(conn)
                authority._validate(conn, current, active, req, self.actor)
            return await asyncio.create_subprocess_exec(*args, **kwargs)

        adapter = ClusterExecutionAdapter(work_runs=runs, snapshot_provider=lambda:snapshot,
            login_required=self.login, credentials={req.node_id:credential}, enabled=True, step_authority=authority,
            process_factory=start)
        try:
            asyncio.run(self._send(adapter,req,mid,authority))
        except ExecutionBlocked:
            # No permissions from a stale lease. Only the original attempt can receive an audit entry.
            with cc.connect(immediate=True) as conn:
                current, _ = authority._locked(conn)
                rows = journal.history(conn, mid)
                if (current["id"] != mid or len(rows)<2 or rows[-1]["remote_outcome"] != "unknown"
                        or rows[-1]["run_id"] == ""):
                    raise
                if rows[-1]["status"] == "dispatching":
                    journal.interrupt(cc,conn,mid,cancelled=current["status"]=="cancelled")
                if rows[-1]["status"] != "late":
                    journal.append(cc,conn,mid,"late")
        return read()

    async def _send(self, adapter, req, mid, authority):
        stop = asyncio.Event()
        async def watch():
            while True:
                await asyncio.sleep(0.20)
                try:
                    with self.cc.connect() as conn:
                        row = conn.execute(
                            """SELECT s.status,s.lease_token,s.lease_expires_at,m.status AS phase
                               FROM mission_steps s JOIN orchestration_missions m ON m.id=s.mission_id
                               WHERE s.id=? AND s.mission_id=? AND s.plan_version=m.plan_version""",
                            (authority.step_id,mid),
                        ).fetchone()
                    if (not row or row["phase"]!="running" or row["status"]!="running"
                            or row["lease_token"]!=authority.lease_token or not authority._future(row["lease_expires_at"])):
                        stop.set()
                        return
                except Exception:
                    stop.set()
                    return
        watcher = asyncio.create_task(watch())
        try:
            await adapter.execute(req,self.user,cancel=stop)
        finally:
            watcher.cancel()
            with suppress(asyncio.CancelledError):
                await watcher
