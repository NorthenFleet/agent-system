"""Step approval policy for the command-center package."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import uuid
from datetime import timedelta
from typing import Any

from services import deterministic_executor_service as deterministic
from services import mission_code_workspace_service as code_workspace
from services.command_center.common import (
    _iso,
    _json,
    _now,
)
from services.command_center.errors import (
    CommandCenterError,
    InvalidMissionTransition,
    MissionNotFound,
)


class StepApprovalMixin:
    def list_step_approvals(
        self,
        mission_id: str,
        *,
        owner_user_id: str = "",
    ) -> dict[str, Any]:
        with self.connect() as conn:
            mission = self._require_mission(conn, mission_id)
            if owner_user_id and str(mission["owner_user_id"] or "") != str(owner_user_id):
                raise MissionNotFound(mission_id)
            mission_run = self._ensure_mission_run(conn, mission_id)
            rows = conn.execute(
                """
                SELECT * FROM mission_step_approvals
                WHERE mission_id=? AND plan_version=?
                ORDER BY step_id, request_version DESC
                """,
                (mission_id, mission["plan_version"]),
            ).fetchall()
            approvals = [self._serialize_step_approval(row) for row in rows]
            current: dict[str, dict[str, Any]] = {}
            for approval in approvals:
                current.setdefault(approval["step_id"], approval)
            return {
                "mission_id": mission_id,
                "mission_run_id": mission_run["id"],
                "correlation_id": mission_run["correlation_id"],
                "plan_version": int(mission["plan_version"]),
                "policy": self.step_approval_policy(),
                "current": list(current.values()),
                "history": approvals,
            }

    def decide_step_approval(
        self,
        mission_id: str,
        step_id: str,
        *,
        approval_id: str,
        contract_hash: str,
        decision: str,
        decided_by: str,
        comment: str = "",
    ) -> dict[str, Any]:
        if decision not in {"approved", "rejected"}:
            raise CommandCenterError(f"invalid step approval decision: {decision}")
        if decision == "rejected" and not str(comment or "").strip():
            raise CommandCenterError("rejecting a high-risk step requires a comment")
        with self.connect(immediate=True) as conn:
            suffix = " FOR UPDATE" if self.repository.backend == "postgresql" else ""
            conn.execute("SELECT id FROM orchestration_missions WHERE id=?" + suffix, (mission_id,)).fetchone()
            mission = self._require_mission(conn, mission_id)
            if mission["status"] != "running":
                raise InvalidMissionTransition(
                    f"mission {mission_id} is not running"
                )
            step_row = conn.execute(
                """
                SELECT * FROM mission_steps
                WHERE id=? AND mission_id=? AND plan_version=?
                """ + suffix,
                (step_id, mission_id, mission["plan_version"]),
            ).fetchone()
            if not step_row:
                raise CommandCenterError(f"step not found in current plan: {step_id}")
            if step_row["status"] != "awaiting_approval":
                raise InvalidMissionTransition(
                    f"step {step_id} is not awaiting approval"
                )
            approval = conn.execute(
                """
                SELECT * FROM mission_step_approvals
                WHERE step_id=? ORDER BY request_version DESC LIMIT 1
                """,
                (step_id,),
            ).fetchone()
            if not approval or approval["id"] != str(approval_id or ""):
                raise InvalidMissionTransition("step approval request is stale")
            if approval["status"] != "pending":
                raise InvalidMissionTransition(
                    f"step approval is already {approval['status']}"
                )
            if approval["expires_at"] <= _iso():
                conn.execute(
                    "UPDATE mission_step_approvals SET status='expired' WHERE id=?",
                    (approval["id"],),
                )
                raise InvalidMissionTransition("step approval request has expired")
            step = self._serialize_step(step_row)
            self._attach_plan_step_contract(conn, step)
            actual_hash = self._step_contract_hash(step)
            if (
                not contract_hash
                or contract_hash != approval["contract_hash"]
                or actual_hash != approval["contract_hash"]
            ):
                conn.execute(
                    "UPDATE mission_step_approvals SET status='cancelled' WHERE id=?",
                    (approval["id"],),
                )
                raise InvalidMissionTransition(
                    "step contract changed; request a new approval"
                )
            decided_at = _iso()
            expires_at = approval["expires_at"]
            if decision == "approved":
                expires_at = _iso(
                    _now()
                    + timedelta(
                        seconds=self.step_approval_policy()["approval_ttl_seconds"]
                    )
                )
            decision_update = conn.execute(
                """
                UPDATE mission_step_approvals
                SET status=?, decided_at=?, decided_by=?, comment=?, expires_at=?
                WHERE id=? AND status='pending' AND consumed_at IS NULL
                  AND contract_hash=? AND expires_at>?
                """,
                (
                    decision,
                    decided_at,
                    decided_by,
                    str(comment or "")[:4000],
                    expires_at,
                    approval["id"],
                    actual_hash,
                    decided_at,
                ),
            )
            if decision_update.rowcount != 1:
                raise InvalidMissionTransition("step approval decision lost concurrent race")
            if decision == "approved":
                conn.execute(
                    "UPDATE mission_steps SET status='ready', updated_at=? WHERE id=?",
                    (_iso(), step_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE mission_steps
                    SET status='failed', result_json=?, completed_at=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        _json(
                            {
                                "success": False,
                                "error": "high-risk step rejected",
                                "approval_id": approval["id"],
                                "comment": comment,
                            }
                        ),
                        _iso(),
                        _iso(),
                        step_id,
                    ),
                )
                conn.execute(
                    """
                    UPDATE orchestration_missions
                    SET status='waiting_feedback', last_error=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        f"高风险步骤“{step['title']}”审批被拒绝：{comment}"[:4000],
                        _iso(),
                        mission_id,
                    ),
                )
            self._add_event(
                conn,
                mission_id,
                f"step_approval_{decision}",
                "running",
                "running" if decision == "approved" else "waiting_feedback",
                decided_by,
                comment or decision,
                {
                    "step_id": step_id,
                    "approval_id": approval["id"],
                    "contract_hash": actual_hash,
                    "expires_at": expires_at,
                },
            )
            updated_mission = self._require_mission(conn, mission_id)
            self._queue_notification(
                conn,
                mission=updated_mission,
                text=(
                    f"高风险步骤“{step['title']}”已获得独立授权，将在授权有效期内执行。"
                    if decision == "approved"
                    else f"高风险步骤“{step['title']}”已拒绝，任务等待调整。"
                ),
                event_key=f"step-approval:{approval['id']}:{decision}",
            )
            self._sync_mission_ledger_safe(conn, mission_id)
            updated = conn.execute(
                "SELECT * FROM mission_step_approvals WHERE id=?",
                (approval["id"],),
            ).fetchone()
            return {
                "success": True,
                "approval": self._serialize_step_approval(updated),
                "mission": self._serialize_mission(conn, updated_mission),
            }

    @staticmethod
    def step_approval_policy() -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "required_for": ["approval_required=true", "risk_class=L3"],
            "binding": "mission_id + plan_version + step_id + contract_hash",
            "single_use": True,
            "approval_ttl_seconds": max(
                60, int(os.getenv("COMMAND_CENTER_STEP_APPROVAL_TTL", "1800"))
            ),
            "request_ttl_seconds": max(
                300,
                int(os.getenv("COMMAND_CENTER_STEP_APPROVAL_REQUEST_TTL", "86400")),
            ),
            "retry_policy": "a consumed approval is never reused after an interrupted execution",
        }

    @staticmethod
    def _step_contract_hash(step: dict[str, Any]) -> str:
        protected = {
            "mission_id": step.get("mission_id"),
            "plan_version": int(step.get("plan_version") or 0),
            "step_id": step.get("id"),
            "order_index": int(step.get("order_index") or 0),
            "title": step.get("title") or "",
            "description": step.get("description") or "",
            "objective": step.get("objective") or "",
            "agent_id": step.get("agent_id") or "",
            "task_type": step.get("task_type") or "",
            "input": step.get("input") or {},
            "risk_class": step.get("risk_class") or "",
            "approval_required": bool(step.get("approval_required")),
            "side_effect": bool(step.get("side_effect")),
            "resources": step.get("resources") or [],
            "idempotency_key": step.get("idempotency_key") or "",
            "rollback_plan": step.get("rollback_plan") or "",
            "compensation": step.get("compensation") or {},
        }
        # Preserve historical generic hashes; cluster grants also bind the
        # concrete executor/catalog, and cannot be redirected to OpenClaw.
        if step.get("task_type") == "cluster_operation" or step.get("executor") in {"cluster-readonly-v1", deterministic.EXECUTOR, code_workspace.EXECUTOR}:
            protected["executor"] = step.get("executor") or ""
            protected["operation_catalog"] = "deterministic.v1" if step.get("executor") == deterministic.EXECUTOR else "isolated-code.v1" if step.get("executor") == code_workspace.EXECUTOR else "cluster-operation.v1"
            for field in ("max_attempts", "timeout_seconds", "required_tools", "output_contract",
                          "evidence_required", "acceptance_criteria"):
                protected[field] = step.get(field)
        canonical = json.dumps(
            protected,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _request_step_approval(
        self,
        conn: sqlite3.Connection,
        mission: sqlite3.Row,
        step: dict[str, Any],
        *,
        reason: str,
    ) -> sqlite3.Row:
        current = conn.execute(
            """
            SELECT * FROM mission_step_approvals
            WHERE step_id=? ORDER BY request_version DESC LIMIT 1
            """,
            (step["id"],),
        ).fetchone()
        contract_hash = self._step_contract_hash(step)
        if (
            current
            and current["status"] == "pending"
            and current["contract_hash"] == contract_hash
            and current["expires_at"] > _iso()
        ):
            conn.execute(
                "UPDATE mission_steps SET status='awaiting_approval', updated_at=? WHERE id=?",
                (_iso(), step["id"]),
            )
            return current

        request_version = int(current["request_version"] or 0) + 1 if current else 1
        approval_id = f"step-approval-{uuid.uuid4().hex[:12]}"
        request_ttl = self.step_approval_policy()["request_ttl_seconds"]
        action_summary = str(
            step.get("objective") or step.get("description") or step.get("title") or ""
        )[:1000]
        conn.execute(
            """
            INSERT INTO mission_step_approvals
            (id, mission_id, plan_version, step_id, request_version, risk_class,
             action_summary, contract_hash, status, requested_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
            """,
            (
                approval_id,
                mission["id"],
                mission["plan_version"],
                step["id"],
                request_version,
                str(step.get("risk_class") or "L3"),
                action_summary,
                contract_hash,
                _iso(),
                _iso(_now() + timedelta(seconds=request_ttl)),
            ),
        )
        conn.execute(
            "UPDATE mission_steps SET status='awaiting_approval', updated_at=? WHERE id=?",
            (_iso(), step["id"]),
        )
        self._add_event(
            conn,
            mission["id"],
            "step_approval_requested",
            mission["status"],
            mission["status"],
            "command-center",
            f"步骤“{step['title']}”等待独立审批",
            {
                "step_id": step["id"],
                "approval_id": approval_id,
                "request_version": request_version,
                "risk_class": step.get("risk_class"),
                "contract_hash": contract_hash,
                "reason": reason,
                "rollback_plan": step.get("rollback_plan") or "",
            },
        )
        self._queue_notification(
            conn,
            mission=mission,
            text=(
                f"任务 {mission['id']} 的高风险步骤等待独立审批：\n"
                f"步骤：{step['title']}\n"
                f"风险：{step.get('risk_class') or 'L3'}\n"
                f"动作：{action_summary}\n"
                f"回滚：{step.get('rollback_plan') or '未提供'}\n"
                f"审批编号：{approval_id}"
            ),
            event_key=f"step-approval-request:{approval_id}",
        )
        return conn.execute(
            "SELECT * FROM mission_step_approvals WHERE id=?",
            (approval_id,),
        ).fetchone()

    def _authorize_step_execution(
        self,
        conn: sqlite3.Connection,
        mission: sqlite3.Row,
        step: dict[str, Any],
    ) -> tuple[bool, str]:
        if not bool(step.get("approval_required")):
            return True, ""
        contract_hash = self._step_contract_hash(step)
        approval = conn.execute(
            """
            SELECT * FROM mission_step_approvals
            WHERE step_id=? ORDER BY request_version DESC LIMIT 1
            """,
            (step["id"],),
        ).fetchone()
        if approval:
            valid = (
                approval["status"] == "approved"
                and not approval["consumed_at"]
                and approval["contract_hash"] == contract_hash
                and approval["expires_at"] > _iso()
            )
            if valid:
                return True, str(approval["id"])
            if approval["status"] in {"pending", "approved"}:
                next_status = (
                    "expired"
                    if approval["expires_at"] <= _iso()
                    else "cancelled"
                )
                conn.execute(
                    "UPDATE mission_step_approvals SET status=? WHERE id=?",
                    (next_status, approval["id"]),
                )
        reason = (
            "retry_after_interrupted_execution"
            if approval and approval["consumed_at"]
            else "contract_changed"
            if approval and approval["contract_hash"] != contract_hash
            else "approval_required"
        )
        self._request_step_approval(conn, mission, step, reason=reason)
        return False, ""

    def expire_step_approvals(self) -> int:
        """Rotate stale requests/authorizations without ever making a step runnable."""

        now = _iso()
        rotated = 0
        with self.connect(immediate=True) as conn:
            rows = conn.execute(
                """
                SELECT approvals.*, steps.status AS step_status
                FROM mission_step_approvals approvals
                JOIN mission_steps steps ON steps.id=approvals.step_id
                JOIN orchestration_missions missions ON missions.id=approvals.mission_id
                WHERE approvals.status IN ('pending', 'approved')
                  AND approvals.expires_at <= ?
                  AND approvals.plan_version=missions.plan_version
                  AND missions.status='running'
                  AND steps.status IN ('ready', 'awaiting_approval')
                ORDER BY approvals.requested_at
                """,
                (now,),
            ).fetchall()
            for approval in rows:
                # Serialize expiry with decisions/claims on the same step;
                # re-read after locking instead of overwriting a consumed grant.
                suffix = " FOR UPDATE" if self.repository.backend == "postgresql" else ""
                conn.execute("SELECT id FROM orchestration_missions WHERE id=?" + suffix,
                             (approval["mission_id"],)).fetchone()
                mission = self._require_mission(conn, approval["mission_id"])
                if mission["status"] != "running" or mission["plan_version"] != approval["plan_version"]:
                    continue
                step_row = conn.execute(
                    "SELECT * FROM mission_steps WHERE id=?" + suffix, (approval["step_id"],)
                ).fetchone()
                if not step_row or step_row["status"] not in {"ready", "awaiting_approval"}:
                    continue
                latest = conn.execute(
                    """
                    SELECT id FROM mission_step_approvals
                    WHERE step_id=? ORDER BY request_version DESC LIMIT 1
                    """,
                    (approval["step_id"],),
                ).fetchone()
                if not latest or latest["id"] != approval["id"]:
                    continue
                expired = conn.execute(
                    "UPDATE mission_step_approvals SET status='expired' WHERE id=? "
                    "AND status IN ('pending', 'approved') AND consumed_at IS NULL AND expires_at<=?",
                    (approval["id"], now),
                )
                if expired.rowcount != 1:
                    continue
                step = self._serialize_step(step_row)
                self._attach_plan_step_contract(conn, step)
                self._request_step_approval(
                    conn,
                    mission,
                    step,
                    reason="approval_expired",
                )
                rotated += 1
        return rotated

