"""Row serialization helpers for the command-center package."""

from __future__ import annotations

import sqlite3
from typing import Any

from services.command_center.common import _loads
from services.command_center.errors import CommandCenterError


class SerializationMixin:
    @staticmethod
    def _event_metadata(row):
        data = _loads(row["metadata"], {})
        if row["event_type"] == "remote_host_info":
            return {k: data[k] for k in ("request_id","node_id","operation","step_id","plan_version",
                    "attempt","run_id","status","remote_outcome","stop_status","sequence") if k in data}
        return data

    @staticmethod
    def _title_from_objective(objective: str) -> str:
        compact = " ".join(str(objective).split())
        return compact[:60] + ("…" if len(compact) > 60 else "")

    @staticmethod
    def _get_message(conn: sqlite3.Connection, message_id: str) -> dict[str, Any]:
        row = conn.execute("SELECT * FROM command_messages WHERE id=?", (message_id,)).fetchone()
        if not row:
            raise CommandCenterError(f"message not found: {message_id}")
        return SerializationMixin._serialize_message(row)

    @staticmethod
    def _mission_from_message(conn: sqlite3.Connection, message_id: str) -> sqlite3.Row | None:
        return conn.execute(
            """
            SELECT m.* FROM orchestration_missions m
            JOIN command_messages cm ON cm.mission_id=m.id
            WHERE cm.id=?
            """,
            (message_id,),
        ).fetchone()

    @staticmethod
    def _serialize_message(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["metadata"] = _loads(item.get("metadata"), {})
        return item

    @staticmethod
    def _serialize_step(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["dependencies"] = _loads(item.pop("dependencies_json", "[]"), [])
        item["input"] = _loads(item.pop("input_json", "{}"), {})
        item["result"] = _loads(item.pop("result_json", "{}"), {})
        return item

    def _attach_plan_step_contract(self, conn: sqlite3.Connection, step: dict[str, Any]) -> None:
        plan = conn.execute(
            """
            SELECT raw_plan FROM mission_plan_versions
            WHERE mission_id=? AND version=?
            """,
            (step.get("mission_id"), step.get("plan_version")),
        ).fetchone()
        if not plan:
            return
        raw_plan = _loads(plan["raw_plan"], {})
        if isinstance(raw_plan, dict):
            self._merge_plan_step_contracts([step], raw_plan)

    def _attach_step_delivery_records(
        self,
        conn: sqlite3.Connection,
        step: dict[str, Any],
    ) -> None:
        step["artifacts"] = [
            self._serialize_artifact(row)
            for row in conn.execute(
                "SELECT * FROM mission_artifacts WHERE step_id=? ORDER BY created_at, id",
                (step["id"],),
            ).fetchall()
        ]
        step["evidence"] = [
            self._serialize_evidence(row)
            for row in conn.execute(
                "SELECT * FROM mission_evidence WHERE step_id=? ORDER BY collected_at, id",
                (step["id"],),
            ).fetchall()
        ]
        gate = conn.execute(
            """
            SELECT * FROM mission_acceptance_gates
            WHERE step_id=? AND gate_type='execution_evidence'
            """,
            (step["id"],),
        ).fetchone()
        step["acceptance_gate"] = (
            self._serialize_acceptance_gate(gate) if gate else None
        )
        approval = conn.execute(
            """
            SELECT * FROM mission_step_approvals
            WHERE step_id=? ORDER BY request_version DESC LIMIT 1
            """,
            (step["id"],),
        ).fetchone()
        step["step_approval"] = (
            self._serialize_step_approval(approval) if approval else None
        )
        step["effects"] = [
            self._serialize_effect(row)
            for row in conn.execute(
                "SELECT * FROM mission_effects WHERE step_id=? ORDER BY reported_at, id",
                (step["id"],),
            ).fetchall()
        ]
        step["compensations"] = [
            self._serialize_compensation(row)
            for row in conn.execute(
                "SELECT * FROM mission_compensations WHERE step_id=? ORDER BY requested_at, id",
                (step["id"],),
            ).fetchall()
        ]

    @staticmethod
    def _merge_plan_step_contracts(steps: list[dict[str, Any]], raw_plan: dict[str, Any]) -> None:
        raw_steps = raw_plan.get("steps") if isinstance(raw_plan.get("steps"), list) else []
        by_order: dict[int, dict[str, Any]] = {}
        for index, raw_step in enumerate(raw_steps, start=1):
            if not isinstance(raw_step, dict):
                continue
            try:
                order_index = int(raw_step.get("order_index") or index)
            except (TypeError, ValueError):
                order_index = index
            by_order[order_index] = raw_step
        contract_fields = (
            "evidence_scope",
            "phase",
            "objective",
            "required_tools",
            "tool_requirements",
            "deliverables",
            "output_contract",
            "acceptance_criteria",
            "evidence_required",
            "risk_level",
            "risk_class",
            "approval_required",
            "side_effect",
            "resources",
            "idempotency_key",
            "timeout_seconds",
            "max_attempts",
            "rollback_plan",
            "compensation",
            "capability_match",
        )
        for step in steps:
            raw_step = by_order.get(int(step.get("order_index") or 0))
            if not raw_step:
                continue
            for field in contract_fields:
                if field in raw_step:
                    step[field] = raw_step[field]

    @staticmethod
    def _serialize_context_binding(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["source_types"] = _loads(item.pop("source_types_json", "[]"), [])
        item["citations"] = _loads(item.pop("citations_json", "[]"), [])
        item["retrieval_health"] = _loads(
            item.pop("retrieval_health_json", "{}"),
            {},
        )
        return item

    @staticmethod
    def _serialize_outbox(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["payload"] = _loads(item.get("payload"), {})
        return item

    @staticmethod
    def _serialize_workflow_run(
        row: sqlite3.Row,
        *,
        include_private: bool = False,
    ) -> dict[str, Any]:
        item = dict(row)
        item["input"] = _loads(item.pop("input_json", "{}"), {})
        item["state"] = _loads(item.pop("state_json", "{}"), {})
        item["checkpoint"] = _loads(item.pop("checkpoint_json", "{}"), {})
        resume_payload = _loads(item.pop("resume_payload_json", "{}"), {})
        if include_private:
            item["resume_payload"] = resume_payload
        return item

    @staticmethod
    def _serialize_artifact(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["metadata"] = _loads(item.pop("metadata_json", "{}"), {})
        return item

    @staticmethod
    def _serialize_evidence(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["metadata"] = _loads(item.pop("metadata_json", "{}"), {})
        return item

    @staticmethod
    def _serialize_step_approval(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["single_use"] = True
        item["consumed"] = bool(item.get("consumed_at"))
        return item

    @staticmethod
    def _serialize_effect(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["evidence_refs"] = _loads(item.pop("evidence_refs_json", "[]"), [])
        item["metadata"] = _loads(item.pop("metadata_json", "{}"), {})
        return item

    @staticmethod
    def _serialize_compensation(
        row: sqlite3.Row,
        *,
        include_private: bool = False,
    ) -> dict[str, Any]:
        item = dict(row)
        item["result"] = _loads(item.pop("result_json", "{}"), {})
        if not include_private:
            item.pop("lease_token", None)
        return item

    @staticmethod
    def _serialize_acceptance_gate(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["enforced"] = bool(item["enforced"])
        item["accepted"] = bool(item["accepted"])
        item["blockers"] = _loads(item.pop("blockers_json", "[]"), [])
        item["warnings"] = _loads(item.pop("warnings_json", "[]"), [])
        item["details"] = _loads(item.pop("details_json", "{}"), {})
        return item

    def _serialize_mission(
        self,
        conn: sqlite3.Connection,
        row: sqlite3.Row,
        *,
        include_detail: bool = True,
    ) -> dict[str, Any]:
        item = dict(row)
        item["requires_approval"] = bool(item["requires_approval"])
        item["context"] = _loads(item.pop("context_json", "{}"), {})
        item['memory_handoff']=self._memory_handoff_state(conn,item['id'],item['plan_version'])
        mission_run = self._ensure_mission_run(conn, item["id"])
        item["mission_run"] = self._serialize_mission_run(mission_run)
        conversation = conn.execute(
            "SELECT * FROM command_conversations WHERE id=?",
            (item["conversation_id"],),
        ).fetchone()
        item["conversation"] = dict(conversation) if conversation else None
        if item["conversation"]:
            item["conversation"]["metadata"] = _loads(item["conversation"].get("metadata"), {})
        steps = conn.execute(
            """
            SELECT * FROM mission_steps
            WHERE mission_id=? AND plan_version=?
            ORDER BY order_index
            """,
            (item["id"], item["plan_version"]),
        ).fetchall()
        item["steps"] = [self._serialize_step(step) for step in steps]
        from services.cluster_journal import project as remote_projection
        item["remote_executions"] = remote_projection(conn, item)
        binding_rows = conn.execute(
            """
            SELECT * FROM mission_context_bindings
            WHERE mission_id=? AND plan_version=?
            ORDER BY purpose, step_id
            """,
            (item["id"], item["plan_version"]),
        ).fetchall()
        bindings = [self._serialize_context_binding(binding) for binding in binding_rows]
        # Planning freezes the next version before save_plan advances the mission.
        # Show that snapshot while planning, rather than an absent or rejected one.
        if item["status"] == "planning":
            pending_binding = conn.execute(
                """
                SELECT * FROM mission_context_bindings
                WHERE mission_id=? AND plan_version=? AND purpose='planning' AND step_id=''
                """,
                (item["id"], int(item["plan_version"]) + 1),
            ).fetchone()
            if pending_binding:
                bindings = [self._serialize_context_binding(pending_binding)] + [
                    binding for binding in bindings
                    if binding["purpose"] != "planning" or binding["step_id"]
                ]
        item["context_bindings"] = bindings
        item["planning_context"] = next(
            (
                binding
                for binding in bindings
                if binding["purpose"] == "planning" and not binding["step_id"]
            ),
            None,
        )
        step_bindings = {
            binding["step_id"]: binding
            for binding in bindings
            if binding["purpose"] == "execution" and binding["step_id"]
        }
        for step in item["steps"]:
            step["context_binding"] = step_bindings.get(step["id"])
        plan = conn.execute(
            """
            SELECT * FROM mission_plan_versions
            WHERE mission_id=? AND version=?
            """,
            (item["id"], item["plan_version"]),
        ).fetchone()
        item["plan"] = dict(plan) if plan else None
        if item["plan"]:
            item["plan"]["raw_plan"] = _loads(item["plan"].get("raw_plan"), {})
            if isinstance(item["plan"]["raw_plan"], dict):
                item["plan"]["plan_quality"] = item["plan"]["raw_plan"].get("plan_quality")
                self._merge_plan_step_contracts(item["steps"], item["plan"]["raw_plan"])
        workflow_run = conn.execute(
            """
            SELECT * FROM workflow_runs
            WHERE mission_id=? AND plan_version=?
            """,
            (item["id"], item["plan_version"]),
        ).fetchone()
        item["workflow_run"] = (
            self._serialize_workflow_run(workflow_run) if workflow_run else None
        )
        artifact_rows = conn.execute(
            """
            SELECT * FROM mission_artifacts
            WHERE mission_id=? AND plan_version=? ORDER BY created_at, id
            """,
            (item["id"], item["plan_version"]),
        ).fetchall()
        evidence_rows = conn.execute(
            """
            SELECT * FROM mission_evidence
            WHERE mission_id=? AND plan_version=? ORDER BY collected_at, id
            """,
            (item["id"], item["plan_version"]),
        ).fetchall()
        gate_rows = conn.execute(
            """
            SELECT * FROM mission_acceptance_gates
            WHERE mission_id=? AND plan_version=? ORDER BY step_id, gate_type
            """,
            (item["id"], item["plan_version"]),
        ).fetchall()
        item["artifacts"] = [self._serialize_artifact(row) for row in artifact_rows]
        item["evidence"] = [self._serialize_evidence(row) for row in evidence_rows]
        item["acceptance_gates"] = [
            self._serialize_acceptance_gate(row) for row in gate_rows
        ]
        step_approval_rows = conn.execute(
            """
            SELECT * FROM mission_step_approvals
            WHERE mission_id=? AND plan_version=?
            ORDER BY step_id, request_version DESC
            """,
            (item["id"], item["plan_version"]),
        ).fetchall()
        item["step_approvals"] = [
            self._serialize_step_approval(row) for row in step_approval_rows
        ]
        current_step_approvals: dict[str, dict[str, Any]] = {}
        for approval in item["step_approvals"]:
            current_step_approvals.setdefault(approval["step_id"], approval)
        effect_rows = conn.execute(
            """
            SELECT * FROM mission_effects
            WHERE mission_id=? AND plan_version=? ORDER BY reported_at, id
            """,
            (item["id"], item["plan_version"]),
        ).fetchall()
        compensation_rows = conn.execute(
            """
            SELECT * FROM mission_compensations
            WHERE mission_id=? AND plan_version=? ORDER BY requested_at, id
            """,
            (item["id"], item["plan_version"]),
        ).fetchall()
        item["effects"] = [self._serialize_effect(row) for row in effect_rows]
        item["compensations"] = [
            self._serialize_compensation(row) for row in compensation_rows
        ]
        for step in item["steps"]:
            step["artifacts"] = [
                artifact for artifact in item["artifacts"] if artifact["step_id"] == step["id"]
            ]
            step["evidence"] = [
                evidence for evidence in item["evidence"] if evidence["step_id"] == step["id"]
            ]
            step["acceptance_gate"] = next(
                (
                    gate
                    for gate in item["acceptance_gates"]
                    if gate["step_id"] == step["id"]
                    and gate["gate_type"] == "execution_evidence"
                ),
                None,
            )
            step["step_approval"] = current_step_approvals.get(step["id"])
            step["effects"] = [
                effect for effect in item["effects"] if effect["step_id"] == step["id"]
            ]
            step["compensations"] = [
                compensation
                for compensation in item["compensations"]
                if compensation["step_id"] == step["id"]
            ]
        item["delivery_gate"] = next(
            (
                gate
                for gate in item["acceptance_gates"]
                if not gate["step_id"] and gate["gate_type"] == "delivery_evidence"
            ),
            None,
        )
        approval = conn.execute(
            """
            SELECT * FROM mission_approvals
            WHERE mission_id=? AND plan_version=?
            """,
            (item["id"], item["plan_version"]),
        ).fetchone()
        item["approval"] = dict(approval) if approval else None
        if include_detail:
            events = conn.execute(
                """
                SELECT * FROM mission_events
                WHERE mission_id=? ORDER BY created_at
                """,
                (item["id"],),
            ).fetchall()
            item["events"] = [
                {
                    **dict(event),
                    "metadata": self._event_metadata(event),
                }
                for event in events
            ]
            item["advisor_reviews"] = [event["metadata"] for event in item["events"]
                                       if event["event_type"] == "advisor_result"
                                       and event["metadata"].get("plan_version") == item["plan_version"]]
            steps_by_id = {step["id"]: step for step in item["steps"]}
            for event in item["events"]:
                decision = event["metadata"].get("routing_decision")
                if event["event_type"] != "step_started" or not isinstance(decision, dict):
                    continue
                target = steps_by_id.get(decision.get("step_id"))
                if target is not None and decision.get("plan_version") == target.get("plan_version"):
                    if decision.get("attempt", 0) == target.get("attempt_count", 0):
                        target["routing_decision"] = decision
            messages = conn.execute(
                """
                SELECT * FROM command_messages
                WHERE mission_id=? ORDER BY created_at
                """,
                (item["id"],),
            ).fetchall()
            item["messages"] = [self._serialize_message(message) for message in messages]
        return item
