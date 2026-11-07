"""Notification outbox helpers for the command-center package."""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

from services.command_center.common import (
    _iso,
    _json,
    _loads,
)


class NotificationMixin:
    def _queue_notification(
        self,
        conn: sqlite3.Connection,
        *,
        mission: sqlite3.Row,
        text: str,
        event_key: str,
        reply_to: str = "",
        account_id: str = "",
    ) -> None:
        conversation = conn.execute(
            "SELECT * FROM command_conversations WHERE id=?",
            (mission["conversation_id"],),
        ).fetchone()
        if not conversation:
            return
        metadata = _loads(conversation["metadata"], {})
        if metadata.get("suppress_notification") or conversation["channel"] == "dashboard":
            return
        target = str(metadata.get("target") or conversation["external_conversation_id"] or "").strip()
        if not target:
            return
        message_id = f"msg-{uuid.uuid4().hex[:12]}"
        account_id_val = str(account_id).strip() if account_id else "optimus"
        conn.execute(
            """
            INSERT INTO command_messages
            (id, conversation_id, mission_id, direction, sender_id, content, metadata, created_at)
            VALUES (?, ?, ?, 'outbound', 'optimus', ?, '{}', ?)
            """,
            (message_id, mission["conversation_id"], mission["id"], text, _iso()),
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO notification_outbox
            (id, mission_id, conversation_id, command_message_id, channel,
             account_id, target, message_text, reply_to, status, attempts,
             next_attempt_at, payload, idempotency_key, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?, '{}', ?, ?)
            """,
            (
                f"outbox-{uuid.uuid4().hex[:12]}",
                mission["id"],
                mission["conversation_id"],
                message_id,
                conversation["channel"],
                account_id_val,
                target,
                text,
                reply_to or None,
                _iso(),
                event_key,
                _iso(),
            ),
        )

    def _queue_dispatch_notification(
        self,
        conn: sqlite3.Connection,
        mission: sqlite3.Row,
    ) -> None:
        """任务批准后，生成派发摘要通知，写入 outbox 等待飞书发送。"""
        steps = conn.execute(
            """
            SELECT agent_id, title, order_index, status, dependencies_json
            FROM mission_steps WHERE mission_id=? AND plan_version=?
            ORDER BY order_index
            """,
            (mission["id"], mission["plan_version"]),
        ).fetchall()
        if not steps:
            return
        mission_title = mission["title"] or mission["id"][:12]
        lines = [f"📋 **任务已派发**（{mission_title}）"]
        lines.append("")
        for s in steps:
            agent = str(s["agent_id"] or "")
            title = str(s["title"] or "")
            deps = _loads(s["dependencies_json"], [])
            dep_text = f" (等待 {len(deps)} 个前置步骤)" if deps else ""
            status_icon = "⏳" if s["status"] in ("draft", "ready") else "🔄"
            lines.append(f"{status_icon} **{agent}**：{title}{dep_text}")
        lines.append("")
        lines.append("各智能体完成后会直接通过飞书向您汇报结果。")
        self._queue_notification(
            conn,
            mission=mission,
            text="\n".join(lines),
            event_key=f"dispatch:{mission['id']}:{mission['plan_version']}",
        )

    def enqueue_step_notification(
        self,
        step: dict[str, Any],
        mission: dict[str, Any],
        result: dict[str, Any],
    ) -> None:
        """在 step 完成后，将通知写入 outbox，使用执行者自己的飞书账号发送。"""
        success = bool(result.get("success"))
        agent_id = str(step.get("agent_id") or "")
        step_title = str(step.get("title") or "")
        output = str(result.get("output") or result.get("error") or "")[:500]
        if success:
            text = f"✅ [{agent_id}] {step_title} 已完成"
        else:
            text = f"❌ [{agent_id}] {step_title} 执行失败：{output[:200]}"
        with self.connect(immediate=True) as conn:
            conv = conn.execute(
                "SELECT * FROM command_conversations WHERE id=?",
                (mission.get("conversation_id") or "",),
            ).fetchone()
            if not conv:
                return
            metadata = _loads(conv["metadata"] or "{}", {})
            if metadata.get("suppress_notification") or conv["channel"] == "dashboard":
                return
            target = str(metadata.get("target") or conv["external_conversation_id"] or "").strip()
            if not target:
                return
            message_id = f"msg-{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO command_messages
                (id, conversation_id, mission_id, direction, sender_id, content, metadata, created_at)
                VALUES (?, ?, ?, 'outbound', ?, ?, '{}', ?)
                """,
                (message_id, conv["id"], mission["id"], agent_id, text, _iso()),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO notification_outbox
                (id, mission_id, conversation_id, command_message_id, channel,
                 account_id, target, message_text, reply_to, status, attempts,
                 next_attempt_at, payload, idempotency_key, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?, '{}', ?, ?)
                """,
                (
                    f"outbox-{uuid.uuid4().hex[:12]}",
                    mission["id"],
                    conv["id"],
                    message_id,
                    conv["channel"] or "feishu",
                    agent_id,
                    target,
                    text,
                    None,
                    _iso(),
                    f"step-done:{step['id']}:{_iso()}",
                    _iso(),
                ),
            )

    def _add_event(
        self,
        conn: sqlite3.Connection,
        mission_id: str,
        event_type: str,
        from_status: str | None,
        to_status: str | None,
        actor: str,
        detail: str,
        metadata: dict[str, Any],
        event_key: str = "",
    ) -> None:
        run = self._ensure_mission_run(conn, mission_id)
        next_sequence = int(
            conn.execute(
                """
                SELECT COALESCE(MAX(run_sequence), 0) + 1 AS value
                FROM mission_events WHERE mission_run_id=?
                """,
                (run["id"],),
            ).fetchone()["value"]
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO mission_events
            (id, mission_id, event_type, from_status, to_status, actor,
             detail, event_key, metadata, mission_run_id, correlation_id,
             run_sequence, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"event-{uuid.uuid4().hex[:12]}",
                mission_id,
                event_type,
                from_status,
                to_status,
                actor,
                detail,
                event_key or None,
                _json(metadata),
                run["id"],
                run["correlation_id"],
                next_sequence,
                _iso(),
            ),
        )
        self._ensure_mission_run(conn, mission_id)

