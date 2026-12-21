"""Workflow runtime operations for the command-center package."""

from __future__ import annotations

import os
import uuid
from datetime import timedelta
from typing import Any, Iterator, Optional

from services.compensation_service import compensation_service
from services.decision_router_service import decision_router_service
from services import deterministic_executor_service as deterministic
from services import mission_code_workspace_service as code_workspace
from services.command_center.common import (
    MISSION_TRANSITIONS,
    TERMINAL_MISSION_STATES,
    _iso,
    _json,
    _loads,
    _now,
)
from services.command_center.errors import (
    CommandCenterError,
    InvalidMissionTransition,
)
from services.workflow_runtime import (
    POSTGRES_CHECKPOINT_TABLES,
    postgres_checkpoint_required_version,
    workflow_runtime_catalog,
)


class WorkflowRuntimeMixin:
    def claim_workflow_run(
        self,
        owner: str,
        *,
        lease_seconds: int = 180,
    ) -> dict[str, Any] | None:
        """Lease one pending runtime action for crash-safe worker processing."""

        now = _now()
        with self.connect(immediate=True) as conn:
            row = conn.execute(
                self.repository.claim_query(
                    """
                SELECT * FROM workflow_runs
                WHERE runtime='langgraph'
                  AND status IN (
                      'start_pending', 'resume_pending',
                      'running_start', 'running_resume'
                  )
                  AND next_attempt_at <= ?
                AND (lease_expires_at IS NULL OR lease_expires_at <= ?)
                ORDER BY created_at LIMIT 1
                    """
                ),
                (_iso(now), _iso(now)),
            ).fetchone()
            if not row:
                return None
            action = "resume" if row["status"] in {
                "resume_pending",
                "running_resume",
            } else "start"
            lease_token = f"workflow-lease-{uuid.uuid4().hex}"
            running_status = f"running_{action}"
            cursor = conn.execute(
                """
                UPDATE workflow_runs
                SET status=?, attempts=attempts+1, lease_owner=?, lease_token=?,
                    lease_expires_at=?, updated_at=?
                WHERE id=? AND (lease_expires_at IS NULL OR lease_expires_at <= ?)
                """,
                (
                    running_status,
                    owner,
                    lease_token,
                    _iso(now + timedelta(seconds=max(lease_seconds, 30))),
                    _iso(now),
                    row["id"],
                    _iso(now),
                ),
            )
            if cursor.rowcount != 1:
                return None
            leased = conn.execute(
                "SELECT * FROM workflow_runs WHERE id=?", (row["id"],)
            ).fetchone()
            item = self._serialize_workflow_run(leased, include_private=True)
            item["action"] = action
            return item

    def complete_workflow_run(
        self,
        run_id: str,
        *,
        lease_token: str,
        status: str,
        state: Optional[dict[str, Any]] = None,
        checkpoint: Optional[dict[str, Any]] = None,
        actor: str = "command-center-runtime",
    ) -> dict[str, Any]:
        if status not in {"awaiting_approval", "ready", "cancelled"}:
            raise CommandCenterError(f"invalid workflow runtime status: {status}")
        with self.connect(immediate=True) as conn:
            run = conn.execute(
                "SELECT * FROM workflow_runs WHERE id=?", (run_id,)
            ).fetchone()
            if not run:
                raise CommandCenterError(f"workflow run not found: {run_id}")
            if str(run["lease_token"] or "") != str(lease_token or ""):
                raise CommandCenterError(f"workflow run lease lost: {run_id}")
            resume_payload = _loads(run["resume_payload_json"], {})
            next_status = status
            if status == "awaiting_approval" and resume_payload:
                next_status = "resume_pending"
            completed_at = _iso() if next_status in {"ready", "cancelled"} else None
            conn.execute(
                """
                UPDATE workflow_runs
                SET status=?, state_json=?, checkpoint_json=?, last_error=NULL,
                    lease_owner=NULL, lease_token=NULL, lease_expires_at=NULL,
                    next_attempt_at=?, updated_at=?, completed_at=?
                WHERE id=? AND lease_token=?
                """,
                (
                    next_status,
                    _json(state or {}),
                    _json(checkpoint or {}),
                    _iso(),
                    _iso(),
                    completed_at,
                    run_id,
                    lease_token,
                ),
            )
            mission = self._require_mission(conn, run["mission_id"])
            self._add_event(
                conn,
                run["mission_id"],
                "workflow_runtime_checkpointed",
                mission["status"],
                mission["status"],
                actor,
                f"Workflow {run_id} reached {next_status}",
                {
                    "workflow_run_id": run_id,
                    "runtime": run["runtime"],
                    "runtime_status": next_status,
                    "checkpoint": checkpoint or {},
                },
            )
            self._sync_mission_ledger_safe(conn, run["mission_id"])
            updated = conn.execute(
                "SELECT * FROM workflow_runs WHERE id=?", (run_id,)
            ).fetchone()
            return self._serialize_workflow_run(updated)

    def fail_workflow_run(
        self,
        run_id: str,
        *,
        lease_token: str,
        error: str,
        actor: str = "command-center-runtime",
    ) -> dict[str, Any]:
        max_attempts = max(
            1, int(os.getenv("COMMAND_CENTER_WORKFLOW_MAX_ATTEMPTS", "3"))
        )
        with self.connect(immediate=True) as conn:
            run = conn.execute(
                "SELECT * FROM workflow_runs WHERE id=?", (run_id,)
            ).fetchone()
            if not run:
                raise CommandCenterError(f"workflow run not found: {run_id}")
            if str(run["lease_token"] or "") != str(lease_token or ""):
                raise CommandCenterError(f"workflow run lease lost: {run_id}")
            action = "resume" if run["status"] == "running_resume" else "start"
            terminal = int(run["attempts"] or 0) >= max_attempts
            next_status = "failed" if terminal else f"{action}_pending"
            delay = min(60, 2 ** max(1, int(run["attempts"] or 1)))
            conn.execute(
                """
                UPDATE workflow_runs
                SET status=?, next_attempt_at=?, lease_owner=NULL, lease_token=NULL,
                    lease_expires_at=NULL, last_error=?, updated_at=?, completed_at=?
                WHERE id=? AND lease_token=?
                """,
                (
                    next_status,
                    _iso(_now() + timedelta(seconds=delay)),
                    str(error or "")[:4000],
                    _iso(),
                    _iso() if terminal else None,
                    run_id,
                    lease_token,
                ),
            )
            mission = self._require_mission(conn, run["mission_id"])
            self._add_event(
                conn,
                run["mission_id"],
                "workflow_runtime_failed" if terminal else "workflow_runtime_retrying",
                mission["status"],
                mission["status"],
                actor,
                str(error or "")[:1000],
                {
                    "workflow_run_id": run_id,
                    "attempt": int(run["attempts"] or 0),
                    "max_attempts": max_attempts,
                    "next_status": next_status,
                },
            )
            if terminal and mission["status"] not in TERMINAL_MISSION_STATES:
                target = (
                    "planning"
                    if mission["status"] == "awaiting_approval"
                    else "waiting_feedback"
                )
                if target in MISSION_TRANSITIONS.get(mission["status"], set()):
                    conn.execute(
                        """
                        UPDATE orchestration_missions
                        SET status=?, last_error=?, updated_at=? WHERE id=?
                        """,
                        (target, str(error or "")[:4000], _iso(), mission["id"]),
                    )
                    if target == "planning":
                        conn.execute(
                            """
                            UPDATE mission_approvals
                            SET decision='runtime_failed', decided_at=?, decided_by=?,
                                comment=?
                            WHERE mission_id=? AND plan_version=? AND decision='pending'
                            """,
                            (
                                _iso(),
                                actor,
                                str(error or "")[:1000],
                                mission["id"],
                                run["plan_version"],
                            ),
                        )
                        conn.execute(
                            """
                            UPDATE mission_plan_versions SET status='runtime_failed'
                            WHERE mission_id=? AND version=?
                            """,
                            (mission["id"], run["plan_version"]),
                        )
                    failed_mission = self._require_mission(conn, mission["id"])
                    self._queue_notification(
                        conn,
                        mission=failed_mission,
                        text=(
                            f"任务 {mission['id']} 的工作流运行时在 "
                            f"{max_attempts} 次尝试后仍失败："
                            f"{str(error or '')[:500]}"
                        ),
                        event_key=f"workflow-failed:{run_id}",
                    )
            self._sync_mission_ledger_safe(conn, run["mission_id"])
            updated = conn.execute(
                "SELECT * FROM workflow_runs WHERE id=?", (run_id,)
            ).fetchone()
            return self._serialize_workflow_run(updated)

    def get_workflow_run(
        self,
        mission_id: str,
        *,
        plan_version: int | None = None,
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            version = plan_version
            if version is None:
                mission = self._require_mission(conn, mission_id)
                version = int(mission["plan_version"] or 0)
            row = conn.execute(
                """
                SELECT * FROM workflow_runs
                WHERE mission_id=? AND plan_version=?
                """,
                (mission_id, int(version)),
            ).fetchone()
            return self._serialize_workflow_run(row) if row else None

    def workflow_runtime_status(self) -> dict[str, Any]:
        with self.connect() as conn:
            counts = {
                row["status"]: int(row["count"])
                for row in conn.execute(
                    """
                    SELECT status, COUNT(*) AS count
                    FROM workflow_runs GROUP BY status
                    """
                ).fetchall()
            }
            runtimes = {
                row["runtime"]: int(row["count"])
                for row in conn.execute(
                    """
                    SELECT runtime, COUNT(*) AS count
                    FROM workflow_runs GROUP BY runtime
                    """
                ).fetchall()
            }
            checkpoint_storage: dict[str, Any] = {
                "status": "local" if self.repository.backend == "sqlite" else "unprobed",
                "backend": "sqlite" if self.repository.backend == "sqlite" else "postgresql",
            }
            if self.repository.backend == "postgresql":
                missing = sorted(
                    table
                    for table in POSTGRES_CHECKPOINT_TABLES
                    if not self.repository.table_exists(conn, table)
                )
                installed_version = -1
                if "checkpoint_migrations" not in missing:
                    row = conn.execute(
                        "SELECT MAX(v) AS version FROM checkpoint_migrations"
                    ).fetchone()
                    installed_version = int(row["version"]) if row and row["version"] is not None else -1
                required_version = postgres_checkpoint_required_version()
                checkpoint_storage = {
                    "status": (
                        "ready"
                        if not missing and installed_version >= required_version >= 0
                        else "degraded"
                    ),
                    "backend": "postgresql",
                    "installed_version": installed_version,
                    "required_version": required_version,
                    "missing_tables": missing,
                    "runtime_ddl": False,
                }
        checkpoint_database_url = (
            str(getattr(self.repository, "database_url", ""))
            if self.repository.backend == "postgresql"
            else ""
        )
        return {
            **workflow_runtime_catalog(checkpoint_database_url),
            "by_status": counts,
            "by_runtime": runtimes,
            "checkpoint_storage": checkpoint_storage,
        }

    def requeue_stale_steps(self) -> int:
        now = _iso()
        recovered = 0
        with self.connect(immediate=True) as conn:
            rows = conn.execute(
                """
                SELECT * FROM mission_steps
                WHERE status='running' AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?
                """,
                (now,),
            ).fetchall()
            for step in rows:
                contract = self._serialize_step(step)
                self._attach_plan_step_contract(conn, contract)
                uncertain_effect = bool(contract.get("side_effect"))
                scoped = bool((contract.get('evidence_scope') or {}).get('enforced'))
                reservation = None
                if scoped and self.repository.table_columns(conn, 'work_runs'):
                    key = str(contract.get('idempotency_key') or f"mission-step:{step['id']}") + ':evidence-attempt:' + str(int(step['attempt_count'] or 0))
                    reservation = conn.execute('SELECT id, dispatch_id, mission_id FROM work_runs WHERE idempotency_key=? ORDER BY attempt DESC LIMIT 1', (key,)).fetchone()
                scoped_ambiguous = bool(scoped and reservation)
                scoped_exhausted = bool(scoped and int(step['attempt_count'] or 0) >= int(contract.get('max_attempts') or 1))
                pilot = False
                if step["task_type"] == "cluster_operation":
                    from services import cluster_journal as journal
                    pilot = any(r["step_id"] == step["id"] for r in journal.history(conn, step["mission_id"]))
                must_stop = pilot or uncertain_effect or scoped_ambiguous or scoped_exhausted
                changed = conn.execute(
                    """
                    UPDATE mission_steps
                    SET status=?, lease_owner=NULL, lease_token=NULL,
                        lease_expires_at=NULL, updated_at=?
                    WHERE id=? AND status='running' AND lease_token=?
                      AND lease_expires_at=? AND lease_expires_at<=?
                    """,
                    ("failed" if must_stop else "ready", now, step["id"], step["lease_token"], step["lease_expires_at"], now),
                )
                if changed.rowcount != 1:
                    continue
                recovered += 1
                if pilot:
                    journal.interrupt(self, conn, step["mission_id"])
                    result = {"success": False, "error": "远端执行租约过期，已停止重新派发，请核实回执。"}
                    conn.execute("UPDATE mission_steps SET result_json=?, completed_at=? WHERE id=?",
                                 (_json(result), now, step["id"]))
                elif uncertain_effect:
                    # A lost receipt cannot establish whether an external write happened.
                    # Preserve uncertainty and require verification before any new execution.
                    result = compensation_service.enrich_execution_result(contract, {
                        "success": False,
                        "error": "执行租约已过期，写入结果未知；已停止自动重试，请先审批只读核实。",
                        "recovery_reason": "lease_expired_before_receipt",
                    })
                    result["effect_ids"] = self._persist_effect_records(
                        conn, step=step, step_contract=contract, result=result,
                        next_status="failed", actor="command-center",
                    )
                    conn.execute(
                        "UPDATE mission_steps SET result_json=?, completed_at=? WHERE id=?",
                        (_json(result), now, step["id"]),
                    )
                elif scoped_ambiguous or scoped_exhausted:
                    reason = 'scoped_execution_outcome_unknown' if scoped_ambiguous else 'attempt_budget_exhausted'
                    result = {'success': False, 'error': '试点执行租约失效；已有保留记录或次数预算已耗尽，停止自动重跑，请核实后重新规划。',
                              'recovery_control': {'enforced': True, 'requires_replan': True, 'reason_code': reason}}
                    if reservation and reservation['mission_id'] == step['mission_id'] and reservation['dispatch_id'] == f"mission-step:{step['id']}":
                        result['reserved_work_run_id'] = reservation['id']
                    conn.execute('UPDATE mission_steps SET result_json=?, completed_at=? WHERE id=?', (_json(result), now, step['id']))
                self._add_event(
                    conn,
                    step["mission_id"],
                    "step_recovery_required" if must_stop else "step_requeued",
                    "running",
                    "running",
                    "command-center",
                    result["error"] if must_stop else f"Recovered stale step {step['title']}",
                    {"step_id": step["id"]},
                )
                self._sync_mission_ledger_safe(conn, step["mission_id"])
            return recovered

    def claim_ready_steps(
        self,
        owner: str,
        *,
        limit: int = 3,
        lease_seconds: int = 900,
        cluster_step_id: str = "",
        remote_grant: tuple[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        if limit <= 0:
            return []
        claimed: list[dict[str, Any]] = []
        # Cluster work is never routed into the generic LLM/OpenClaw worker.
        executors = ["openclaw"]
        if deterministic.enabled():
            executors.append(deterministic.EXECUTOR)
        if code_workspace.enabled():
            executors.append(code_workspace.EXECUTOR)
        generic_executors = "(" + ",".join("'" + value + "'" for value in executors) + ")"
        lane = ("AND s.task_type='cluster_operation' AND s.executor='cluster-readonly-v1' AND s.id=?"
                if cluster_step_id else
                f"AND s.task_type!='cluster_operation' AND s.executor IN {generic_executors}")
        # Filter before LIMIT and row locking. Every declared dependency must
        # match a distinct completed step from this mission and plan.
        # Malformed rows must neither run nor abort the scan for other missions.
        # Use a null dependency (never matches a step) instead of an empty list.
        if self.repository.backend == "postgresql":
            dependencies = """json_array_elements_text(CAST(
                CASE WHEN s.dependencies_json IS JSON ARRAY
                     THEN s.dependencies_json ELSE '[null]' END AS json)) AS dep(value)"""
        else:
            dependencies = """json_each(CASE
                WHEN NOT json_valid(s.dependencies_json) THEN '[null]'
                WHEN json_type(s.dependencies_json)='array' THEN s.dependencies_json
                ELSE '[null]' END) AS dep"""
        query = self.repository.claim_query(
            f"""
            SELECT s.* FROM mission_steps s
            JOIN orchestration_missions m ON m.id=s.mission_id
            WHERE s.status='ready' AND m.status='running'
              AND s.plan_version=m.plan_version
              {lane}
              AND (s.dependencies_json='[]' OR (
                  SELECT COUNT(*)=COUNT(DISTINCT d.id)
                  FROM {dependencies}
                  LEFT JOIN mission_steps d ON d.id=dep.value
                    AND d.mission_id=s.mission_id AND d.plan_version=s.plan_version
                    AND d.status='completed'
              ))
            ORDER BY m.created_at, s.order_index, s.id
            LIMIT ?
            """,
            table_alias="s",
        )

        def candidates(conn: Any) -> Iterator[Any]:
            # Awaiting approval and exhausted steps leave the ready queue.
            # Refill only vacancies, bounding extra locks and writes per poll.
            budget = limit + 16
            while budget > 0 and len(claimed) < limit:
                size = min(limit - len(claimed), budget)
                params = (cluster_step_id, size) if cluster_step_id else (size,)
                rows = conn.execute(query, params).fetchall()
                yield from rows
                if cluster_step_id or len(rows) < size:
                    return
                budget -= len(rows)

        with self.connect(immediate=True) as conn:
            for step in candidates(conn):
                mission = self._require_mission(conn, step["mission_id"])
                if mission["status"] != "running" or mission["plan_version"] != step["plan_version"]:
                    continue
                step_contract = self._serialize_step(step)
                self._attach_plan_step_contract(conn, step_contract)
                if cluster_step_id and step_contract.get("approval_required") is not True:
                    continue
                if not cluster_step_id and (step["executor"] in {deterministic.EXECUTOR, code_workspace.EXECUTOR} or self._recovery_enabled() or (step_contract.get('evidence_scope') or {}).get('enforced')):
                    if int(step["attempt_count"] or 0) >= int(step_contract.get("max_attempts") or 1):
                        blocked = {"success": False, "error": "执行次数预算已耗尽，请重新规划", "recovery_control": {"enforced": True, "requires_replan": True, "reason_code": "attempt_budget_exhausted"}}
                        conn.execute("UPDATE mission_steps SET status='failed', result_json=?, updated_at=? WHERE id=? AND status='ready'", (_json(blocked), _iso(), step["id"]))
                        self._add_event(conn, mission["id"], "step_budget_exhausted", "running", "running", "decision-router", blocked["error"], {"step_id": step["id"]})
                        continue
                authorized, step_approval_id = self._authorize_step_execution(
                    conn,
                    mission,
                    step_contract,
                )
                if not authorized:
                    continue
                if cluster_step_id and remote_grant is not None:
                    if remote_grant != (step_approval_id, self._step_contract_hash(step_contract)):
                        raise InvalidMissionTransition("需要本次检查的单次授权")
                lease_token = f"lease-{uuid.uuid4().hex}"
                now = _now()
                cursor = conn.execute(
                    """
                    UPDATE mission_steps
                    SET status='running', attempt_count=attempt_count+1,
                        lease_owner=?, lease_token=?, lease_expires_at=?,
                        started_at=COALESCE(started_at, ?), updated_at=?
                    WHERE id=? AND status='ready'
                      AND EXISTS (
                          SELECT 1 FROM orchestration_missions current_mission
                          WHERE current_mission.id=mission_steps.mission_id
                            AND current_mission.status='running'
                            AND current_mission.plan_version=mission_steps.plan_version
                      )
                    """,
                    (
                        owner,
                        lease_token,
                        _iso(now + timedelta(seconds=max(lease_seconds, 60))),
                        _iso(now),
                        _iso(now),
                        step["id"],
                    ),
                )
                if cursor.rowcount == 1:
                    if step_approval_id:
                        consumed_at = _iso()
                        consumed = conn.execute(
                            """
                            UPDATE mission_step_approvals
                            SET status='consumed', consumed_at=?
                            WHERE id=? AND status='approved' AND consumed_at IS NULL
                              AND mission_id=? AND plan_version=? AND step_id=?
                              AND contract_hash=? AND expires_at>?
                            """,
                            (consumed_at, step_approval_id, mission["id"], step["plan_version"],
                             step["id"], self._step_contract_hash(step_contract), consumed_at),
                        )
                        if consumed.rowcount != 1:
                            raise InvalidMissionTransition("step approval consumption lost concurrent race")
                    updated = conn.execute(
                        "SELECT * FROM mission_steps WHERE id=?",
                        (step["id"],),
                    ).fetchone()
                    serialized_step = self._serialize_step(updated)
                    self._attach_plan_step_contract(conn, serialized_step)
                    if step_approval_id:
                        approval_row = conn.execute(
                            "SELECT * FROM mission_step_approvals WHERE id=?",
                            (step_approval_id,),
                        ).fetchone()
                        serialized_step["step_approval"] = self._serialize_step_approval(
                            approval_row
                        )
                    routing_decision = None
                    if decision_router_service.enabled() and not cluster_step_id:
                        routing_decision = decision_router_service.route(serialized_step)
                        serialized_step["routing_decision"] = routing_decision
                    claimed.append(serialized_step)
                    self._add_event(
                        conn,
                        step["mission_id"],
                        "step_started",
                        "running",
                        "running",
                        step["agent_id"],
                        step["title"],
                        {
                            "step_id": step["id"],
                            "step_approval_id": step_approval_id or None,
                            **({"routing_decision": routing_decision} if routing_decision else {}),
                        },
                    )
        return claimed

    def attach_work_run(
        self,
        step_id: str,
        work_run_id: str,
        *,
        lease_token: str,
    ) -> None:
        with self.connect(immediate=True) as conn:
            cursor = conn.execute(
                """
                UPDATE mission_steps
                SET work_run_id=?, updated_at=?
                WHERE id=? AND status='running' AND lease_token=?
                  AND lease_expires_at>?
                  AND EXISTS (
                      SELECT 1 FROM orchestration_missions mission
                      WHERE mission.id=mission_steps.mission_id
                        AND mission.status='running'
                        AND mission.plan_version=mission_steps.plan_version
                  )
                """,
                (work_run_id, _iso(), step_id, str(lease_token or ""), _iso()),
            )
            if cursor.rowcount != 1:
                raise InvalidMissionTransition(
                    f"stale or cancelled step work run rejected: {step_id}"
                )

    def renew_step_lease(
        self,
        step_id: str,
        *,
        lease_token: str,
        lease_seconds: int = 900,
    ) -> str:
        lease_expires_at = _iso(
            _now() + timedelta(seconds=max(60, int(lease_seconds)))
        )
        with self.connect(immediate=True) as conn:
            cursor = conn.execute(
                """
                UPDATE mission_steps
                SET lease_expires_at=?, updated_at=?
                WHERE id=? AND status='running' AND lease_token=?
                  AND lease_expires_at>?
                  AND EXISTS (
                      SELECT 1 FROM orchestration_missions mission
                      WHERE mission.id=mission_steps.mission_id
                        AND mission.status='running'
                        AND mission.plan_version=mission_steps.plan_version
                  )
                """,
                (
                    lease_expires_at,
                    _iso(),
                    step_id,
                    str(lease_token or ""),
                    _iso(),
                ),
            )
            if cursor.rowcount != 1:
                raise InvalidMissionTransition(
                    f"step lease was lost or cancelled: {step_id}"
                )
        return lease_expires_at

