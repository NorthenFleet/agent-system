"""Step execution persistence for the command-center package."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import uuid
from contextlib import nullcontext
from datetime import timedelta
from typing import Any

from services.compensation_service import compensation_service
from services.decision_router_service import decision_router_service
from services.execution_evidence_service import execution_evidence_service
from services import deterministic_executor_service as deterministic
from services import mission_code_workspace_service as code_workspace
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
from services.agent_policy_service import AgentPolicyError, PolicyVersionChanged
from services.evidence_scope_policy import resolve_evidence_scope, context_binding_snapshot


class StepExecutionMixin:
    def _execution_enforcement(
        self,
        conn: sqlite3.Connection,
        step: dict[str, Any],
    ) -> dict[str, Any]:
        mode = os.getenv("COMMAND_CENTER_EVIDENCE_ENFORCEMENT", "pilot").strip().lower()
        if mode not in {"shadow", "pilot", "strict"}:
            mode = "shadow"
        workflow = conn.execute(
            """
            SELECT runtime, flow_key, highest_risk FROM workflow_runs
            WHERE mission_id=? AND plan_version=?
            """,
            (step["mission_id"], step["plan_version"]),
        ).fetchone()
        return resolve_evidence_scope(step, dict(workflow) if workflow else {}, {
            'mode': mode, 'deterministic_enforced': step.get('executor') in {deterministic.EXECUTOR, code_workspace.EXECUTOR}})

    def _current_evidence_binding(self, conn, step, *, rendered_context=None):
        mission = self._require_mission(conn, step['mission_id'])
        scope = step.get('evidence_scope') or {}
        errors = []
        if scope.get('project_id') != str(mission['project_id'] or ''):
            errors.append('receipt binding project differs from approved scope')
        row = conn.execute("SELECT * FROM mission_context_bindings WHERE mission_id=? AND plan_version=? AND step_id=? AND purpose='execution'",
                           (step['mission_id'], step['plan_version'], step['id'])).fetchone()
        if not row:
            return None, [*errors, 'receipt binding execution context is missing']
        if rendered_context is not None and context_binding_snapshot(rendered_context) != context_binding_snapshot(row):
            errors.append('receipt binding changed after context was rendered')
        receipt = (_loads(row['retrieval_health_json'], {}).get('agent_policy') or {}).get('receipt') or {}
        planning = context_binding_snapshot(conn.execute(
            "SELECT * FROM mission_context_bindings WHERE mission_id=? AND plan_version=? AND step_id='' AND purpose='planning'",
            (step['mission_id'], step['plan_version'])).fetchone())
        frozen = scope.get('planning_context')
        if not frozen or planning != frozen or not planning.get('context_pack_id') or planning.get('status') not in {'ready', 'empty'}:
            errors.append('receipt binding planning snapshot is missing or changed after approval')
        planned_policy = (frozen or {}).get('policy') or {}
        if not planned_policy.get('policy_version'):
            errors.append('receipt binding approved planning rule version is missing')
        for key in ('policy_version', 'manifest_sha256', 'common_sha256', 'native_projection_hashes', 'runtime_config_fingerprint'):
            if key in planned_policy and receipt.get(key) != planned_policy[key]:
                errors.append('receipt binding rule source differs from approved planning: ' + key)
        if not receipt.get('policy_version') or not re.fullmatch(r'[0-9a-f]{64}', str(receipt.get('policy_hash') or '')):
            errors.append('receipt binding has no verified rule version')
        if row['agent_id'] != step['agent_id'] or row['status'] not in {'ready', 'empty'} or not row['context_pack_id']:
            errors.append('receipt binding execution scope is unavailable')
        expected = {'mission_id': step['mission_id'], 'project_id': str(mission['project_id'] or ''),
            'plan_version': int(step['plan_version']), 'step_id': step['id'], 'work_run_id': step.get('work_run_id'),
            'binding_id': row['id'], 'context_pack_id': row['context_pack_id'],
            'context_pack_version': int(row['context_pack_version']),
            'policy_version': receipt.get('policy_version'), 'policy_hash': receipt.get('policy_hash')}
        return expected, errors

    def get_execution_receipt_binding(self, step_id, *, context_binding):
        """Worker captures the canonical binding BEFORE executing, never after a reply."""
        with self.connect() as conn:
            row = conn.execute('SELECT * FROM mission_steps WHERE id=?', (step_id,)).fetchone()
            if not row:
                raise CommandCenterError('receipt step not found')
            step = self._serialize_step(row)
            self._attach_plan_step_contract(conn, step)
            if not (step.get('evidence_scope') or {}).get('enforced'):
                return None
            if context_binding is None:
                raise PolicyVersionChanged('scoped execution has no rendered context binding')
            expected, errors = self._current_evidence_binding(conn, step, rendered_context=context_binding)
            if errors:
                raise PolicyVersionChanged('; '.join(errors))
            return expected

    @staticmethod
    def _record_fingerprint(*values: Any) -> str:
        payload = json.dumps(values, ensure_ascii=False, sort_keys=True, default=str)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _persist_execution_records(
        self,
        conn: sqlite3.Connection,
        *,
        step: sqlite3.Row,
        result: dict[str, Any],
        actor: str,
    ) -> None:
        mission_run = self._ensure_mission_run(conn, str(step["mission_id"]))
        binding = result.get('receipt_binding') if (result.get('execution_quality') or {}).get('scope_enforced') else None
        artifact_ids: dict[str, str] = {}
        for artifact in result.get("artifacts") or []:
            if not isinstance(artifact, dict):
                continue
            fingerprint = self._record_fingerprint(
                step["mission_id"],
                step["plan_version"],
                step["id"],
                artifact.get("artifact_type"),
                artifact.get("uri"),
                artifact.get("content_hash"),
            )
            artifact_id = f"artifact-{fingerprint[:20]}"
            conn.execute(
                """
                INSERT OR IGNORE INTO mission_artifacts
                (id, mission_id, mission_run_id, correlation_id,
                 plan_version, step_id, work_run_id,
                 artifact_type, title, uri, content_hash, fingerprint,
                 metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    artifact_id,
                    step["mission_id"],
                    mission_run["id"],
                    mission_run["correlation_id"],
                    step["plan_version"],
                    step["id"],
                    step["work_run_id"],
                    str(artifact.get("artifact_type") or "")[:120],
                    str(artifact.get("title") or "")[:500],
                    str(artifact.get("uri") or "")[:2000],
                    str(artifact.get("content_hash") or "")[:128],
                    fingerprint,
                    _json({**(artifact.get("metadata") or {}), **({'execution_binding': binding} if binding else {})}),
                    _iso(),
                ),
            )
            row = conn.execute(
                "SELECT id FROM mission_artifacts WHERE fingerprint=?",
                (fingerprint,),
            ).fetchone()
            if row:
                artifact_ids[str(artifact.get("artifact_key") or "")] = row["id"]

        for evidence in result.get("evidence") or []:
            if not isinstance(evidence, dict):
                continue
            artifact_id = artifact_ids.get(str(evidence.get('artifact_key') or ''))
            fingerprint = self._record_fingerprint(
                step["mission_id"],
                step["plan_version"],
                step["id"],
                evidence.get("evidence_type"),
                evidence.get("source_ref"),
                evidence.get("summary"),
                *([evidence.get('requirement_id'), artifact_id, binding] if binding else []),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO mission_evidence
                (id, mission_id, mission_run_id, correlation_id,
                 plan_version, step_id, artifact_id,
                 evidence_type, source_ref, summary, collected_by,
                 collected_at, confidence, fingerprint, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"evidence-{fingerprint[:20]}",
                    step["mission_id"],
                    mission_run["id"],
                    mission_run["correlation_id"],
                    step["plan_version"],
                    step["id"],
                    artifact_id,
                    str(evidence.get("evidence_type") or "")[:120],
                    str(evidence.get("source_ref") or "")[:2000],
                    str(evidence.get("summary") or "")[:4000],
                    actor,
                    _iso(),
                    float(evidence.get("confidence", 1.0)),
                    fingerprint,
                    _json({**(evidence.get("metadata") or {}), **({'execution_binding': binding,
                          'requirement_id': evidence.get('requirement_id')} if binding else {})}),
                ),
            )

        quality = result.get("execution_quality") or {}
        self._upsert_acceptance_gate(
            conn,
            mission_id=step["mission_id"],
            plan_version=int(step["plan_version"]),
            step_id=step["id"],
            gate_type="execution_evidence",
            quality=quality,
            actor=actor,
        )

    def _upsert_acceptance_gate(
        self,
        conn: sqlite3.Connection,
        *,
        mission_id: str,
        plan_version: int,
        step_id: str,
        gate_type: str,
        quality: dict[str, Any],
        actor: str,
    ) -> None:
        mission_run = self._ensure_mission_run(conn, mission_id)
        gate_id = "gate-" + self._record_fingerprint(
            mission_id, plan_version, step_id, gate_type
        )[:20]
        conn.execute(
            """
            INSERT INTO mission_acceptance_gates
            (id, mission_id, mission_run_id, correlation_id,
             plan_version, step_id, gate_type, mode, enforced,
             status, accepted, score, blockers_json, warnings_json, details_json,
             evaluated_by, evaluated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(mission_id, plan_version, step_id, gate_type)
            DO UPDATE SET
                mode=excluded.mode,
                enforced=excluded.enforced,
                status=excluded.status,
                accepted=excluded.accepted,
                score=excluded.score,
                blockers_json=excluded.blockers_json,
                warnings_json=excluded.warnings_json,
                details_json=excluded.details_json,
                evaluated_by=excluded.evaluated_by,
                evaluated_at=excluded.evaluated_at
            """,
            (
                gate_id,
                mission_id,
                mission_run["id"],
                mission_run["correlation_id"],
                int(plan_version),
                step_id or "",
                gate_type,
                str(quality.get("mode") or "shadow"),
                int(bool(quality.get("enforced"))),
                str(quality.get("status") or "blocked"),
                int(bool(quality.get("accepted"))),
                int(quality.get("score") or 0),
                _json(quality.get("blockers") or []),
                _json(quality.get("warnings") or []),
                _json(quality),
                actor,
                _iso(),
            ),
        )

    def _persist_effect_records(
        self,
        conn: sqlite3.Connection,
        *,
        step: sqlite3.Row,
        step_contract: dict[str, Any],
        result: dict[str, Any],
        next_status: str,
        actor: str,
    ) -> list[str]:
        effect_ids: list[str] = []
        mission = self._require_mission(conn, step["mission_id"])
        mission_run = self._ensure_mission_run(conn, step["mission_id"])
        for effect in result.get("side_effects") or []:
            fingerprint = self._record_fingerprint(
                step["mission_id"],
                step["plan_version"],
                step["id"],
                effect.get("effect_key"),
            )
            effect_id = f"effect-{fingerprint[:20]}"
            conn.execute(
                """
                INSERT INTO mission_effects
                (id, mission_id, mission_run_id, correlation_id, plan_version,
                 step_id, work_run_id, effect_key,
                 resource, action, status, idempotency_key, receipt_ref,
                 evidence_refs_json, metadata_json, fingerprint, reported_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(fingerprint) DO UPDATE SET
                    status=excluded.status,
                    receipt_ref=excluded.receipt_ref,
                    evidence_refs_json=excluded.evidence_refs_json,
                    metadata_json=excluded.metadata_json,
                    updated_at=excluded.updated_at
                """,
                (
                    effect_id,
                    step["mission_id"],
                    mission_run["id"],
                    mission_run["correlation_id"],
                    int(step["plan_version"]),
                    step["id"],
                    step["work_run_id"],
                    str(effect.get("effect_key") or "")[:160],
                    str(effect.get("resource") or "")[:500],
                    str(effect.get("action") or "")[:1000],
                    str(effect.get("status") or "unknown"),
                    str(effect.get("idempotency_key") or "")[:240],
                    str(effect.get("receipt_ref") or "")[:2000] or None,
                    _json(effect.get("evidence_refs") or []),
                    _json(effect.get("metadata") or {}),
                    fingerprint,
                    _iso(),
                    _iso(),
                ),
            )
            effect_ids.append(effect_id)
            if (
                next_status != "completed"
                and str(effect.get("status")) in {"applied", "unknown"}
            ):
                self._create_compensation_case(
                    conn,
                    mission=mission,
                    step=step,
                    step_contract=step_contract,
                    effect_id=effect_id,
                    effect=effect,
                    actor=actor,
                )
        return effect_ids

    def _create_compensation_case(
        self,
        conn: sqlite3.Connection,
        *,
        mission: sqlite3.Row,
        step: sqlite3.Row,
        step_contract: dict[str, Any],
        effect_id: str,
        effect: dict[str, Any],
        actor: str,
    ) -> sqlite3.Row:
        existing = conn.execute(
            "SELECT * FROM mission_compensations WHERE effect_id=?",
            (effect_id,),
        ).fetchone()
        if existing:
            return existing
        contract = compensation_service.compensation_contract(step_contract, effect)
        mission_run = self._ensure_mission_run(conn, mission["id"])
        compensation_id = f"compensation-{uuid.uuid4().hex[:12]}"
        conn.execute(
            """
            INSERT INTO mission_compensations
            (id, mission_id, mission_run_id, correlation_id, plan_version,
             step_id, effect_id, compensation_type,
             instructions, resource, contract_hash, idempotency_key, status,
             attempts, max_attempts, requested_at, result_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending_approval', 0, 1, ?, '{}', ?)
            """,
            (
                compensation_id,
                mission["id"],
                mission_run["id"],
                mission_run["correlation_id"],
                int(step["plan_version"]),
                step["id"],
                effect_id,
                contract["type"],
                contract["instructions"],
                contract["resource"],
                contract["contract_hash"],
                contract["idempotency_key"],
                _iso(),
                _iso(),
            ),
        )
        self._add_event(
            conn,
            mission["id"],
            "compensation_requested",
            mission["status"],
            mission["status"],
            actor,
            f"副作用状态为 {effect.get('status')}，等待补偿审批",
            {
                "compensation_id": compensation_id,
                "effect_id": effect_id,
                "step_id": step["id"],
                "resource": contract["resource"],
                "contract_hash": contract["contract_hash"],
            },
        )
        self._queue_notification(
            conn,
            mission=mission,
            text=(
                f"任务 {mission['id']} 检测到需要处理的副作用：\n"
                f"资源：{contract['resource']}\n"
                f"状态：{effect.get('status')}\n"
                f"补偿方案：{contract['instructions']}\n"
                f"补偿编号：{compensation_id}\n"
                "补偿不会自动执行，请在指挥中心审核。"
            ),
            event_key=f"compensation-request:{compensation_id}",
        )
        return conn.execute(
            "SELECT * FROM mission_compensations WHERE id=?",
            (compensation_id,),
        ).fetchone()

    def complete_step(
        self,
        step_id: str,
        *,
        result: dict[str, Any],
        success: bool,
        actor: str,
        lease_token: str,
        _connection=None,
        _policy_failure: AgentPolicyError | None = None,
    ) -> dict[str, Any]:
        with nullcontext(_connection) if _connection is not None else self.connect(immediate=True) as conn:
            step = conn.execute("SELECT * FROM mission_steps WHERE id=?", (step_id,)).fetchone()
            if not step:
                raise CommandCenterError(f"step not found: {step_id}")
            if step["task_type"] == "cluster_operation" and _connection is None:
                raise InvalidMissionTransition("cluster completion requires canonical fenced transaction")
            result = dict(result)
            result.pop("decision_shadow", None)
            result.pop("recovery_control", None)
            if _policy_failure is not None and (success or not isinstance(_policy_failure, AgentPolicyError)):
                raise CommandCenterError("invalid trusted policy failure")
            step_contract = self._serialize_step(step)
            self._attach_plan_step_contract(conn, step_contract)
            enforcement = self._execution_enforcement(conn, step_contract)
            scope_replan_detail = ''
            if enforcement.get('scope_enforced'):
                expected, errors = self._current_evidence_binding(conn, step_contract)
                enforcement = {**enforcement, 'expected_binding': expected, 'binding_errors': errors}
                if errors or (result.get('receipt_binding') is not None and result['receipt_binding'] != expected):
                    scope_replan_detail = '; '.join(errors) or 'receipt binding changed during execution'
            if step["executor"] in {deterministic.EXECUTOR, code_workspace.EXECUTOR}:
                enforcement = {**enforcement, "mode": "strict", "enforced": True}
            result = execution_evidence_service.enrich_result(
                step_contract,
                result,
                success=success,
                enforcement=enforcement,
            )
            result = compensation_service.enrich_execution_result(
                step_contract,
                result,
            )
            quality = result.get("execution_quality") or {}
            effect_quality = result.get("effect_quality") or {}
            semantic_accepted = bool(
                quality.get("business_outcome") == "succeeded"
                and not quality.get("hard_blockers")
            )
            effective_success = bool(
                success
                and semantic_accepted
                and (
                    not quality.get("enforced")
                    or quality.get("accepted")
                )
                and effect_quality.get("accepted", True)
            )
            max_attempts = max(1, int(step_contract.get("max_attempts") or 1))
            unsafe_effect = any(
                item.get("status") in {"applied", "unknown"}
                for item in (result.get("side_effects") or [])
            )
            # An omitted side-effect receipt is not proof that re-execution is safe.
            receipt_retry_safe = not unsafe_effect and step_contract.get("side_effect") is False
            retry_evidence = bool(
                success
                and semantic_accepted
                and quality.get("enforced")
                and not quality.get("accepted")
                and effect_quality.get("accepted", True)
                and receipt_retry_safe
                and int(step["attempt_count"] or 0) < max_attempts
            )
            retry_protocol = bool(
                success
                and result.get("protocol_error")
                and effect_quality.get("accepted", True)
                and receipt_retry_safe
                and int(step["attempt_count"] or 0) < max_attempts
            )
            observed = None
            recovery_enabled = self._recovery_enabled() or step["executor"] == deterministic.EXECUTOR
            if (decision_router_service.enabled() or recovery_enabled) and step["executor"] in {"openclaw", deterministic.EXECUTOR}:
                previous_row = conn.execute(
                    "SELECT metadata FROM mission_events WHERE mission_id=? AND event_key=?",
                    (step["mission_id"], f"decision-shadow:{step_id}:{step['plan_version']}:{int(step['attempt_count']) - 1}"),
                ).fetchone()
                previous = _loads(previous_row["metadata"], {}) if previous_row else None
                observed = decision_router_service.observe_result(
                    step_contract, result, accepted=effective_success, previous=previous,
                )
            if recovery_enabled and not effective_success and observed is not None:
                stop_reason = (
                    "effect_requires_inspection" if observed["action"] == "inspect" else
                    "repeated_failure" if observed["repeated_failure"] else
                    "attempt_budget_exhausted" if int(step["attempt_count"] or 0) >= max_attempts else ""
                )
                if stop_reason:
                    retry_evidence = retry_protocol = False
                    result["recovery_control"] = {"enforced": True, "requires_replan": True, "reason_code": stop_reason}
            if _policy_failure is not None or scope_replan_detail:
                retry_evidence = retry_protocol = False
                result["recovery_control"] = {"enforced": True, "requires_replan": True,
                                              "reason_code": "agent_policy_replan_required" if _policy_failure else "evidence_binding_replan_required",
                                              "detail": str(_policy_failure) if _policy_failure else scope_replan_detail}
            next_status = (
                "completed"
                if effective_success
                else "ready"
                if retry_evidence or retry_protocol
                else "failed"
            )
            result["completion_decision"] = {
                "executor_success": bool(success),
                "accepted": effective_success,
                "retry_scheduled": retry_evidence or retry_protocol,
                "attempt": int(step["attempt_count"] or 0),
                "max_attempts": max_attempts,
                "receipt_retry_safe": receipt_retry_safe,
                "enforcement": enforcement,
                "effect_quality": effect_quality,
            }
            cursor = conn.execute(
                """
                UPDATE mission_steps
                SET status=?, result_json=?, lease_owner=NULL, lease_token=NULL,
                    lease_expires_at=NULL,
                    completed_at=?, updated_at=?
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
                    next_status,
                    _json(result),
                    _iso() if next_status in {"completed", "failed"} else None,
                    _iso(),
                    step_id,
                    str(lease_token or ""),
                    _iso(),
                ),
            )
            if cursor.rowcount != 1:
                raise InvalidMissionTransition(
                    f"stale or cancelled step completion rejected: {step_id}"
                )
            if observed is not None:
                result["decision_shadow"] = observed
                self._add_event(
                    conn, step["mission_id"], "decision_shadow_observed", "running", "running",
                    "decision-router", "影子建议：" + observed["detail"], observed,
                    event_key=f"decision-shadow:{step_id}:{step['plan_version']}:{step['attempt_count']}",
                )
            self._persist_execution_records(
                conn,
                step=step,
                result=result,
                actor=actor,
            )
            effect_ids = self._persist_effect_records(
                conn,
                step=step,
                step_contract=step_contract,
                result=result,
                next_status=next_status,
                actor=actor,
            )
            result["effect_ids"] = effect_ids
            conn.execute(
                "UPDATE mission_steps SET result_json=? WHERE id=?",
                (_json(result), step_id),
            )
            event_type = (
                "step_completed"
                if next_status == "completed"
                else "step_evidence_retry_scheduled"
                if retry_evidence or retry_protocol
                else "step_effect_rejected"
                if success and not effect_quality.get("accepted", True)
                else "step_evidence_rejected"
                if success
                else "step_failed"
            )
            self._add_event(
                conn,
                step["mission_id"],
                event_type,
                "running",
                "running",
                actor,
                step["title"],
                {
                    "step_id": step_id,
                    "result": result,
                    "next_step_status": next_status,
                },
            )
            self._sync_mission_ledger_safe(conn, step["mission_id"])
            updated_step = self._serialize_step(
                conn.execute("SELECT * FROM mission_steps WHERE id=?", (step_id,)).fetchone()
            )
            self._attach_plan_step_contract(conn, updated_step)
            self._attach_step_delivery_records(conn, updated_step)
            return updated_step

    def _evaluate_delivery_gate(
        self,
        conn: sqlite3.Connection,
        mission: sqlite3.Row,
        *,
        actor: str,
    ) -> dict[str, Any]:
        steps = conn.execute(
            """
            SELECT * FROM mission_steps
            WHERE mission_id=? AND plan_version=? ORDER BY order_index
            """,
            (mission["id"], mission["plan_version"]),
        ).fetchall()
        contracts = [self._serialize_step(row) for row in steps]
        for contract in contracts:
            self._attach_plan_step_contract(conn, contract)
        scopes = [self._execution_enforcement(conn, contract) for contract in contracts]
        sample_step = contracts[0] if contracts else {
            "mission_id": mission["id"],
            "plan_version": mission["plan_version"],
        }
        enforcement = self._execution_enforcement(conn, sample_step)
        any_enforced = any(scope['enforced'] for scope in scopes) or enforcement['enforced']
        if any(scope['mode'] == 'strict' for scope in scopes):
            enforcement = {**enforcement, 'mode': 'strict'}
        elif any(scope.get('scope_enforced') for scope in scopes):
            enforcement = {**enforcement, 'mode': 'pilot'}
        gate_rows = conn.execute(
            """
            SELECT * FROM mission_acceptance_gates
            WHERE mission_id=? AND plan_version=?
              AND gate_type='execution_evidence' AND step_id!=''
            """,
            (mission["id"], mission["plan_version"]),
        ).fetchall()
        by_step = {row["step_id"]: row for row in gate_rows}
        blockers: list[str] = []
        warnings: list[str] = []
        for contract, scope in zip(contracts, scopes):
            gate = by_step.get(contract["id"])
            findings = []
            if not gate:
                findings.append(f"步骤 {contract['title']} 缺少执行验收记录")
            elif not bool(gate["accepted"]):
                findings.append(f"步骤 {contract['title']} 未通过执行验收")
            hard = bool(gate and _loads(gate['details_json'], {}).get('hard_blockers'))
            if scope.get('scope_enforced'):
                if contract['status'] != 'completed':
                    findings.append(f"步骤 {contract['title']} 尚未完成")
                else:
                    expected, errors = self._current_evidence_binding(conn, contract)
                    refreshed = execution_evidence_service.evaluate(contract, contract.get('result') or {}, success=True,
                        enforcement={**scope, 'expected_binding': expected, 'binding_errors': errors})
                    findings.extend(refreshed.get('blockers') or [])
            (blockers if scope['enforced'] or hard else warnings).extend(findings)

        artifact_count = conn.execute(
            """
            SELECT COUNT(*) AS count FROM mission_artifacts
            WHERE mission_id=? AND plan_version=?
            """,
            (mission["id"], mission["plan_version"]),
        ).fetchone()["count"]
        evidence_count = conn.execute(
            """
            SELECT COUNT(*) AS count FROM mission_evidence
            WHERE mission_id=? AND plan_version=?
            """,
            (mission["id"], mission["plan_version"]),
        ).fetchone()["count"]
        if steps and not artifact_count:
            (blockers if any_enforced else warnings).append("任务没有持久化交付物")
        if steps and not evidence_count:
            (blockers if any_enforced else warnings).append("任务没有持久化执行证据")
        unresolved_compensations = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM mission_compensations
            WHERE mission_id=? AND plan_version=? AND status!='completed'
            """,
            (mission["id"], mission["plan_version"]),
        ).fetchone()["count"]
        if unresolved_compensations:
            blockers.append(
                f"任务存在 {unresolved_compensations} 个未完成的副作用补偿"
            )
        gate_enforced = bool(any_enforced or blockers or unresolved_compensations)
        quality = {
            "status": "blocked" if blockers else "warning" if warnings else "pass",
            "score": max(0, 100 - len(blockers) * 30 - len(warnings) * 8),
            "mode": enforcement["mode"],
            "enforced": gate_enforced,
            "scope_policy_versions": sorted({scope['policy_version'] for scope in scopes if scope.get('policy_version')}),
            "accepted": not blockers,
            "blockers": blockers,
            "warnings": warnings,
            "artifact_count": int(artifact_count),
            "evidence_count": int(evidence_count),
            "step_gate_count": len(gate_rows),
            "step_count": len(steps),
            "unresolved_compensations": int(unresolved_compensations),
            "checked_rules": [
                "all-step-gates",
                "mission-artifacts",
                "mission-evidence",
                "side-effect-compensation",
            ],
        }
        self._upsert_acceptance_gate(
            conn,
            mission_id=mission["id"],
            plan_version=int(mission["plan_version"]),
            step_id="",
            gate_type="delivery_evidence",
            quality=quality,
            actor=actor,
        )
        return quality

    def get_delivery_evidence(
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
            artifacts = [
                self._serialize_artifact(row)
                for row in conn.execute(
                    """
                    SELECT * FROM mission_artifacts
                    WHERE mission_id=? AND plan_version=? ORDER BY created_at, id
                    """,
                    (mission_id, mission["plan_version"]),
                ).fetchall()
            ]
            evidence = [
                self._serialize_evidence(row)
                for row in conn.execute(
                    """
                    SELECT * FROM mission_evidence
                    WHERE mission_id=? AND plan_version=? ORDER BY collected_at, id
                    """,
                    (mission_id, mission["plan_version"]),
                ).fetchall()
            ]
            gates = [
                self._serialize_acceptance_gate(row)
                for row in conn.execute(
                    """
                    SELECT * FROM mission_acceptance_gates
                    WHERE mission_id=? AND plan_version=? ORDER BY step_id, gate_type
                    """,
                    (mission_id, mission["plan_version"]),
                ).fetchall()
            ]
            effects = [
                self._serialize_effect(row)
                for row in conn.execute(
                    """
                    SELECT * FROM mission_effects
                    WHERE mission_id=? AND plan_version=? ORDER BY reported_at, id
                    """,
                    (mission_id, mission["plan_version"]),
                ).fetchall()
            ]
            compensations = [
                self._serialize_compensation(row)
                for row in conn.execute(
                    """
                    SELECT * FROM mission_compensations
                    WHERE mission_id=? AND plan_version=? ORDER BY requested_at, id
                    """,
                    (mission_id, mission["plan_version"]),
                ).fetchall()
            ]
            return {
                "mission_id": mission_id,
                "mission_run_id": mission_run["id"],
                "correlation_id": mission_run["correlation_id"],
                "plan_version": int(mission["plan_version"]),
                "artifacts": artifacts,
                "evidence": evidence,
                "acceptance_gates": gates,
                "effects": effects,
                "compensations": compensations,
                "summary": {
                    "artifact_count": len(artifacts),
                    "evidence_count": len(evidence),
                    "gate_count": len(gates),
                    "blocked_gates": sum(
                        1 for gate in gates if gate["enforced"] and not gate["accepted"]
                    ),
                    "effect_count": len(effects),
                    "unresolved_compensations": sum(
                        1 for item in compensations if item["status"] != "completed"
                    ),
                },
            }

    def claim_evaluation_mission(self, owner: str, *, lease_seconds: int = 300) -> dict[str, Any] | None:
        with self.connect(immediate=True) as conn:
            missions = conn.execute(
                self.repository.claim_query(
                    """
                SELECT * FROM orchestration_missions
                WHERE status IN ('running', 'evaluating')
                  AND (lease_expires_at IS NULL OR lease_expires_at <= ? OR lease_owner=?)
                ORDER BY updated_at
                    """
                ),
                (_iso(), owner),
            ).fetchall()
            for mission in missions:
                counts = {
                    row["status"]: row["count"]
                    for row in conn.execute(
                        """
                        SELECT status, COUNT(*) AS count FROM mission_steps
                        WHERE mission_id=? AND plan_version=?
                        GROUP BY status
                        """,
                        (mission["id"], mission["plan_version"]),
                    ).fetchall()
                }
                if counts.get("failed"):
                    if mission["status"] != "waiting_feedback":
                        failure = conn.execute(
                            "SELECT title, result_json FROM mission_steps WHERE mission_id=? AND plan_version=? AND status='failed' ORDER BY order_index LIMIT 1",
                            (mission["id"], mission["plan_version"]),
                        ).fetchone()
                        result = _loads(failure["result_json"], {}) if failure else {}
                        reasons = ((result.get("completion_decision") or {}).get("effect_quality") or {}).get("blockers") or []
                        reasons = list(reasons) + list((result.get("execution_quality") or {}).get("blockers") or [])
                        reason = "；".join(reasons) or str(result.get("error") or (result.get("structured_output") or {}).get("summary") or "请检查步骤执行记录")
                        failure_message = f"{failure['title'] if failure else '执行步骤'}：{reason}"[:4000]
                        previous = mission["status"]
                        conn.execute(
                            """
                            UPDATE orchestration_missions
                            SET status='waiting_feedback', last_error=?,
                                lease_owner=NULL, lease_expires_at=NULL, updated_at=?
                            WHERE id=?
                            """,
                            (failure_message, _iso(), mission["id"]),
                        )
                        self._add_event(
                            conn,
                            mission["id"],
                            "mission_blocked",
                            previous,
                            "waiting_feedback",
                            "command-center",
                            failure_message,
                            {"counts": counts},
                        )
                        updated = self._require_mission(conn, mission["id"])
                        self._queue_notification(
                            conn,
                            mission=updated,
                            text=(
                                f"任务 {mission['id']} 执行遇到阻塞。"
                                "请在指挥中心查看失败步骤并回复补充意见，擎天柱会继续推进。"
                            ),
                            event_key=f"blocked:{mission['id']}:{updated['updated_at']}",
                        )
                    continue
                if counts and sum(counts.values()) == counts.get("completed", 0):
                    delivery_gate = self._evaluate_delivery_gate(
                        conn,
                        mission,
                        actor=owner,
                    )
                    if delivery_gate["enforced"] and not delivery_gate["accepted"]:
                        conn.execute(
                            """
                            UPDATE orchestration_missions
                            SET status='waiting_feedback', last_error=?,
                                lease_owner=NULL, lease_expires_at=NULL, updated_at=?
                            WHERE id=?
                            """,
                            (
                                "；".join(delivery_gate["blockers"])[:4000],
                                _iso(),
                                mission["id"],
                            ),
                        )
                        self._add_event(
                            conn,
                            mission["id"],
                            "delivery_evidence_rejected",
                            mission["status"],
                            "waiting_feedback",
                            owner,
                            "；".join(delivery_gate["blockers"])[:1000],
                            {"delivery_gate": delivery_gate},
                        )
                        continue
                    conn.execute(
                        """
                        UPDATE orchestration_missions
                        SET status='evaluating', lease_owner=?, lease_expires_at=?, updated_at=?
                        WHERE id=?
                        """,
                        (
                            owner,
                            _iso(_now() + timedelta(seconds=max(lease_seconds, 60))),
                            _iso(),
                            mission["id"],
                        ),
                    )
                    self._add_event(
                        conn,
                        mission["id"],
                        "evaluation_started",
                        mission["status"],
                        "evaluating",
                        owner,
                        "All steps completed; Optimus is evaluating the outcome",
                        {},
                    )
                    return self._serialize_mission(
                        conn,
                        self._require_mission(conn, mission["id"]),
                    )
            return None
