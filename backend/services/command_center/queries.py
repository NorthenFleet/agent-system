"""Read-only queries and outbox operations for the command-center package."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any, Optional

from services.command_center.common import (
    TERMINAL_MISSION_STATES,
    _iso,
    _json,
    _loads,
    _now,
)
from services.command_center.errors import (
    CommandCenterError,
    MissionNotFound,
)


class QueriesMixin:
    def _memory_handoff_state(self,conn,mission_id,plan_version):
        rows=conn.execute("SELECT event_type,metadata,created_at FROM mission_events WHERE mission_id=? AND event_type IN ('memory_handoff_decided','memory_handoff_attempt_decided','memory_handoff_queued','memory_handoff_completed','memory_handoff_attention','memory_handoff_attempted') ORDER BY created_at,id",(mission_id,)).fetchall()
        intent=None;attempt=None;acks=[];last_attempt=''
        for row in rows:
            metadata=_loads(row['metadata'],{})
            if metadata.get('plan_version')!=int(plan_version):continue
            event=row['event_type']
            if event=='memory_handoff_decided':intent=metadata
            elif event=='memory_handoff_attempt_decided':attempt=metadata
            elif event=='memory_handoff_attempted':last_attempt=row['created_at']
            elif event in {'memory_handoff_queued','memory_handoff_completed','memory_handoff_attention'}:acks.append((event,metadata))
        if not intent:
            return dict(attempt) if attempt else {'mission_id':mission_id,'plan_version':int(plan_version),'status':'unrecorded'}
        result={**intent,'last_attempt_at':last_attempt}
        matching=[ack for ack in acks if ack[1].get('handoff_key')==intent.get('handoff_key')]
        completed=[ack for ack in matching if ack[0]=='memory_handoff_completed']
        ack=(completed or matching or [None])[-1]
        if ack:
            result['status']={'memory_handoff_completed':'completed','memory_handoff_queued':'queued','memory_handoff_attention':'attention'}[ack[0]]
            result.update({key:ack[1].get(key) for key in ('job_id','job_status','reason') if key in ack[1]})
        return result

    def get_memory_handoff(self,mission_id):
        with self.connect() as conn:
            mission=self._require_mission(conn,mission_id)
            return self._memory_handoff_state(conn,mission_id,mission['plan_version'])

    def list_memory_handoffs(self,*,limit=20,mission_id=''):
        with self.connect() as conn:
            if mission_id:
                mission=self._require_mission(conn,str(mission_id))
                return [self._memory_handoff_state(conn,mission['id'],mission['plan_version'])]
            # Apply the actionable limit after projecting acknowledgements.
            # Historical skipped/completed intents must not starve later work.
            values=[];cursor='';wanted=max(1,min(int(limit),500))
            while True:
                rows=conn.execute("""SELECT m.id,m.plan_version FROM orchestration_missions m
                    WHERE m.status='completed' AND m.id>? AND EXISTS (
                        SELECT 1 FROM mission_events e WHERE e.mission_id=m.id AND e.event_type='memory_handoff_decided')
                    ORDER BY m.id LIMIT 100""",(cursor,)).fetchall()
                if not rows:break
                for row in rows:
                    cursor=row['id']
                    value=self._memory_handoff_state(conn,row['id'],row['plan_version'])
                    if value['status'] in {'pending','queued'}:values.append(value)
            values.sort(key=lambda value:(value.get('last_attempt_at') or '',value['mission_id']))
            return values[:wanted]

    def memory_handoff_inventory(self):
        """Metadata-only audit; legacy unrecorded extraction cannot be invented."""
        counts={}
        with self.connect() as conn:
            rows=conn.execute("SELECT id,plan_version FROM orchestration_missions WHERE status='completed'").fetchall()
            for row in rows:
                state=self._memory_handoff_state(conn,row['id'],row['plan_version'])['status']
                counts[state]=counts.get(state,0)+1
        return {'total_completed':sum(counts.values()),'by_status':counts,
                'unrecorded_policy':'manual_review_only_no_business_or_model_replay'}

    def record_memory_event(
        self,
        mission_id: str,
        *,
        event_type: str,
        actor: str,
        detail: str,
        metadata: Optional[dict[str, Any]] = None,
        notify: bool = False,
    ) -> dict[str, Any]:
        allowed = {
            "memory_candidates_proposed",
            "memory_candidate_generation_failed",
            "memory_candidate_published",
            "memory_candidate_rejected",
            "memory_handoff_queued",
            "memory_handoff_completed",
            "memory_handoff_attention",
            "memory_handoff_attempted",
        }
        if event_type not in allowed:
            raise CommandCenterError(f"invalid memory event type: {event_type}")
        payload = metadata or {}
        with self.connect(immediate=True) as conn:
            mission = self._require_mission(conn, mission_id)
            identities = payload.get("candidate_ids") or [
                payload.get("candidate_id")
                or payload.get("job_id")
                or event_type
            ]
            identity = str(payload.get('attempt_id') or identities[0])
            if event_type=='memory_handoff_queued':
                identity+=':'+str(payload.get('job_status') or '')+':'+str(payload.get('attempts') or 0)
            self._add_event(
                conn,
                mission_id,
                event_type,
                mission["status"],
                mission["status"],
                actor,
                detail[:4000],
                payload,
                event_key=f"memory:{event_type}:{identity}",
            )
            if notify:
                self._queue_notification(
                    conn,
                    mission=mission,
                    text=f"任务 {mission_id}：{detail}",
                    event_key=f"memory:{mission_id}:{event_type}:{identity}",
                )
            return self._serialize_mission(
                conn,
                self._require_mission(conn, mission_id),
            )

    def claim_outbox(self, owner: str, *, limit: int = 10) -> list[dict[str, Any]]:
        now = _iso()
        claimed: list[dict[str, Any]] = []
        with self.connect(immediate=True) as conn:
            rows = conn.execute(
                self.repository.claim_query(
                    """
                SELECT * FROM notification_outbox
                WHERE status IN ('pending', 'retry')
                  AND next_attempt_at <= ?
                AND (locked_at IS NULL OR locked_at <= ?)
                ORDER BY created_at LIMIT ?
                    """
                ),
                (now, _iso(_now() - timedelta(minutes=5)), max(1, limit)),
            ).fetchall()
            for row in rows:
                conn.execute(
                    """
                    UPDATE notification_outbox
                    SET status='sending', locked_at=?, lock_owner=?, attempts=attempts+1
                    WHERE id=?
                    """,
                    (now, owner, row["id"]),
                )
                claimed.append(
                    self._serialize_outbox(
                        conn.execute(
                            "SELECT * FROM notification_outbox WHERE id=?",
                            (row["id"],),
                        ).fetchone()
                    )
                )
        return claimed

    def record_delivery(
        self,
        outbox_id: str,
        *,
        success: bool,
        response: str = "",
        error: str = "",
        external_message_id: str = "",
    ) -> dict[str, Any]:
        with self.connect(immediate=True) as conn:
            row = conn.execute(
                "SELECT * FROM notification_outbox WHERE id=?",
                (outbox_id,),
            ).fetchone()
            if not row:
                raise CommandCenterError(f"outbox item not found: {outbox_id}")
            delivery_id = f"delivery-{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO notification_deliveries
                (id, outbox_id, attempt, success, external_message_id, response, error, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    delivery_id,
                    outbox_id,
                    row["attempts"],
                    1 if success else 0,
                    external_message_id or None,
                    response[:8000],
                    error[:4000],
                    _iso(),
                ),
            )
            if success:
                conn.execute(
                    """
                    UPDATE notification_outbox
                    SET status='sent', sent_at=?, locked_at=NULL, lock_owner=NULL,
                        last_error=NULL
                    WHERE id=?
                    """,
                    (_iso(), outbox_id),
                )
                if row["command_message_id"] and external_message_id:
                    conn.execute(
                        """
                        UPDATE command_messages SET external_message_id=?
                        WHERE id=?
                        """,
                        (external_message_id, row["command_message_id"]),
                    )
            else:
                delay = min(600, 5 * (2 ** max(0, int(row["attempts"]) - 1)))
                next_status = "dead" if int(row["attempts"]) >= 6 else "retry"
                conn.execute(
                    """
                    UPDATE notification_outbox
                    SET status=?, next_attempt_at=?, locked_at=NULL, lock_owner=NULL,
                        last_error=?
                    WHERE id=?
                    """,
                    (
                        next_status,
                        _iso(_now() + timedelta(seconds=delay)),
                        error[:4000],
                        outbox_id,
                    ),
                )
            return self._serialize_outbox(
                conn.execute("SELECT * FROM notification_outbox WHERE id=?", (outbox_id,)).fetchone()
            )

    def get_mission(
        self,
        mission_id: str,
        *,
        owner_user_id: str = "",
    ) -> dict[str, Any]:
        with self.connect() as conn:
            mission = self._require_mission(conn, mission_id)
            if owner_user_id and str(mission["owner_user_id"] or "") != str(owner_user_id):
                raise MissionNotFound(mission_id)
            return self._serialize_mission(conn, mission)

    def get_mission_run_ledger(
        self,
        mission_id: str,
        *,
        owner_user_id: str = "",
    ) -> dict[str, Any]:
        delivery = self.get_delivery_evidence(
            mission_id,
            owner_user_id=owner_user_id,
        )
        with self.connect() as conn:
            mission = self._require_mission(conn, mission_id)
            if owner_user_id and str(mission["owner_user_id"] or "") != str(owner_user_id):
                raise MissionNotFound(mission_id)
            run = self._ensure_mission_run(conn, mission_id)
            events = [
                {
                    **dict(row),
                    "metadata": _loads(row["metadata"], {}),
                }
                for row in conn.execute(
                    """
                    SELECT * FROM mission_events
                    WHERE mission_run_id=?
                    ORDER BY run_sequence, created_at, id
                    """,
                    (run["id"],),
                ).fetchall()
            ]
            workflows = [
                self._serialize_workflow_run(row)
                for row in conn.execute(
                    """
                    SELECT * FROM workflow_runs
                    WHERE mission_run_id=? ORDER BY plan_version, created_at
                    """,
                    (run["id"],),
                ).fetchall()
            ]
            step_runs: list[dict[str, Any]] = []
            work_run_columns = (
                self.repository.table_columns(conn, "work_runs")
                if self.repository.table_exists(conn, "work_runs")
                else set()
            )
            if "mission_run_id" in work_run_columns:
                for row in conn.execute(
                    """
                    SELECT * FROM work_runs
                    WHERE mission_run_id=? ORDER BY created_at, attempt, id
                    """,
                    (run["id"],),
                ).fetchall():
                    item = dict(row)
                    item["input_context"] = _loads(item.get("input_context"), {})
                    item["execution_result"] = _loads(item.get("execution_result"), {})
                    item["metrics"] = _loads(item.get("metrics"), {})
                    step_runs.append(item)
            return {
                "run": self._serialize_mission_run(run),
                "mission": {
                    "id": mission["id"],
                    "title": mission["title"],
                    "status": mission["status"],
                    "project_id": mission["project_id"],
                    "plan_version": int(mission["plan_version"] or 0),
                },
                "events": events,
                "workflow_runs": workflows,
                "step_runs": step_runs,
                "delivery": delivery,
                "summary": {
                    "event_count": len(events),
                    "workflow_run_count": len(workflows),
                    "step_run_count": len(step_runs),
                },
            }

    def record_conversation_response(
        self,
        message_id: str,
        *,
        content: str,
        sender_id: str = "optimus",
        external_message_id: str = "",
    ) -> dict[str, Any]:
        clean_content = str(content or "").strip()
        if not clean_content:
            raise CommandCenterError("response content is required")
        with self.connect(immediate=True) as conn:
            inbound = conn.execute(
                """
                SELECT * FROM command_messages
                WHERE id=? AND direction='inbound'
                """,
                (message_id,),
            ).fetchone()
            if not inbound:
                raise CommandCenterError(f"inbound message not found: {message_id}")
            clean_sender = str(sender_id or "optimus").strip()
            expected_sender = str(inbound["target_agent_id"] or "optimus").strip()
            if clean_sender != expected_sender:
                raise CommandCenterError(
                    f"response agent mismatch: expected {expected_sender}, got {clean_sender}"
                )
            existing = conn.execute(
                """
                SELECT * FROM command_messages
                WHERE reply_to_command_message_id=? AND direction='outbound'
                ORDER BY created_at DESC LIMIT 1
                """,
                (message_id,),
            ).fetchone()
            if existing:
                return {
                    "action": "duplicate",
                    "message": self._serialize_message(existing),
                }
            response_id = f"msg-{uuid.uuid4().hex[:12]}"
            routing_status = (
                "clarification_sent"
                if inbound["intent_type"] == "clarification_required"
                else "answered"
            )
            conn.execute(
                """
                INSERT INTO command_messages
                (id, conversation_id, mission_id, direction, external_message_id,
                 sender_id, content, intent_type, intent_confidence, intent_reason,
                 execution_requested, routing_status, target_agent_id, resolved_project_id,
                 reply_to_command_message_id, metadata, created_at)
                VALUES (?, ?, ?, 'outbound', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    response_id,
                    inbound["conversation_id"],
                    inbound["mission_id"],
                    external_message_id or None,
                    clean_sender,
                    clean_content,
                    inbound["intent_type"],
                    inbound["intent_confidence"],
                    inbound["intent_reason"],
                    inbound["execution_requested"],
                    routing_status,
                    clean_sender,
                    inbound["resolved_project_id"],
                    message_id,
                    _json({"in_reply_to_message_id": message_id}),
                    _iso(),
                ),
            )
            conn.execute(
                "UPDATE command_messages SET routing_status=? WHERE id=?",
                (routing_status, message_id),
            )
            conn.execute(
                "UPDATE command_conversations SET updated_at=? WHERE id=?",
                (_iso(), inbound["conversation_id"]),
            )
            return {
                "action": "recorded",
                "message": self._get_message(conn, response_id),
            }

    def list_routed_messages(
        self,
        *,
        owner_user_id: str = "",
        intent_type: str = "",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            clauses = ["messages.direction='inbound'", "messages.intent_type!=''"]
            params: list[Any] = []
            if owner_user_id:
                clauses.append("conversations.owner_user_id=?")
                params.append(str(owner_user_id))
            normalized_intent = self._normalize_intent_type(intent_type)
            if normalized_intent:
                clauses.append("messages.intent_type=?")
                params.append(normalized_intent)
            params.append(max(1, min(int(limit), 200)))
            rows = conn.execute(
                f"""
                SELECT messages.*
                FROM command_messages messages
                JOIN command_conversations conversations
                  ON conversations.id=messages.conversation_id
                WHERE {' AND '.join(clauses)}
                ORDER BY messages.created_at DESC LIMIT ?
                """,
                params,
            ).fetchall()
            results = []
            for row in rows:
                item = self._serialize_message(row)
                response = conn.execute(
                    """
                    SELECT * FROM command_messages
                    WHERE reply_to_command_message_id=? AND direction='outbound'
                    ORDER BY created_at DESC LIMIT 1
                    """,
                    (row["id"],),
                ).fetchone()
                item["response"] = self._serialize_message(response) if response else None
                results.append(item)
            return results

    def list_missions(
        self,
        *,
        status: str = "",
        limit: int = 100,
        offset: int = 0,
        owner_user_id: str = "",
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            clauses: list[str] = []
            params: list[Any] = []
            if status:
                clauses.append("status=?")
                params.append(status)
            if owner_user_id:
                clauses.append("owner_user_id=?")
                params.append(str(owner_user_id))
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            params.extend((max(1, min(limit, 500)), max(0, offset)))
            rows = conn.execute(
                f"""
                SELECT * FROM orchestration_missions
                {where}
                ORDER BY created_at DESC LIMIT ? OFFSET ?
                """,
                params,
            ).fetchall()
            return [self._serialize_mission(conn, row, include_detail=False) for row in rows]

    def summary(self, *, owner_user_id: str = "") -> dict[str, Any]:
        with self.connect() as conn:
            owner_clause = " WHERE owner_user_id=?" if owner_user_id else ""
            owner_params = (str(owner_user_id),) if owner_user_id else ()
            by_status = {
                row["status"]: row["count"]
                for row in conn.execute(
                    f"""
                    SELECT status, COUNT(*) AS count
                    FROM orchestration_missions
                    {owner_clause}
                    GROUP BY status
                    """,
                    owner_params,
                ).fetchall()
            }
            pending_approvals = conn.execute(
                f"""
                SELECT COUNT(*) AS count
                FROM mission_approvals approvals
                JOIN orchestration_missions missions ON missions.id=approvals.mission_id
                WHERE approvals.decision='pending'
                  AND missions.status='awaiting_approval'
                  {"AND missions.owner_user_id=?" if owner_user_id else ""}
                """,
                owner_params,
            ).fetchone()["count"]
            pending_step_approvals = conn.execute(
                f"""
                SELECT COUNT(*) AS count
                FROM mission_step_approvals approvals
                JOIN orchestration_missions missions ON missions.id=approvals.mission_id
                WHERE approvals.status='pending'
                  AND approvals.plan_version=missions.plan_version
                  AND missions.status='running'
                  {"AND missions.owner_user_id=?" if owner_user_id else ""}
                """,
                owner_params,
            ).fetchone()["count"]
            pending_compensations = conn.execute(
                f"""
                SELECT COUNT(*) AS count
                FROM mission_compensations compensations
                JOIN orchestration_missions missions ON missions.id=compensations.mission_id
                WHERE compensations.status IN ('pending_approval', 'ready', 'running', 'failed')
                  AND compensations.plan_version=missions.plan_version
                  {"AND missions.owner_user_id=?" if owner_user_id else ""}
                """,
                owner_params,
            ).fetchone()["count"]
            outbox_pending = conn.execute(
                f"""
                SELECT COUNT(*) AS count
                FROM notification_outbox outbox
                LEFT JOIN orchestration_missions missions ON missions.id=outbox.mission_id
                WHERE outbox.status IN ('pending','retry','sending')
                  {"AND missions.owner_user_id=?" if owner_user_id else ""}
                """,
                owner_params,
            ).fetchone()["count"]
            context_by_status = {
                row["status"]: row["count"]
                for row in conn.execute(
                    f"""
                    SELECT bindings.status, COUNT(*) AS count
                    FROM mission_context_bindings bindings
                    JOIN orchestration_missions missions ON missions.id=bindings.mission_id
                    {"WHERE missions.owner_user_id=?" if owner_user_id else ""}
                    GROUP BY bindings.status
                    """,
                    owner_params,
                ).fetchall()
            }
            routed_counts = {
                row["intent_type"]: row["count"]
                for row in conn.execute(
                    f"""
                    SELECT messages.intent_type, COUNT(*) AS count
                    FROM command_messages messages
                    JOIN command_conversations conversations
                      ON conversations.id=messages.conversation_id
                    WHERE messages.direction='inbound'
                      AND messages.intent_type!=''
                      {"AND conversations.owner_user_id=?" if owner_user_id else ""}
                    GROUP BY messages.intent_type
                    """,
                    owner_params,
                ).fetchall()
            }
            clarification_pending = conn.execute(
                f"""
                SELECT COUNT(*) AS count
                FROM command_messages messages
                JOIN command_conversations conversations
                  ON conversations.id=messages.conversation_id
                WHERE messages.direction='inbound'
                  AND messages.intent_type='clarification_required'
                  AND messages.routing_status IN ('awaiting_clarification','clarification_sent')
                  {"AND conversations.owner_user_id=?" if owner_user_id else ""}
                """,
                owner_params,
            ).fetchone()["count"]
            return {
                "total": sum(by_status.values()),
                "by_status": by_status,
                "pending_approvals": pending_approvals,
                "pending_step_approvals": pending_step_approvals,
                "pending_compensations": pending_compensations,
                "outbox_pending": outbox_pending,
                "context_by_status": context_by_status,
                "context_ready": context_by_status.get("ready", 0),
                "context_degraded": sum(
                    count
                    for status, count in context_by_status.items()
                    if status not in {"ready", "empty"}
                ),
                "routed_by_intent": routed_counts,
                "discussion_count": routed_counts.get("discussion", 0),
                "clarification_pending": clarification_pending,
                "active": sum(
                    count
                    for status, count in by_status.items()
                    if status not in TERMINAL_MISSION_STATES
                ),
            }

