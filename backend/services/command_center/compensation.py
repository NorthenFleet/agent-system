"""Compensation flows for the command-center package."""

from __future__ import annotations

import hashlib
import os
import uuid
from datetime import timedelta
from typing import Any

from services.compensation_service import compensation_service
from services.command_center.common import (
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


class CompensationMixin:
    def list_compensations(
        self,
        mission_id: str,
        *,
        owner_user_id: str = "",
    ) -> dict[str, Any]:
        with self.connect() as conn:
            mission = self._require_mission(conn, mission_id)
            if owner_user_id and str(mission["owner_user_id"] or "") != str(owner_user_id):
                raise MissionNotFound(mission_id)
            effects = conn.execute(
                """
                SELECT * FROM mission_effects
                WHERE mission_id=? AND plan_version=? ORDER BY reported_at, id
                """,
                (mission_id, mission["plan_version"]),
            ).fetchall()
            compensations = conn.execute(
                """
                SELECT * FROM mission_compensations
                WHERE mission_id=? AND plan_version=? ORDER BY requested_at, id
                """,
                (mission_id, mission["plan_version"]),
            ).fetchall()
            return {
                "mission_id": mission_id,
                "plan_version": int(mission["plan_version"]),
                "policy": compensation_service.catalog()["policy"],
                "effects": [self._serialize_effect(row) for row in effects],
                "compensations": [
                    self._serialize_compensation(row) for row in compensations
                ],
            }

    def propose_compensation_recovery(
        self, compensation_id: str, *, expected_mission_id: str,
        contract_hash: str, instructions: str, actor: str,
    ) -> dict[str, Any]:
        """Replace a failed verification contract with an unapproved recovery contract."""
        instructions = str(instructions or "").strip()
        if not instructions or len(instructions) > 4000:
            raise CommandCenterError("recovery instructions must contain 1 to 4000 characters")
        with self.connect(immediate=True) as conn:
            suffix = " FOR UPDATE" if self.repository.backend == "postgresql" else ""
            row = conn.execute("SELECT * FROM mission_compensations WHERE id=?" + suffix,
                               (compensation_id,)).fetchone()
            if not row or row["mission_id"] != expected_mission_id:
                raise CommandCenterError("compensation does not belong to mission")
            mission = self._require_mission(conn, expected_mission_id)
            if mission["status"] not in {"running", "waiting_feedback"} or row["plan_version"] != mission["plan_version"]:
                raise InvalidMissionTransition("recovery belongs to an inactive mission or stale plan")
            if row["status"] != "failed" or row["compensation_type"] != "verify_effect":
                raise InvalidMissionTransition("only a failed read-only verification can propose recovery")
            if not contract_hash or row["contract_hash"] != contract_hash:
                raise InvalidMissionTransition("compensation contract hash mismatch")
            verification = _loads(row["result_json"], {})
            if not verification.get("receipt_ref") or not verification.get("evidence_refs"):
                raise InvalidMissionTransition("recovery requires recorded verification evidence")
            contract = {
                "type": "manual_recovery", "resource": row["resource"],
                "instructions": instructions, "previous_contract_hash": contract_hash,
                "verification": verification,
            }
            new_hash = hashlib.sha256(_json(contract).encode("utf-8")).hexdigest()
            changed = conn.execute(
                """UPDATE mission_compensations
                SET compensation_type='manual_recovery', instructions=?, contract_hash=?,
                    idempotency_key=?, status='pending_approval', approved_at=NULL,
                    approved_by=NULL, approval_comment=NULL, authorization_expires_at=NULL,
                    lease_owner=NULL, lease_token=NULL, lease_expires_at=NULL,
                    started_at=NULL, completed_at=NULL, last_error=NULL, updated_at=?
                WHERE id=? AND status='failed' AND contract_hash=?""",
                (instructions, new_hash, f"recovery:{compensation_id}:{new_hash[:20]}",
                 _iso(), compensation_id, contract_hash),
            )
            if changed.rowcount != 1:
                raise InvalidMissionTransition("recovery contract changed concurrently")
            self._add_event(conn, expected_mission_id, "recovery_plan_proposed",
                mission["status"], mission["status"], actor,
                "新的恢复方案已提交，需单独审批；原核实记录保留。",
                {"compensation_id": compensation_id,
                 "previous": self._serialize_compensation(row), "contract": contract,
                 "contract_hash": new_hash})
            self._sync_mission_ledger_safe(conn, expected_mission_id)
            updated = conn.execute("SELECT * FROM mission_compensations WHERE id=?", (compensation_id,)).fetchone()
            return {"success": True, "compensation": self._serialize_compensation(updated),
                    "mission": self._serialize_mission(conn, mission)}

    def decide_compensation(
        self,
        compensation_id: str,
        *,
        expected_mission_id: str = "",
        contract_hash: str,
        decision: str,
        decided_by: str,
        comment: str = "",
    ) -> dict[str, Any]:
        if decision not in {"approved", "rejected"}:
            raise CommandCenterError(f"invalid compensation decision: {decision}")
        if decision == "rejected" and not str(comment or "").strip():
            raise CommandCenterError("rejecting compensation requires a comment")
        with self.connect(immediate=True) as conn:
            suffix = " FOR UPDATE" if self.repository.backend == "postgresql" else ""
            row = conn.execute(
                "SELECT * FROM mission_compensations WHERE id=?" + suffix,
                (compensation_id,),
            ).fetchone()
            if not row:
                raise CommandCenterError(f"compensation not found: {compensation_id}")
            if expected_mission_id and row["mission_id"] != expected_mission_id:
                raise CommandCenterError(
                    f"compensation {compensation_id} does not belong to mission {expected_mission_id}"
                )
            mission = self._require_mission(conn, row["mission_id"])
            if mission["status"] not in {"running", "waiting_feedback"}:
                raise InvalidMissionTransition(
                    f"mission {mission['id']} cannot decide compensation while {mission['status']}"
                )
            if row["plan_version"] != mission["plan_version"]:
                raise InvalidMissionTransition("compensation belongs to a stale plan")
            if row["status"] not in {"pending_approval", "failed"}:
                raise InvalidMissionTransition(
                    f"compensation is already {row['status']}"
                )
            if not contract_hash or contract_hash != row["contract_hash"]:
                raise InvalidMissionTransition("compensation contract hash mismatch")
            next_status = "ready" if decision == "approved" else "rejected"
            try:
                approval_ttl = int(
                    os.getenv("COMMAND_CENTER_COMPENSATION_APPROVAL_TTL", "1800")
                )
            except (TypeError, ValueError):
                approval_ttl = 1800
            authorization_expires_at = (
                _iso(_now() + timedelta(seconds=max(60, approval_ttl)))
                if decision == "approved"
                else None
            )
            conn.execute(
                """
                UPDATE mission_compensations
                SET status=?, approved_at=?, approved_by=?, approval_comment=?,
                    authorization_expires_at=?,
                    last_error=CASE WHEN ?='ready' THEN NULL ELSE last_error END,
                    updated_at=?
                WHERE id=? AND status IN ('pending_approval', 'failed')
                """,
                (
                    next_status,
                    _iso(),
                    decided_by,
                    str(comment or "")[:4000],
                    authorization_expires_at,
                    next_status,
                    _iso(),
                    compensation_id,
                ),
            )
            self._add_event(
                conn,
                mission["id"],
                f"compensation_{decision}",
                mission["status"],
                mission["status"],
                decided_by,
                comment or decision,
                {
                    "compensation_id": compensation_id,
                    "effect_id": row["effect_id"],
                    "contract_hash": row["contract_hash"],
                    "authorization_expires_at": authorization_expires_at,
                },
            )
            self._sync_mission_ledger_safe(conn, mission["id"])
            updated = conn.execute(
                "SELECT * FROM mission_compensations WHERE id=?",
                (compensation_id,),
            ).fetchone()
            return {
                "success": True,
                "compensation": self._serialize_compensation(updated),
                "mission": self._serialize_mission(conn, mission),
            }

    def requeue_stale_compensations(self) -> int:
        with self.connect(immediate=True) as conn:
            rows = conn.execute(
                """
                SELECT * FROM mission_compensations
                WHERE status='running' AND lease_expires_at IS NOT NULL
                  AND lease_expires_at <= ?
                """,
                (_iso(),),
            ).fetchall()
            requeued = 0
            for row in rows:
                changed = conn.execute(
                    """
                    UPDATE mission_compensations
                    SET status='pending_approval', approved_at=NULL, approved_by=NULL,
                        approval_comment=NULL, lease_owner=NULL, lease_token=NULL,
                        authorization_expires_at=NULL, lease_expires_at=NULL,
                        last_error='Interrupted compensation requires reapproval',
                        updated_at=?
                    WHERE id=? AND status='running' AND lease_token=?
                      AND lease_expires_at=? AND lease_expires_at<=?
                    """,
                    (_iso(), row["id"], row["lease_token"], row["lease_expires_at"], _iso()),
                )
                if changed.rowcount != 1:
                    continue
                requeued += 1
                mission = self._require_mission(conn, row["mission_id"])
                self._add_event(
                    conn,
                    row["mission_id"],
                    "compensation_reapproval_required",
                    mission["status"],
                    mission["status"],
                    "command-center",
                    "补偿执行租约过期，必须重新审批后才能重试",
                    {"compensation_id": row["id"]},
                )
            return requeued

    def expire_compensation_approvals(self) -> int:
        with self.connect(immediate=True) as conn:
            rows = conn.execute(
                """
                SELECT * FROM mission_compensations
                WHERE status='ready' AND authorization_expires_at IS NOT NULL
                  AND authorization_expires_at <= ?
                """,
                (_iso(),),
            ).fetchall()
            for row in rows:
                conn.execute(
                    """
                    UPDATE mission_compensations
                    SET status='pending_approval', approved_at=NULL, approved_by=NULL,
                        approval_comment=NULL, authorization_expires_at=NULL,
                        last_error='Compensation authorization expired', updated_at=?
                    WHERE id=? AND status='ready'
                    """,
                    (_iso(), row["id"]),
                )
                mission = self._require_mission(conn, row["mission_id"])
                self._add_event(
                    conn,
                    row["mission_id"],
                    "compensation_approval_expired",
                    mission["status"],
                    mission["status"],
                    "command-center",
                    "补偿授权已过期，需要重新审批",
                    {"compensation_id": row["id"]},
                )
            return len(rows)

    def claim_ready_compensation(
        self,
        owner: str,
        *,
        lease_seconds: int = 900,
    ) -> dict[str, Any] | None:
        now = _now()
        with self.connect(immediate=True) as conn:
            row = conn.execute(
                self.repository.claim_query(
                    """
                SELECT compensations.*
                FROM mission_compensations compensations
                JOIN orchestration_missions missions ON missions.id=compensations.mission_id
                WHERE compensations.status='ready'
                  AND compensations.authorization_expires_at > ?
                  AND compensations.plan_version=missions.plan_version
                AND missions.status IN ('running', 'waiting_feedback')
                ORDER BY compensations.requested_at LIMIT 1
                    """,
                    table_alias="compensations",
                ),
                (_iso(now),),
            ).fetchone()
            if not row:
                return None
            lease_token = f"compensation-lease-{uuid.uuid4().hex}"
            cursor = conn.execute(
                """
                UPDATE mission_compensations
                SET status='running', attempts=attempts+1, lease_owner=?, lease_token=?,
                    lease_expires_at=?, started_at=COALESCE(started_at, ?), updated_at=?
                WHERE id=? AND status='ready'
                """,
                (
                    owner,
                    lease_token,
                    _iso(now + timedelta(seconds=max(lease_seconds, 60))),
                    _iso(now),
                    _iso(now),
                    row["id"],
                ),
            )
            if cursor.rowcount != 1:
                return None
            updated = conn.execute(
                "SELECT * FROM mission_compensations WHERE id=?",
                (row["id"],),
            ).fetchone()
            item = self._serialize_compensation(updated, include_private=True)
            effect = conn.execute(
                "SELECT * FROM mission_effects WHERE id=?", (row["effect_id"],)
            ).fetchone()
            step = conn.execute(
                "SELECT * FROM mission_steps WHERE id=?", (row["step_id"],)
            ).fetchone()
            item["effect"] = self._serialize_effect(effect)
            item["step"] = self._serialize_step(step)
            self._attach_plan_step_contract(conn, item["step"])
            return item

    def renew_compensation_lease(
        self,
        compensation_id: str,
        *,
        lease_token: str,
        lease_seconds: int = 900,
    ) -> str:
        expires_at = _iso(
            _now() + timedelta(seconds=max(60, int(lease_seconds)))
        )
        with self.connect(immediate=True) as conn:
            cursor = conn.execute(
                """
                UPDATE mission_compensations
                SET lease_expires_at=?, updated_at=?
                WHERE id=? AND status='running' AND lease_token=? AND lease_expires_at>?
                """,
                (expires_at, _iso(), compensation_id, lease_token, _iso()),
            )
            if cursor.rowcount != 1:
                raise InvalidMissionTransition(
                    f"compensation lease was lost: {compensation_id}"
                )
        return expires_at

    def complete_compensation(
        self,
        compensation_id: str,
        *,
        lease_token: str,
        result: dict[str, Any],
        actor: str,
    ) -> dict[str, Any]:
        normalized = compensation_service.normalize_compensation_result(result)
        with self.connect(immediate=True) as conn:
            row = conn.execute(
                "SELECT * FROM mission_compensations WHERE id=?",
                (compensation_id,),
            ).fetchone()
            if not row:
                raise CommandCenterError(f"compensation not found: {compensation_id}")
            if (row["status"] != "running" or row["lease_token"] != lease_token
                    or not row["lease_expires_at"] or row["lease_expires_at"] <= _iso()):
                raise InvalidMissionTransition("stale compensation completion rejected")
            if row["compensation_type"] == "verify_effect" and normalized["status"] != "not_needed":
                normalized["accepted"] = False
                normalized["summary"] = "只读核实未确认无需补偿；保留阻塞，等待新的恢复方案审批。 " + normalized["summary"]
            if row["compensation_type"] == "manual_recovery" and normalized["accepted"]:
                validation = compensation_service.validate_manual_recovery_receipt(dict(row), normalized)
                normalized["receipt_validation"] = validation
                if not validation["accepted"]:
                    normalized["accepted"] = False
                    normalized["summary"] = validation["error"] + "；保持暂停，未自动重试。 " + normalized["summary"]
            accepted = bool(normalized["accepted"])
            next_status = "completed" if accepted else "failed"
            changed = conn.execute(
                """
                UPDATE mission_compensations
                SET status=?, result_json=?, last_error=?, lease_owner=NULL,
                    lease_token=NULL, lease_expires_at=NULL, completed_at=?, updated_at=?
                WHERE id=? AND status='running' AND lease_token=? AND lease_expires_at>?
                """,
                (
                    next_status,
                    _json(normalized),
                    None if accepted else str(normalized.get("summary") or "Compensation failed")[:4000],
                    _iso(),
                    _iso(),
                    compensation_id,
                    lease_token,
                    _iso(),
                ),
            )
            if changed.rowcount != 1:
                raise InvalidMissionTransition("stale compensation completion rejected")
            if accepted:
                conn.execute(
                    """
                    UPDATE mission_effects
                    SET status=?, receipt_ref=?, evidence_refs_json=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        "not_applied" if row["compensation_type"] == "verify_effect" else "reverted",
                        normalized["receipt_ref"],
                        _json(normalized["evidence_refs"]),
                        _iso(),
                        row["effect_id"],
                    ),
                )
            mission = self._require_mission(conn, row["mission_id"])
            self._add_event(
                conn,
                row["mission_id"],
                "compensation_completed" if accepted else "compensation_failed",
                mission["status"],
                mission["status"],
                actor,
                normalized["summary"],
                {
                    "compensation_id": compensation_id,
                    "effect_id": row["effect_id"],
                    "accepted": accepted,
                    "receipt_ref": normalized["receipt_ref"],
                },
            )
            self._sync_mission_ledger_safe(conn, row["mission_id"])
            updated = conn.execute(
                "SELECT * FROM mission_compensations WHERE id=?",
                (compensation_id,),
            ).fetchone()
            return self._serialize_compensation(updated)

