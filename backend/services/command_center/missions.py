"""Mission lifecycle for the command-center package."""

from __future__ import annotations

import hashlib
from contextlib import nullcontext
import json
import os
import re
import sqlite3
import uuid
from datetime import timedelta
from typing import Any, Optional

from services.command_center.common import (
    APPROVE_PATTERN,
    CANCEL_PATTERN,
    MISSION_ID_PATTERN,
    MISSION_TRANSITIONS,
    REJECT_PATTERN,
    TERMINAL_MISSION_STATES,
    _iso,
    _json,
    _loads,
    _now,
)
from services.command_center.errors import (
    CommandCenterError,
    InvalidMissionTransition,
    MissionNotFound,
)
from services import mission_code_workspace_service as code_workspace
from services.plan_quality_service import plan_quality_service
from services.evidence_scope_policy import load_evidence_policy, pin_evidence_scope, context_binding_snapshot


class MissionLifecycleMixin:
    def create_mission(
        self,
        *,
        objective: str,
        requested_by: str,
        project_id: str = "",
        mission_type: str = "",
        title: str = "",
        context: Optional[dict[str, Any]] = None,
        profile_user_id: str = "",
        reserve_planning: bool = False,
        planning_owner: str = "",
        idempotency_key: str = "",
        _connection=None,
    ) -> dict[str, Any]:
        context_value = context or {}
        direct_type = str(
            mission_type
            or context_value.get("mission_type")
            or context_value.get("project_type")
            or ""
        ).strip()
        if not direct_type and project_id:
            project = next(
                (
                    item
                    for item in self._list_projects()
                    if str(item.get("id") or "") == str(project_id)
                ),
                None,
            )
            if project:
                direct_type = self._normalize_project_type(
                    project.get("project_type") or project.get("type")
                )
        direct_type = self._normalize_project_type(direct_type)
        creation_fingerprint = ""
        owner = str(profile_user_id or requested_by).strip()
        if idempotency_key:
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", idempotency_key):
                raise CommandCenterError("invalid mission idempotency key")
            creation_fingerprint = hashlib.sha256(json.dumps({
                "objective": objective.strip(), "title": title, "project_id": project_id,
                "mission_type": direct_type, "context": context_value,
                "owner": owner, "reserve_planning": reserve_planning, "planning_owner": planning_owner,
            }, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        return self.process_inbound(
            channel="dashboard",
            external_conversation_id=(f"dashboard-create:{hashlib.sha256(owner.encode()).hexdigest()}" if idempotency_key else f"dashboard:{requested_by}"),
            user_external_id=requested_by,
            content=objective,
            external_message_id=f"ui-key-{idempotency_key}" if idempotency_key else f"ui-{uuid.uuid4().hex}",
            _connection=_connection,
            metadata={
                "project_id": project_id,
                "title": title,
                "context": context_value,
                "intent_type": (
                    "document_project"
                    if direct_type == "document"
                    else "software_project"
                ),
                "execution_requested": True,
                "profile_user_id": profile_user_id
                or requested_by,
                "suppress_notification": True,
                "_creation_fingerprint": creation_fingerprint,
                "_direct_mission": True,
                "_reserve_planning": reserve_planning,
                "_planning_owner": planning_owner,
            },
        )["mission"]

    def create_preplanned_mission(
        self,
        *,
        objective: str,
        requested_by: str,
        plan: dict[str, Any],
        project_id: str = "",
        title: str = "",
        context: Optional[dict[str, Any]] = None,
        profile_user_id: str = "",
        auto_approve: bool = False,
        approved_by: str = "",
    ) -> dict[str, Any]:
        owner = requested_by or "dashboard-planner"
        mission = self.create_mission(
            objective=objective,
            requested_by=owner,
            project_id=project_id,
            title=title,
            context=context,
            profile_user_id=profile_user_id,
            reserve_planning=True,
            planning_owner=owner,
        )
        planned = self.save_plan(
            mission["id"],
            plan,
            created_by_agent_id=owner,
        )
        if not auto_approve:
            return planned
        return self.approve(
            mission["id"],
            decided_by=approved_by or owner,
            comment="项目迭代批次由项目经理面板批准执行",
        )

    def claim_planning_mission(
        self,
        owner: str,
        *,
        lease_seconds: int = 300,
    ) -> dict[str, Any] | None:
        now = _now()
        with self.connect(immediate=True) as conn:
            row = conn.execute(
                self.repository.claim_query(
                    """
                SELECT * FROM orchestration_missions
                WHERE status IN ('received', 'planning')
                  AND (lease_expires_at IS NULL OR lease_expires_at <= ? OR lease_owner=?)
                ORDER BY created_at ASC LIMIT 1
                    """
                ),
                (_iso(now), owner),
            ).fetchone()
            if not row:
                return None
            previous = row["status"]
            conn.execute(
                """
                UPDATE orchestration_missions
                SET status='planning', lease_owner=?, lease_expires_at=?, updated_at=?
                WHERE id=?
                """,
                (
                    owner,
                    _iso(now + timedelta(seconds=max(lease_seconds, 60))),
                    _iso(now),
                    row["id"],
                ),
            )
            self._add_event(
                conn,
                row["id"],
                "planning_started" if previous == "received" else "planning_resumed",
                previous,
                "planning",
                owner,
                "Optimus is producing an approval-gated plan",
                {},
            )
            return self._serialize_mission(
                conn,
                conn.execute("SELECT * FROM orchestration_missions WHERE id=?", (row["id"],)).fetchone(),
            )

    def save_plan(
        self,
        mission_id: str,
        plan: dict[str, Any],
        *,
        created_by_agent_id: str = "optimus",
        _planning_binding: dict[str, Any] | None = None,
        _remote_registration=None,
        _connection=None,
    ) -> dict[str, Any]:
        steps = list(plan.get("steps") or []) if isinstance(plan, dict) else []
        if not steps:
            raise CommandCenterError("plan must include at least one step")
        with nullcontext(_connection) if _connection is not None else self.connect(immediate=True) as conn:
            if _remote_registration is not None:
                from services import cluster_journal as journal
                key = journal.registration_key(_remote_registration[0].request_id)
                self.repository.lock_key(conn, key)
                registered = conn.execute(
                    "SELECT mission_id FROM mission_events WHERE event_type=? AND event_key=?", (journal.EVENT, key)
                ).fetchone()
                if registered:
                    if registered["mission_id"] != mission_id:
                        raise InvalidMissionTransition("远程请求编号已被占用")
                    return self._serialize_mission(conn, self._require_mission(conn, mission_id))
            mission = self._require_mission(conn, mission_id)
            if _loads(mission["context_json"], {}).get("remote_probe"):
                raise InvalidMissionTransition("只读检查不允许改写计划")
            if mission["status"] not in {"planning", "waiting_feedback", "failed"}:
                raise InvalidMissionTransition(
                    f"cannot save plan while mission is {mission['status']}"
                )
            try:
                plan = plan_quality_service.enrich_plan(plan, mission=mission)
            except ValueError as exc:
                raise CommandCenterError('invalid plan contract: ' + str(exc)) from exc
            quality = plan.get("plan_quality") if isinstance(plan.get("plan_quality"), dict) else {}
            blockers = quality.get("blockers") if isinstance(quality.get("blockers"), list) else []
            if blockers:
                raise CommandCenterError(
                    "计划质量检查未通过：" + "；".join(str(item) for item in blockers[:4])
                )
            steps = list(plan.get("steps") or [])
            version = int(mission["plan_version"] or 0) + 1
            plan_id = f"plan-{uuid.uuid4().hex[:12]}"
            summary = str(plan.get("summary") or f"{len(steps)} 个协作步骤")
            step_ids = {index: f"step-{uuid.uuid4().hex[:12]}" for index in range(1, len(steps) + 1)}
            try:
                scope_policy = load_evidence_policy()
            except (ValueError, OSError) as exc:
                raise CommandCenterError('evidence scope configuration unavailable: ' + str(exc)) from exc
            planning_snapshot = context_binding_snapshot(conn.execute(
                "SELECT * FROM mission_context_bindings WHERE mission_id=? AND plan_version=? AND step_id='' AND purpose='planning'",
                (mission_id, version)).fetchone())
            project = None
            if scope_policy and scope_policy['enabled'] and any(
                p['project_id'] == str(mission['project_id'] or '') for p in scope_policy['projects']
            ):
                project = next((p for p in self._list_projects() if str(p.get('id')) == str(mission['project_id'])), None)
            for index, raw_step in enumerate(steps, start=1):
                raw_step.pop('evidence_scope', None)
                if scope_policy:
                    raw_step['evidence_scope'] = pin_evidence_scope(
                        raw_step, mission, project, scope_policy, step_id=step_ids[index], plan_version=version)
                    if raw_step['evidence_scope']['enforced']:
                        if (_planning_binding is None or planning_snapshot is None or
                            context_binding_snapshot(_planning_binding) != planning_snapshot):
                            raise CommandCenterError('scoped planning snapshot changed or was not rendered; regenerate the plan before approval')
                        raw_step['evidence_scope']['planning_context'] = planning_snapshot
            conn.execute(
                """
                INSERT INTO mission_plan_versions
                (id, mission_id, version, summary, rationale, risk_level, raw_plan,
                 status, created_by_agent_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                """,
                (
                    plan_id,
                    mission_id,
                    version,
                    summary,
                    str(plan.get("rationale") or ""),
                    str(plan.get("risk_level") or "medium"),
                    _json(plan),
                    created_by_agent_id,
                    _iso(),
                ),
            )
            for index, raw_step in enumerate(steps, start=1):
                order_index = int(raw_step.get("order_index") or index)
                dependency_ids = []
                for dependency in raw_step.get("depends_on") or []:
                    try:
                        dependency_index = int(dependency)
                    except (TypeError, ValueError):
                        continue
                    if dependency_index in step_ids and dependency_index != index:
                        dependency_ids.append(step_ids[dependency_index])
                conn.execute(
                    """
                    INSERT INTO mission_steps
                    (id, mission_id, plan_version, order_index, title, description,
                     task_type, agent_id, executor, status, dependencies_json,
                     input_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?)
                    """,
                    (
                        step_ids[index],
                        mission_id,
                        version,
                        order_index,
                        str(raw_step.get("title") or f"步骤 {index}"),
                        str(raw_step.get("description") or ""),
                        str(raw_step.get("task_type") or "general"),
                        str(raw_step.get("agent_id") or "optimus"),
                        str(raw_step.get("executor") or "openclaw"),
                        _json(dependency_ids),
                        _json(raw_step.get("input") or {}),
                        _iso(),
                    ),
                )
            approval_id = f"approval-{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO mission_approvals
                (id, mission_id, plan_version, decision, requested_at)
                VALUES (?, ?, ?, 'pending', ?)
                """,
                (approval_id, mission_id, version, _iso()),
            )
            runtime_selection = self.workflow_runtime_selector(plan)
            runtime_name = str(runtime_selection.get("runtime") or "legacy")
            if runtime_name not in {"legacy", "langgraph"}:
                runtime_selection = {
                    **runtime_selection,
                    "runtime": "legacy",
                    "eligible": False,
                    "reason": "invalid_runtime_selection",
                }
                runtime_name = "legacy"
            workflow_run_id = f"workflow-{uuid.uuid4().hex[:12]}"
            mission_run = self._ensure_mission_run(conn, mission_id)
            planning_binding = conn.execute(
                """
                SELECT context_pack_id FROM mission_context_bindings
                WHERE mission_id=? AND plan_version=? AND step_id='' AND purpose='planning'
                """,
                (mission_id, version),
            ).fetchone()
            workflow_input = {
                "workflow_run_id": workflow_run_id,
                "mission_run_id": mission_run["id"],
                "correlation_id": mission_run["correlation_id"],
                "mission_id": mission_id,
                "plan_version": version,
                "flow_key": str(runtime_selection.get("flow_key") or "general"),
                "highest_risk": str(
                    runtime_selection.get("highest_risk") or "L1"
                ),
                "context_pack_id": (
                    str(planning_binding["context_pack_id"] or "")
                    if planning_binding
                    else ""
                ),
                "status": "ready" if runtime_name == "legacy" else "pending_start",
                "evidence_refs": [],
            }
            now = _iso()
            conn.execute(
                """
                INSERT INTO workflow_runs
                (id, mission_id, mission_run_id, correlation_id,
                 plan_version, runtime, flow_key, highest_risk,
                 selection_reason, thread_id, checkpoint_namespace, status,
                 input_json, state_json, next_attempt_at, created_at, updated_at,
                 completed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pilot', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    workflow_run_id,
                    mission_id,
                    mission_run["id"],
                    mission_run["correlation_id"],
                    version,
                    runtime_name,
                    workflow_input["flow_key"],
                    workflow_input["highest_risk"],
                    str(runtime_selection.get("reason") or ""),
                    workflow_run_id,
                    "ready" if runtime_name == "legacy" else "start_pending",
                    _json(workflow_input),
                    _json(workflow_input if runtime_name == "legacy" else {}),
                    now,
                    now,
                    now,
                    now if runtime_name == "legacy" else None,
                ),
            )
            conn.execute(
                """
                UPDATE orchestration_missions
                SET status='awaiting_approval', plan_version=?, approval_status='pending',
                    lease_owner=NULL, lease_expires_at=NULL, last_error=NULL, updated_at=?
                WHERE id=?
                """,
                (version, _iso(), mission_id),
            )
            self._add_event(
                conn,
                mission_id,
                "plan_proposed",
                mission["status"],
                "awaiting_approval",
                created_by_agent_id,
                summary,
                {
                    "version": version,
                    "step_count": len(steps),
                    "flow_key": (plan.get("flow_spec") or {}).get("flow_key"),
                    "flow_version": (plan.get("flow_spec") or {}).get("version"),
                    "highest_risk": (plan.get("risk_assessment") or {}).get("highest_risk"),
                    "quality_score": (plan.get("plan_quality") or {}).get("score"),
                    "workflow_runtime": runtime_name,
                    "workflow_runtime_reason": runtime_selection.get("reason"),
                },
            )
            updated = self._require_mission(conn, mission_id)
            lines = [
                f"任务 {mission_id} 的执行计划已生成（V{version}）",
                summary,
                "",
            ]
            for index, step in enumerate(steps, start=1):
                risk_class = str(step.get("risk_class") or "")
                approval_label = " · 需明确审批" if step.get("approval_required") else ""
                lines.append(
                    f"{index}. {step.get('title') or f'步骤 {index}'}"
                    f" · {step.get('agent_id') or 'optimus'}"
                    f"{f' · {risk_class}' if risk_class else ''}"
                    f"{approval_label}"
                )
            context_binding = conn.execute(
                """
                SELECT * FROM mission_context_bindings
                WHERE mission_id=? AND plan_version=? AND step_id='' AND purpose='planning'
                """,
                (mission_id, version),
            ).fetchone()
            lines.extend(
                [
                    "",
                    f"风险等级：{plan.get('risk_level') or 'medium'}",
                    (
                        f"背景快照：{context_binding['context_pack_id']} "
                        f"V{context_binding['context_pack_version']} · "
                        f"{context_binding['citation_count']} 条引用"
                        if context_binding and context_binding["context_pack_id"]
                        else "背景快照：检索降级，详细原因已记录"
                    ),
                    f"回复“批准 {mission_id}”开始执行；回复“驳回 {mission_id} + 意见”重新规划。",
                ]
            )
            self._queue_notification(
                conn,
                mission=updated,
                text="\n".join(lines),
                event_key=f"plan:{mission_id}:{version}",
            )
            if _remote_registration is not None:
                journal.register(self, conn, mission_id, version, step_ids[1], _remote_registration)
                updated = self._require_mission(conn, mission_id)
            self._sync_mission_ledger_safe(conn, mission_id)
            return self._serialize_mission(conn, updated)

    def mark_planning_failed(self, mission_id: str, error: str, *, actor: str) -> dict[str, Any]:
        with self.connect(immediate=True) as conn:
            mission = self._require_mission(conn, mission_id)
            if mission["status"] != "planning":
                raise InvalidMissionTransition("stale planning failure rejected")
            conn.execute(
                """
                UPDATE orchestration_missions
                SET status='waiting_feedback', last_error=?, lease_owner=NULL,
                    lease_expires_at=NULL, updated_at=?
                WHERE id=?
                """,
                (error[:4000], _iso(), mission_id),
            )
            self._add_event(
                conn,
                mission_id,
                "planning_failed",
                mission["status"],
                "waiting_feedback",
                actor,
                error[:1000],
                {},
            )
            updated = self._require_mission(conn, mission_id)
            self._queue_notification(
                conn,
                mission=updated,
                text=f"任务 {mission_id} 的计划生成遇到阻塞：{error[:600]}\n请补充信息或稍后重试。",
                event_key=f"planning-failed:{mission_id}:{updated['updated_at']}",
            )
            self._sync_mission_ledger_safe(conn, mission_id)
            return self._serialize_mission(conn, updated)

    def approve(
        self,
        mission_id: str,
        *,
        decided_by: str,
        comment: str = "",
    ) -> dict[str, Any]:
        with self.connect(immediate=True) as conn:
            mission = self._require_mission(conn, mission_id)
            return self._serialize_mission(
                conn,
                self._decide_approval(
                    conn,
                    mission,
                    decision="approved",
                    decided_by=decided_by,
                    comment=comment,
                ),
            )

    def reject(
        self,
        mission_id: str,
        *,
        decided_by: str,
        comment: str = "",
    ) -> dict[str, Any]:
        with self.connect(immediate=True) as conn:
            mission = self._require_mission(conn, mission_id)
            return self._serialize_mission(
                conn,
                self._decide_approval(
                    conn,
                    mission,
                    decision="rejected",
                    decided_by=decided_by,
                    comment=comment,
                ),
            )

    def cancel(self, mission_id: str, *, actor: str, comment: str = "") -> dict[str, Any]:
        with self.connect(immediate=True) as conn:
            mission = self._require_mission(conn, mission_id)
            return self._serialize_mission(
                conn,
                self._cancel_mission(conn, mission, actor=actor, comment=comment),
            )

    def reopen_for_recovery(
        self,
        mission_id: str,
        *,
        actor: str,
        reason: str,
    ) -> dict[str, Any]:
        detail = str(reason or "").strip()
        if not detail:
            raise CommandCenterError("recovery reason is required")
        with self.connect(immediate=True) as conn:
            mission = self._require_mission(conn, mission_id)
            if mission["status"] != "completed":
                raise InvalidMissionTransition(
                    f"only a completed mission can be reopened for recovery: {mission['status']}"
                )
            previous_plan_version = int(mission["plan_version"] or 0)
            conn.execute(
                """
                UPDATE orchestration_missions
                SET status='waiting_feedback', completed_at=NULL, last_error=?,
                    lease_owner=NULL, lease_expires_at=NULL, updated_at=?
                WHERE id=? AND status='completed'
                """,
                (detail[:4000], _iso(), mission_id),
            )
            self._add_event(
                conn,
                mission_id,
                "mission_reopened_for_recovery",
                "completed",
                "waiting_feedback",
                actor,
                detail[:1000],
                {"previous_plan_version": previous_plan_version},
            )
            self._sync_mission_ledger_safe(conn, mission_id)
            return self._serialize_mission(
                conn,
                self._require_mission(conn, mission_id),
            )

    def record_model_profile(self, mission_id: str, version: int, phase: str, profile: dict | None) -> None:
        if not profile or phase not in {"planning", "evaluation"}:
            return
        with self.connect(immediate=True) as conn:
            conn.execute("UPDATE orchestration_missions SET updated_at=updated_at WHERE id=?", (mission_id,))
            mission = self._require_mission(conn, mission_id)
            if mission["plan_version"] != version or mission["status"] in {"completed", "failed", "cancelled"}:
                return
            self._add_event(conn, mission_id, "model_profile_observed", mission["status"], mission["status"], "command-center",
                            "模型执行档位回执", {"phase": phase, "plan_version": version, "execution_profile": profile})

    def record_code_workspace(self, step_id: str, lease_token: str, workspace: dict) -> None:
        with self.connect(immediate=True) as conn:
            step = conn.execute("SELECT * FROM mission_steps WHERE id=?", (step_id,)).fetchone()
            if not step:
                raise InvalidMissionTransition("Unknown code step")
            cursor = conn.execute(
                """UPDATE mission_steps SET updated_at=updated_at WHERE id=? AND status='running'
                   AND lease_token=? AND lease_expires_at>? AND EXISTS (
                   SELECT 1 FROM orchestration_missions m WHERE m.id=mission_steps.mission_id
                   AND m.status='running' AND m.plan_version=mission_steps.plan_version)""",
                (step_id, lease_token, _iso()),
            )
            if cursor.rowcount != 1 or step["executor"] != code_workspace.EXECUTOR:
                raise InvalidMissionTransition("Stale or invalid code workspace receipt")
            self._add_event(conn, step["mission_id"], "code_workspace_prepared", "running", "running", "command-center",
                            "隔离候选工作树已创建，尚未合并", {"step_id": step_id, "attempt": step["attempt_count"], "workspace": workspace},
                            event_key=f"code-workspace:{step_id}:{step['attempt_count']}")

    def claim_advisor_checkpoint(self, mission_id: str, version: int, checkpoint: str, input_hash: str) -> bool:
        if checkpoint not in {"plan", "repeated_failure", "delivery"}:
            raise ValueError("Unknown advisor checkpoint")
        with self.connect(immediate=True) as conn:
            # Serialize checkpoint ownership on the Mission row in both stores.
            conn.execute("UPDATE orchestration_missions SET updated_at=updated_at WHERE id=?", (mission_id,))
            mission = self._require_mission(conn, mission_id)
            if mission["plan_version"] != version or mission["status"] in {"completed", "failed", "cancelled"}:
                return False
            key = f"advisor:{mission_id}:{version}:{checkpoint}"
            if conn.execute("SELECT id FROM mission_events WHERE mission_id=? AND event_key=?", (mission_id, key)).fetchone():
                return False
            self._add_event(conn, mission_id, "advisor_requested", mission["status"], mission["status"], "advisor",
                            "检查点顾问已领取（仅建议）", {"plan_version": version, "checkpoint": checkpoint, "input_sha256": input_hash}, event_key=key)
            return True

    def complete_advisor_checkpoint(self, mission_id: str, version: int, checkpoint: str, result: dict) -> bool:
        with self.connect(immediate=True) as conn:
            conn.execute("UPDATE orchestration_missions SET updated_at=updated_at WHERE id=?", (mission_id,))
            mission = self._require_mission(conn, mission_id)
            key = f"advisor:{mission_id}:{version}:{checkpoint}"
            requested = conn.execute("SELECT metadata FROM mission_events WHERE mission_id=? AND event_key=?", (mission_id, key)).fetchone()
            if not requested or conn.execute("SELECT id FROM mission_events WHERE mission_id=? AND event_key=?", (mission_id, key + ":result")).fetchone():
                return False
            if mission["plan_version"] != version or mission["status"] in {"completed", "failed", "cancelled"}:
                result = {"status": "discarded", "advisory_only": True, "reason": "stale_checkpoint"}
            self._add_event(conn, mission_id, "advisor_result", mission["status"], mission["status"], "advisor",
                            "检查点顾问：" + str(result.get("status")),
                            {**result, "plan_version": version, "checkpoint": checkpoint,
                             "input_sha256": _loads(requested["metadata"], {}).get("input_sha256")}, event_key=key + ":result")
            return True

    @staticmethod
    def _recovery_enabled() -> bool:
        return os.getenv("COMMAND_CENTER_RECOVERY_CONTROL_ENABLED", "false").lower() == "true"

    def add_feedback(self, mission_id: str, *, actor: str, content: str, replan: bool = False) -> dict[str, Any]:
        text = str(content or "").strip()
        if not text:
            raise CommandCenterError("feedback content is required")
        with self.connect(immediate=True) as conn:
            mission = self._require_mission(conn, mission_id)
            message_id = f"msg-{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO command_messages
                (id, conversation_id, mission_id, direction, external_message_id,
                 sender_id, content, metadata, created_at)
                VALUES (?, ?, ?, 'inbound', ?, ?, ?, '{}', ?)
                """,
                (
                    message_id,
                    mission["conversation_id"],
                    mission_id,
                    f"ui-feedback-{uuid.uuid4().hex}",
                    actor,
                    text,
                    _iso(),
                ),
            )
            return self._apply_feedback(
                conn, mission, message_id=message_id, actor=actor, text=text, replan=replan,
            )

    def _apply_feedback(
        self, conn: sqlite3.Connection, mission: sqlite3.Row, *,
        message_id: str, actor: str, text: str, replan: bool = False, reply_to: str = "",
    ) -> dict[str, Any]:
        """Use the caller's transaction and already authenticated, persisted message."""
        mission_id = mission["id"]
        if self.repository.backend == "postgresql":
            conn.execute("SELECT id FROM orchestration_missions WHERE id=? FOR UPDATE", (mission_id,)).fetchone()
            mission = self._require_mission(conn, mission_id)
        self._add_event(
            conn, mission_id, "feedback_received", mission["status"], mission["status"],
            actor, text, {"message_id": message_id, "replan": replan},
        )
        blocker = ""
        if mission["status"] == "waiting_feedback":
            scope = (mission_id, mission["plan_version"])
            failed = conn.execute(
                """SELECT id, result_json, attempt_count, work_run_id FROM mission_steps
                   WHERE mission_id=? AND plan_version=? AND status='failed'""",
                scope,
            ).fetchall()
            results = {row["id"]: _loads(row["result_json"], {}) for row in failed}
            blocker = self._feedback_blocker(conn, scope, results)
            if _loads(mission["context_json"], {}).get("remote_probe"):
                blocker = "远端检查需要单独核实。如需再次执行，请新建只读检查并重新审批。"
            if not blocker:
                if any((r.get("recovery_control") or {}).get("requires_replan") for r in results.values()):
                    replan = True
                    if int(mission["plan_version"] or 0) >= 3:
                        raise CommandCenterError("受控修复已达到两次重新规划预算，请结束本任务并重新明确范围")
                retry = bool(failed) and not replan
                if retry:
                    # A retry must not inherit the old gate. Keep its provenance in
                    # the ledger without copying private result text into events.
                    for row in failed:
                        self._add_event(
                            conn, mission_id, "step_retry_requested", mission["status"], mission["status"],
                            actor, "反馈触发步骤重试，已留存上次执行摘要。",
                            {
                                "message_id": message_id, "step_id": row["id"],
                                "plan_version": mission["plan_version"], "attempt": row["attempt_count"],
                                "work_run_id": row["work_run_id"],
                                "result_hash": hashlib.sha256(row["result_json"].encode("utf-8")).hexdigest(),
                            },
                        )
                    conn.execute(
                        """
                        UPDATE mission_steps
                        SET status='ready', result_json='{}', lease_owner=NULL,
                            lease_token=NULL,
                            lease_expires_at=NULL, updated_at=?
                        WHERE mission_id=? AND plan_version=? AND status='failed'
                        """,
                        (_iso(), *scope),
                    )
                mission = self._transition(
                    conn, mission, "dispatching" if retry else "planning",
                    actor=actor, detail="User feedback received; orchestration resumed",
                )
        self._queue_notification(
            conn, mission=mission, reply_to=reply_to,
            text=(f"已收到对 {mission_id} 的反馈，{blocker}不会重试原步骤。" if blocker else
                  f"已收到对 {mission_id} 的反馈，擎天柱会纳入后续执行。"),
            event_key=(f"feedback-compensation-blocked:{message_id}" if blocker else f"feedback-ack:{message_id}"),
        )
        self._sync_mission_ledger_safe(conn, mission_id)
        return self._serialize_mission(conn, mission)

    @staticmethod
    def _feedback_blocker(
        conn: sqlite3.Connection, scope: tuple[str, int], results: dict[str, dict[str, Any]],
    ) -> str:
        pending = conn.execute(
            """SELECT COUNT(*) AS count FROM mission_compensations
               WHERE mission_id=? AND plan_version=? AND status!='completed'""",
            scope,
        ).fetchone()["count"]
        if pending:
            return f"仍有 {pending} 个副作用补偿未完成。"
        # A completed verification or rollback supersedes its original receipt.
        # If an old ledger is incomplete, the receipt still fences unsafe replay.
        effects = {
            (row["step_id"], row["effect_key"]): row["status"]
            for row in conn.execute(
                "SELECT step_id, effect_key, status FROM mission_effects WHERE mission_id=? AND plan_version=?",
                scope,
            ).fetchall()
        }
        for step_id, result in results.items():
            for receipt in result.get("side_effects") or []:
                effects.setdefault((step_id, receipt.get("effect_key")), receipt.get("status", "unknown"))
        unresolved = "写入结果仍待核实。"
        for (step_id, _), status in effects.items():
            if status == "unknown" or (status == "applied" and step_id in results):
                return unresolved
        return ""

    def get_context_binding(
        self,
        mission_id: str,
        *,
        plan_version: int,
        purpose: str,
        step_id: str = "",
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM mission_context_bindings
                WHERE mission_id=? AND plan_version=? AND step_id=? AND purpose=?
                """,
                (mission_id, int(plan_version), step_id or "", purpose),
            ).fetchone()
            return self._serialize_context_binding(row) if row else None

    def bind_context_pack(
        self,
        mission_id: str,
        *,
        plan_version: int,
        purpose: str,
        agent_id: str,
        pack: Optional[dict[str, Any]] = None,
        step_id: str = "",
        query: str = "",
        error: str = "",
        actor: str = "command-center",
    ) -> dict[str, Any]:
        pack = pack or {}
        items = list(pack.get("items") or [])
        citations = list(pack.get("citations") or [])
        source_types = sorted(
            {
                str(item.get("item_type") or "")
                for item in items
                if str(item.get("item_type") or "").strip()
            }
        )
        status = str(pack.get("status") or ("degraded" if error else "empty"))
        now = _iso()
        with self.connect(immediate=True) as conn:
            mission = self._require_mission(conn, mission_id)
            if step_id:
                step = conn.execute(
                    "SELECT mission_id, plan_version FROM mission_steps WHERE id=?",
                    (step_id,),
                ).fetchone()
                if (
                    not step
                    or step["mission_id"] != mission_id
                    or int(step["plan_version"]) != int(plan_version)
                ):
                    raise CommandCenterError(
                        f"step {step_id} does not belong to mission plan V{plan_version}"
                    )
            existing = conn.execute(
                """
                SELECT * FROM mission_context_bindings
                WHERE mission_id=? AND plan_version=? AND step_id=? AND purpose=?
                """,
                (mission_id, int(plan_version), step_id or "", purpose),
            ).fetchone()
            binding_id = existing["id"] if existing else f"ctxbind-{uuid.uuid4().hex[:12]}"
            created_at = existing["created_at"] if existing else now
            conn.execute(
                """
                INSERT INTO mission_context_bindings
                (id, mission_id, plan_version, step_id, purpose, agent_id,
                 context_pack_id, context_pack_version, status, query, summary,
                 item_count, citation_count, source_types_json, citations_json,
                 retrieval_health_json, error, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(mission_id, plan_version, step_id, purpose)
                DO UPDATE SET
                    agent_id=excluded.agent_id,
                    context_pack_id=excluded.context_pack_id,
                    context_pack_version=excluded.context_pack_version,
                    status=excluded.status,
                    query=excluded.query,
                    summary=excluded.summary,
                    item_count=excluded.item_count,
                    citation_count=excluded.citation_count,
                    source_types_json=excluded.source_types_json,
                    citations_json=excluded.citations_json,
                    retrieval_health_json=excluded.retrieval_health_json,
                    error=excluded.error,
                    updated_at=excluded.updated_at
                """,
                (
                    binding_id,
                    mission_id,
                    int(plan_version),
                    step_id or "",
                    purpose,
                    agent_id or "optimus",
                    pack.get("id") or None,
                    int(pack.get("version") or 0),
                    status,
                    str(pack.get("query") or query or ""),
                    str(pack.get("summary") or ""),
                    len(items),
                    len(citations),
                    _json(source_types),
                    _json(citations[:50]),
                    _json(pack.get("retrieval_health") or {}),
                    str(error or "")[:4000] or None,
                    created_at,
                    now,
                ),
            )
            changed = (
                not existing
                or existing["context_pack_id"] != (pack.get("id") or None)
                or existing["status"] != status
                or (existing["error"] or "") != str(error or "")[:4000]
            )
            if changed:
                self._add_event(
                    conn,
                    mission_id,
                    (
                        "context_pack_bound"
                        if status in {"ready", "empty"}
                        else "context_retrieval_degraded"
                    ),
                    mission["status"],
                    mission["status"],
                    actor,
                    (
                        f"Bound {purpose} context {pack.get('id')} to plan V{plan_version}"
                        if pack.get("id")
                        else f"{purpose} context retrieval degraded: {error[:500]}"
                    ),
                    {
                        "plan_version": int(plan_version),
                        "step_id": step_id or None,
                        "purpose": purpose,
                        "agent_id": agent_id or "optimus",
                        "context_pack_id": pack.get("id"),
                        "context_pack_version": int(pack.get("version") or 0),
                        "status": status,
                        "item_count": len(items),
                        "citation_count": len(citations),
                        "source_types": source_types,
                    },
                )
            row = conn.execute(
                "SELECT * FROM mission_context_bindings WHERE id=?",
                (binding_id,),
            ).fetchone()
            return self._serialize_context_binding(row)

    def activate_approved_missions(self) -> int:
        with self.connect(immediate=True) as conn:
            rows = conn.execute(
                """
                SELECT * FROM orchestration_missions
                WHERE status='dispatching' AND approval_status='approved'
                  AND NOT EXISTS (
                      SELECT 1 FROM workflow_runs wr
                      WHERE wr.mission_id=orchestration_missions.id
                        AND wr.plan_version=orchestration_missions.plan_version
                        AND wr.runtime='langgraph'
                        AND wr.status!='ready'
                  )
                ORDER BY updated_at
                """
            ).fetchall()
            for mission in rows:
                conn.execute(
                    """
                    UPDATE mission_steps SET status='ready', updated_at=?
                    WHERE mission_id=? AND plan_version=? AND status='draft'
                    """,
                    (_iso(), mission["id"], mission["plan_version"]),
                )
                self._transition(
                    conn,
                    mission,
                    "running",
                    actor="command-center",
                    detail="Approved plan entered execution",
                )
            activated = len(rows)
            # 为每个激活的 mission 写入派发通知
            for mission in rows:
                self._queue_dispatch_notification(conn, mission)
            return activated

    def complete_mission(
        self,
        mission_id: str,
        *,
        summary: str,
        success: bool,
        actor: str = "optimus",
        memory_handoff: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        with self.connect(immediate=True) as conn:
            mission = self._require_mission(conn, mission_id)
            # Mission completion is a terminal, idempotent operation.  A
            # recovered evaluator may replay the completion command after it
            # has lost the acknowledgement; returning the persisted result
            # avoids duplicate completion events and final-delivery outbox
            # records.
            if mission["status"] == "completed":
                return self._serialize_mission(conn, mission)
            delivery_gate = self._evaluate_delivery_gate(
                conn,
                mission,
                actor=actor,
            )
            if success and delivery_gate["enforced"] and not delivery_gate["accepted"]:
                success = False
                summary = (
                    "交付证据门禁未通过："
                    + "；".join(delivery_gate["blockers"])
                    + "\n"
                    + summary
                )[:4000]
            next_status = "completed" if success else "waiting_feedback"
            conn.execute(
                """
                UPDATE orchestration_missions
                SET status=?, last_error=?, lease_owner=NULL, lease_expires_at=NULL,
                    completed_at=?, updated_at=?
                WHERE id=?
                """,
                (
                    next_status,
                    None if success else summary[:4000],
                    _iso() if success else None,
                    _iso(),
                    mission_id,
                ),
            )
            self._add_event(
                conn,
                mission_id,
                "mission_completed" if success else "evaluation_failed",
                mission["status"],
                next_status,
                actor,
                summary,
                {},
            )
            updated = self._require_mission(conn, mission_id)
            if memory_handoff is not None:
                candidates=memory_handoff.get('candidates') if isinstance(memory_handoff,dict) else None
                valid_shape=isinstance(candidates,list) and all(isinstance(item,dict) for item in candidates[:8])
                user_id=str(_loads(mission['context_json'],{}).get('profile_user_id') or '')
                candidates=candidates[:8] if valid_shape and success and user_id else []
                reason=str(memory_handoff.get('reason') or 'no_reusable_memory') if isinstance(memory_handoff,dict) else 'malformed_extraction_decision'
                if not success:reason='delivery_not_accepted'
                elif not user_id:reason='profile_owner_unbound'
                elif not valid_shape:reason='malformed_extraction_decision'
                key=f"memory-handoff:{mission_id}:plan:{mission['plan_version']}"
                event='memory_handoff_decided' if success else 'memory_handoff_attempt_decided'
                if not success:key+=':attempt:'+uuid.uuid4().hex
                self._add_event(conn,mission_id,event,mission['status'],next_status,actor,
                    '提炼决定已持久化，独立于候选队列可用性',
                    {'schema_version':'memory-handoff.v1','handoff_key':key,'mission_id':mission_id,
                     'plan_version':int(mission['plan_version']),'project_id':str(mission['project_id'] or ''),'user_id':user_id,
                     'proposed_by':actor,'candidates':candidates,'status':'pending' if candidates else 'skipped',
                     'reason':reason[:500],'diagnostics':list(memory_handoff.get('diagnostics') or [])[:8] if isinstance(memory_handoff,dict) else []},event_key=key)
            self._queue_notification(
                conn,
                mission=updated,
                text=(
                    f"任务 {mission_id} 已完成。\n{summary}"
                    if success
                    else f"任务 {mission_id} 需要您的反馈。\n{summary}"
                ),
                event_key=f"result:{mission_id}:{updated['updated_at']}",
            )
            self._sync_mission_ledger_safe(conn, mission_id)
            return self._serialize_mission(conn, updated)

    def _decide_approval(
        self,
        conn: sqlite3.Connection,
        mission: sqlite3.Row,
        *,
        decision: str,
        decided_by: str,
        comment: str,
    ) -> sqlite3.Row:
        if mission["status"] != "awaiting_approval":
            raise InvalidMissionTransition(
                f"mission {mission['id']} is not awaiting approval"
            )
        if decision not in {"approved", "rejected"}:
            raise CommandCenterError(f"invalid approval decision: {decision}")
        remote = _loads(mission["context_json"], {}).get("remote_probe")
        next_status = "dispatching" if decision == "approved" else "planning"
        conn.execute(
            """
            UPDATE mission_approvals
            SET decision=?, decided_at=?, decided_by=?, comment=?
            WHERE mission_id=? AND plan_version=?
            """,
            (
                decision,
                _iso(),
                decided_by,
                comment,
                mission["id"],
                mission["plan_version"],
            ),
        )
        conn.execute(
            """
            UPDATE mission_plan_versions SET status=?
            WHERE mission_id=? AND version=?
            """,
            (decision, mission["id"], mission["plan_version"]),
        )
        if decision == "rejected" and remote:
            return self._cancel_mission(conn, mission, actor=decided_by, comment=comment or "已驳回只读检查")
        if decision == "approved":
            approval_payload = {
                "decision": "approved",
                "decided_by": decided_by,
                "comment": comment,
                "decided_at": _iso(),
            }
            conn.execute(
                """
                UPDATE workflow_runs
                SET resume_payload_json=?,
                    status=CASE
                        WHEN runtime='langgraph' AND status='awaiting_approval'
                            THEN 'resume_pending'
                        ELSE status
                    END,
                    next_attempt_at=?, updated_at=?
                WHERE mission_id=? AND plan_version=?
                """,
                (
                    _json(approval_payload),
                    _iso(),
                    _iso(),
                    mission["id"],
                    mission["plan_version"],
                ),
            )
        else:
            conn.execute(
                """
                UPDATE workflow_runs
                SET status='cancelled', lease_owner=NULL, lease_token=NULL,
                    lease_expires_at=NULL, updated_at=?, completed_at=?
                WHERE mission_id=? AND plan_version=?
                """,
                (_iso(), _iso(), mission["id"], mission["plan_version"]),
            )
        conn.execute(
            """
            UPDATE orchestration_missions
            SET status=?, approval_status=?, lease_owner=NULL, lease_expires_at=NULL,
                updated_at=?
            WHERE id=?
            """,
            (next_status, decision, _iso(), mission["id"]),
        )
        self._add_event(
            conn,
            mission["id"],
            f"plan_{decision}",
            "awaiting_approval",
            next_status,
            decided_by,
            comment or decision,
            {"version": mission["plan_version"]},
        )
        updated = self._require_mission(conn, mission["id"])
        workflow = conn.execute(
            """
            SELECT runtime FROM workflow_runs
            WHERE mission_id=? AND plan_version=?
            """,
            (mission["id"], mission["plan_version"]),
        ).fetchone()
        approved_text = (
            f"任务 {mission['id']} 的计划已批准，"
            + (
                "正在从持久化审批点恢复并准备调度。"
                if workflow and workflow["runtime"] == "langgraph"
                else "开始调度智能体执行。"
            )
        )
        self._queue_notification(
            conn,
            mission=updated,
            text=(
                approved_text
                if decision == "approved"
                else f"任务 {mission['id']} 的计划已驳回，擎天柱将根据意见重新规划。"
            ),
            event_key=f"approval:{mission['id']}:{mission['plan_version']}:{decision}",
        )
        self._sync_mission_ledger_safe(conn, mission["id"])
        return updated

    def _cancel_mission(
        self,
        conn: sqlite3.Connection,
        mission: sqlite3.Row,
        *,
        actor: str,
        comment: str,
    ) -> sqlite3.Row:
        if mission["status"] in TERMINAL_MISSION_STATES:
            return mission
        conn.execute(
            """
            UPDATE orchestration_missions
            SET status='cancelled',
                approval_status=CASE
                    WHEN approval_status='pending' THEN 'cancelled'
                    ELSE approval_status
                END,
                lease_owner=NULL, lease_expires_at=NULL, updated_at=?
            WHERE id=?
            """,
            (_iso(), mission["id"]),
        )
        if _loads(mission["context_json"], {}).get("remote_probe"):
            from services.cluster_journal import interrupt
            interrupt(self, conn, mission["id"], cancelled=True)
        conn.execute(
            """
            UPDATE mission_approvals
            SET decision='cancelled', decided_at=?, decided_by=?, comment=?
            WHERE mission_id=? AND decision='pending'
            """,
            (_iso(), actor, comment or "Mission cancelled", mission["id"]),
        )
        conn.execute(
            """
            UPDATE mission_plan_versions
            SET status='cancelled'
            WHERE mission_id=? AND status='pending'
            """,
            (mission["id"],),
        )
        conn.execute(
            """
            UPDATE mission_steps SET status='cancelled', lease_owner=NULL,
                lease_token=NULL, lease_expires_at=NULL, completed_at=?, updated_at=?
            WHERE mission_id=? AND status NOT IN ('completed', 'failed', 'cancelled')
            """,
            (_iso(), _iso(), mission["id"]),
        )
        conn.execute(
            """
            UPDATE mission_step_approvals
            SET status='cancelled', decided_at=COALESCE(decided_at, ?),
                decided_by=COALESCE(decided_by, ?),
                comment=COALESCE(comment, ?)
            WHERE mission_id=? AND status IN ('pending', 'approved')
            """,
            (_iso(), actor, comment or "Mission cancelled", mission["id"]),
        )
        conn.execute(
            """
            UPDATE mission_compensations
            SET status='cancelled', lease_owner=NULL, lease_token=NULL,
                lease_expires_at=NULL, completed_at=?, updated_at=?
            WHERE mission_id=?
              AND status NOT IN ('completed', 'failed', 'rejected', 'cancelled')
            """,
            (_iso(), _iso(), mission["id"]),
        )
        conn.execute(
            """
            UPDATE workflow_runs
            SET status='cancelled', lease_owner=NULL, lease_token=NULL,
                lease_expires_at=NULL, updated_at=?, completed_at=?
            WHERE mission_id=? AND status NOT IN ('ready', 'failed', 'cancelled')
            """,
            (_iso(), _iso(), mission["id"]),
        )
        self._add_event(
            conn,
            mission["id"],
            "mission_cancelled",
            mission["status"],
            "cancelled",
            actor,
            comment or "Mission cancelled",
            {},
        )
        updated = self._require_mission(conn, mission["id"])
        self._queue_notification(
            conn,
            mission=updated,
            text=f"任务 {mission['id']} 已取消。",
            event_key=f"cancelled:{mission['id']}",
        )
        self._sync_mission_ledger_safe(conn, mission["id"])
        return updated

    def _resolve_related_mission(
        self,
        conn: sqlite3.Connection,
        *,
        conversation_id: str,
        content: str,
        reply_to_external_message_id: str,
    ) -> sqlite3.Row | None:
        match = MISSION_ID_PATTERN.search(content)
        if match:
            row = conn.execute(
                """
                SELECT * FROM orchestration_missions
                WHERE id=? AND conversation_id=?
                """,
                (match.group(1).lower(), conversation_id),
            ).fetchone()
            if row:
                return row
        if reply_to_external_message_id:
            row = conn.execute(
                """
                SELECT m.* FROM orchestration_missions m
                JOIN command_messages cm ON cm.mission_id=m.id
                WHERE cm.conversation_id=? AND cm.external_message_id=?
                ORDER BY cm.created_at DESC LIMIT 1
                """,
                (conversation_id, reply_to_external_message_id),
            ).fetchone()
            if row:
                return row
        if APPROVE_PATTERN.search(content) or REJECT_PATTERN.search(content) or CANCEL_PATTERN.search(content):
            return conn.execute(
                """
                SELECT * FROM orchestration_missions
                WHERE conversation_id=? AND status NOT IN ('completed','failed','cancelled')
                ORDER BY created_at DESC LIMIT 1
                """,
                (conversation_id,),
            ).fetchone()
        return None

    def _transition(
        self,
        conn: sqlite3.Connection,
        mission: sqlite3.Row,
        next_status: str,
        *,
        actor: str,
        detail: str,
    ) -> sqlite3.Row:
        previous = mission["status"]
        if next_status != previous and next_status not in MISSION_TRANSITIONS.get(previous, set()):
            raise InvalidMissionTransition(f"invalid mission transition: {previous} -> {next_status}")
        conn.execute(
            """
            UPDATE orchestration_missions
            SET status=?, lease_owner=NULL, lease_expires_at=NULL, updated_at=?
            WHERE id=?
            """,
            (next_status, _iso(), mission["id"]),
        )
        self._add_event(
            conn,
            mission["id"],
            "state_changed",
            previous,
            next_status,
            actor,
            detail,
            {},
        )
        self._sync_mission_ledger_safe(conn, mission["id"])
        return self._require_mission(conn, mission["id"])

    @staticmethod
    def _require_mission(conn: sqlite3.Connection, mission_id: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM orchestration_missions WHERE id=?",
            (mission_id,),
        ).fetchone()
        if not row:
            raise MissionNotFound(mission_id)
        return row

