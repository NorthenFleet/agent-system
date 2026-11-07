"""Schema bootstrap for the command-center package."""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

from services.command_center.common import (
    COMMAND_CENTER_REQUIRED_TABLES,
    TERMINAL_MISSION_STATES,
    _iso,
    _loads,
)
from services.command_center.errors import CommandCenterError


class SchemaMixin:
    def ensure_schema(self) -> None:
        if not self.repository.capabilities.runtime_schema_management:
            with self.connect() as conn:
                missing = [
                    table
                    for table in COMMAND_CENTER_REQUIRED_TABLES
                    if not self.repository.table_exists(conn, table)
                ]
            if missing:
                raise CommandCenterError(
                    "Command Center schema is not migrated; missing tables: "
                    + ", ".join(missing)
                    + ". Run Alembic upgrade head before starting the service."
                )
            return
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS command_conversations (
                    id TEXT PRIMARY KEY,
                    channel TEXT NOT NULL,
                    external_conversation_id TEXT NOT NULL,
                    user_external_id TEXT,
                    owner_user_id TEXT,
                    profile_user_id TEXT,
                    status TEXT NOT NULL DEFAULT 'active',
                    metadata TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(channel, external_conversation_id)
                );

                CREATE TABLE IF NOT EXISTS command_messages (
                    id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    mission_id TEXT,
                    direction TEXT NOT NULL,
                    external_message_id TEXT,
                    reply_to_external_message_id TEXT,
                    sender_id TEXT,
                    content TEXT NOT NULL,
                    message_type TEXT NOT NULL DEFAULT 'text',
                    intent_type TEXT NOT NULL DEFAULT '',
                    intent_confidence REAL NOT NULL DEFAULT 0,
                    intent_reason TEXT NOT NULL DEFAULT '',
                    execution_requested INTEGER NOT NULL DEFAULT 0,
                    routing_status TEXT NOT NULL DEFAULT '',
                    target_agent_id TEXT NOT NULL DEFAULT 'optimus',
                    resolved_project_id TEXT,
                    reply_to_command_message_id TEXT,
                    metadata TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(conversation_id) REFERENCES command_conversations(id)
                );

                CREATE TABLE IF NOT EXISTS command_external_user_bindings (
                    id TEXT PRIMARY KEY,
                    channel TEXT NOT NULL,
                    external_user_id TEXT NOT NULL,
                    internal_user_id TEXT NOT NULL,
                    profile_user_id TEXT NOT NULL,
                    display_name TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(channel, external_user_id)
                );

                CREATE INDEX IF NOT EXISTS idx_command_external_user_bindings_user
                    ON command_external_user_bindings(internal_user_id, status);

                CREATE TABLE IF NOT EXISTS orchestration_missions (
                    id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    source_message_id TEXT,
                    title TEXT NOT NULL,
                    objective TEXT NOT NULL,
                    status TEXT NOT NULL,
                    priority TEXT NOT NULL DEFAULT 'normal',
                    project_id TEXT,
                    mission_type TEXT,
                    requested_by TEXT,
                    owner_user_id TEXT,
                    plan_version INTEGER NOT NULL DEFAULT 0,
                    current_step_id TEXT,
                    requires_approval INTEGER NOT NULL DEFAULT 1,
                    approval_status TEXT NOT NULL DEFAULT 'pending',
                    last_error TEXT,
                    context_json TEXT NOT NULL DEFAULT '{}',
                    lease_owner TEXT,
                    lease_expires_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT,
                    FOREIGN KEY(conversation_id) REFERENCES command_conversations(id),
                    FOREIGN KEY(source_message_id) REFERENCES command_messages(id)
                );

                CREATE INDEX IF NOT EXISTS idx_command_missions_status
                    ON orchestration_missions(status, updated_at);
                CREATE INDEX IF NOT EXISTS idx_command_missions_conversation
                    ON orchestration_missions(conversation_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS mission_runs (
                    id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL UNIQUE,
                    correlation_id TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL,
                    active_plan_version INTEGER NOT NULL DEFAULT 0,
                    workflow_run_id TEXT,
                    outcome TEXT NOT NULL DEFAULT '',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    ended_at TEXT,
                    FOREIGN KEY(mission_id) REFERENCES orchestration_missions(id)
                );

                CREATE INDEX IF NOT EXISTS idx_mission_runs_status
                    ON mission_runs(status, updated_at);

                CREATE TABLE IF NOT EXISTS mission_plan_versions (
                    id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    summary TEXT NOT NULL,
                    rationale TEXT,
                    risk_level TEXT NOT NULL DEFAULT 'medium',
                    raw_plan TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_by_agent_id TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(mission_id) REFERENCES orchestration_missions(id),
                    UNIQUE(mission_id, version)
                );

                CREATE TABLE IF NOT EXISTS mission_steps (
                    id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL,
                    plan_version INTEGER NOT NULL,
                    order_index INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT,
                    task_type TEXT NOT NULL DEFAULT 'general',
                    agent_id TEXT NOT NULL DEFAULT 'optimus',
                    executor TEXT NOT NULL DEFAULT 'openclaw',
                    status TEXT NOT NULL DEFAULT 'draft',
                    dependencies_json TEXT NOT NULL DEFAULT '[]',
                    input_json TEXT NOT NULL DEFAULT '{}',
                    result_json TEXT NOT NULL DEFAULT '{}',
                    work_run_id TEXT,
                    lease_owner TEXT,
                    lease_token TEXT,
                    lease_expires_at TEXT,
                    started_at TEXT,
                    completed_at TEXT,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(mission_id) REFERENCES orchestration_missions(id),
                    UNIQUE(mission_id, plan_version, order_index)
                );

                CREATE INDEX IF NOT EXISTS idx_mission_steps_ready
                    ON mission_steps(status, lease_expires_at, updated_at);

                CREATE TABLE IF NOT EXISTS mission_step_approvals (
                    id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL,
                    plan_version INTEGER NOT NULL,
                    step_id TEXT NOT NULL,
                    request_version INTEGER NOT NULL,
                    risk_class TEXT NOT NULL,
                    action_summary TEXT NOT NULL,
                    contract_hash TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    requested_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    decided_at TEXT,
                    decided_by TEXT,
                    comment TEXT,
                    consumed_at TEXT,
                    FOREIGN KEY(mission_id) REFERENCES orchestration_missions(id),
                    FOREIGN KEY(step_id) REFERENCES mission_steps(id),
                    UNIQUE(step_id, request_version)
                );

                CREATE INDEX IF NOT EXISTS idx_mission_step_approvals_pending
                    ON mission_step_approvals(mission_id, plan_version, status, expires_at);

                CREATE TABLE IF NOT EXISTS mission_effects (
                    id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL,
                    mission_run_id TEXT,
                    correlation_id TEXT,
                    plan_version INTEGER NOT NULL,
                    step_id TEXT NOT NULL,
                    work_run_id TEXT,
                    effect_key TEXT NOT NULL,
                    resource TEXT NOT NULL,
                    action TEXT NOT NULL,
                    status TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    receipt_ref TEXT,
                    evidence_refs_json TEXT NOT NULL DEFAULT '[]',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    fingerprint TEXT NOT NULL UNIQUE,
                    reported_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(mission_id) REFERENCES orchestration_missions(id),
                    FOREIGN KEY(step_id) REFERENCES mission_steps(id)
                );

                CREATE INDEX IF NOT EXISTS idx_mission_effects_scope
                    ON mission_effects(mission_id, plan_version, step_id, status);

                CREATE TABLE IF NOT EXISTS mission_compensations (
                    id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL,
                    mission_run_id TEXT,
                    correlation_id TEXT,
                    plan_version INTEGER NOT NULL,
                    step_id TEXT NOT NULL,
                    effect_id TEXT NOT NULL UNIQUE,
                    compensation_type TEXT NOT NULL,
                    instructions TEXT NOT NULL,
                    resource TEXT NOT NULL,
                    contract_hash TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL DEFAULT 'pending_approval',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 1,
                    requested_at TEXT NOT NULL,
                    approved_at TEXT,
                    approved_by TEXT,
                    approval_comment TEXT,
                    authorization_expires_at TEXT,
                    lease_owner TEXT,
                    lease_token TEXT,
                    lease_expires_at TEXT,
                    result_json TEXT NOT NULL DEFAULT '{}',
                    last_error TEXT,
                    started_at TEXT,
                    completed_at TEXT,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(mission_id) REFERENCES orchestration_missions(id),
                    FOREIGN KEY(step_id) REFERENCES mission_steps(id),
                    FOREIGN KEY(effect_id) REFERENCES mission_effects(id)
                );

                CREATE INDEX IF NOT EXISTS idx_mission_compensations_pending
                    ON mission_compensations(status, lease_expires_at, requested_at);

                CREATE TABLE IF NOT EXISTS mission_approvals (
                    id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL,
                    plan_version INTEGER NOT NULL,
                    decision TEXT NOT NULL DEFAULT 'pending',
                    requested_at TEXT NOT NULL,
                    decided_at TEXT,
                    decided_by TEXT,
                    comment TEXT,
                    external_message_id TEXT,
                    FOREIGN KEY(mission_id) REFERENCES orchestration_missions(id),
                    UNIQUE(mission_id, plan_version)
                );

                CREATE TABLE IF NOT EXISTS mission_events (
                    id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    from_status TEXT,
                    to_status TEXT,
                    actor TEXT,
                    detail TEXT,
                    event_key TEXT,
                    metadata TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(mission_id) REFERENCES orchestration_missions(id)
                );

                CREATE INDEX IF NOT EXISTS idx_mission_events_mission
                    ON mission_events(mission_id, created_at);

                CREATE TABLE IF NOT EXISTS mission_context_bindings (
                    id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL,
                    plan_version INTEGER NOT NULL,
                    step_id TEXT NOT NULL DEFAULT '',
                    purpose TEXT NOT NULL,
                    agent_id TEXT NOT NULL DEFAULT 'optimus',
                    context_pack_id TEXT,
                    context_pack_version INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'pending',
                    query TEXT NOT NULL DEFAULT '',
                    summary TEXT,
                    item_count INTEGER NOT NULL DEFAULT 0,
                    citation_count INTEGER NOT NULL DEFAULT 0,
                    source_types_json TEXT NOT NULL DEFAULT '[]',
                    citations_json TEXT NOT NULL DEFAULT '[]',
                    retrieval_health_json TEXT NOT NULL DEFAULT '{}',
                    error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(mission_id) REFERENCES orchestration_missions(id),
                    UNIQUE(mission_id, plan_version, step_id, purpose)
                );

                CREATE INDEX IF NOT EXISTS idx_mission_context_bindings_scope
                    ON mission_context_bindings(mission_id, plan_version, purpose, step_id);

                CREATE TABLE IF NOT EXISTS workflow_runs (
                    id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL,
                    mission_run_id TEXT,
                    correlation_id TEXT,
                    plan_version INTEGER NOT NULL,
                    runtime TEXT NOT NULL,
                    flow_key TEXT NOT NULL DEFAULT 'general',
                    highest_risk TEXT NOT NULL DEFAULT 'L1',
                    selection_reason TEXT NOT NULL DEFAULT '',
                    thread_id TEXT NOT NULL,
                    checkpoint_namespace TEXT NOT NULL DEFAULT 'pilot',
                    status TEXT NOT NULL,
                    input_json TEXT NOT NULL DEFAULT '{}',
                    state_json TEXT NOT NULL DEFAULT '{}',
                    resume_payload_json TEXT NOT NULL DEFAULT '{}',
                    checkpoint_json TEXT NOT NULL DEFAULT '{}',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    next_attempt_at TEXT NOT NULL,
                    lease_owner TEXT,
                    lease_token TEXT,
                    lease_expires_at TEXT,
                    last_error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT,
                    FOREIGN KEY(mission_id) REFERENCES orchestration_missions(id),
                    UNIQUE(mission_id, plan_version)
                );

                CREATE INDEX IF NOT EXISTS idx_workflow_runs_pending
                    ON workflow_runs(runtime, status, next_attempt_at, lease_expires_at);

                CREATE TABLE IF NOT EXISTS mission_artifacts (
                    id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL,
                    mission_run_id TEXT,
                    correlation_id TEXT,
                    plan_version INTEGER NOT NULL,
                    step_id TEXT NOT NULL,
                    work_run_id TEXT,
                    artifact_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    uri TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    fingerprint TEXT NOT NULL UNIQUE,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(mission_id) REFERENCES orchestration_missions(id),
                    FOREIGN KEY(step_id) REFERENCES mission_steps(id)
                );

                CREATE INDEX IF NOT EXISTS idx_mission_artifacts_scope
                    ON mission_artifacts(mission_id, plan_version, step_id, created_at);

                CREATE TABLE IF NOT EXISTS mission_evidence (
                    id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL,
                    mission_run_id TEXT,
                    correlation_id TEXT,
                    plan_version INTEGER NOT NULL,
                    step_id TEXT NOT NULL,
                    artifact_id TEXT,
                    evidence_type TEXT NOT NULL,
                    source_ref TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    collected_by TEXT NOT NULL,
                    collected_at TEXT NOT NULL,
                    confidence REAL NOT NULL DEFAULT 1,
                    fingerprint TEXT NOT NULL UNIQUE,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    FOREIGN KEY(mission_id) REFERENCES orchestration_missions(id),
                    FOREIGN KEY(step_id) REFERENCES mission_steps(id),
                    FOREIGN KEY(artifact_id) REFERENCES mission_artifacts(id)
                );

                CREATE INDEX IF NOT EXISTS idx_mission_evidence_scope
                    ON mission_evidence(mission_id, plan_version, step_id, evidence_type);

                CREATE TABLE IF NOT EXISTS mission_acceptance_gates (
                    id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL,
                    mission_run_id TEXT,
                    correlation_id TEXT,
                    plan_version INTEGER NOT NULL,
                    step_id TEXT NOT NULL DEFAULT '',
                    gate_type TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    enforced INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    accepted INTEGER NOT NULL DEFAULT 0,
                    score INTEGER NOT NULL DEFAULT 0,
                    blockers_json TEXT NOT NULL DEFAULT '[]',
                    warnings_json TEXT NOT NULL DEFAULT '[]',
                    details_json TEXT NOT NULL DEFAULT '{}',
                    evaluated_by TEXT NOT NULL,
                    evaluated_at TEXT NOT NULL,
                    FOREIGN KEY(mission_id) REFERENCES orchestration_missions(id),
                    UNIQUE(mission_id, plan_version, step_id, gate_type)
                );

                CREATE INDEX IF NOT EXISTS idx_mission_acceptance_scope
                    ON mission_acceptance_gates(mission_id, plan_version, status, enforced);

                CREATE TABLE IF NOT EXISTS notification_outbox (
                    id TEXT PRIMARY KEY,
                    mission_id TEXT,
                    conversation_id TEXT,
                    command_message_id TEXT,
                    channel TEXT NOT NULL,
                    account_id TEXT NOT NULL DEFAULT 'optimus',
                    target TEXT NOT NULL,
                    message_text TEXT NOT NULL,
                    reply_to TEXT,
                    status TEXT NOT NULL DEFAULT 'pending',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    next_attempt_at TEXT NOT NULL,
                    locked_at TEXT,
                    lock_owner TEXT,
                    last_error TEXT,
                    payload TEXT NOT NULL DEFAULT '{}',
                    idempotency_key TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    sent_at TEXT,
                    FOREIGN KEY(mission_id) REFERENCES orchestration_missions(id),
                    FOREIGN KEY(conversation_id) REFERENCES command_conversations(id),
                    FOREIGN KEY(command_message_id) REFERENCES command_messages(id),
                    UNIQUE(idempotency_key)
                );

                CREATE INDEX IF NOT EXISTS idx_notification_outbox_pending
                    ON notification_outbox(status, next_attempt_at);

                CREATE TABLE IF NOT EXISTS notification_deliveries (
                    id TEXT PRIMARY KEY,
                    outbox_id TEXT NOT NULL,
                    attempt INTEGER NOT NULL,
                    success INTEGER NOT NULL,
                    external_message_id TEXT,
                    response TEXT,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(outbox_id) REFERENCES notification_outbox(id)
                );

                CREATE TABLE IF NOT EXISTS command_center_workers (
                    id TEXT PRIMARY KEY,
                    role TEXT NOT NULL DEFAULT 'orchestrator',
                    state TEXT NOT NULL DEFAULT 'running',
                    started_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    stopped_at TEXT,
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE INDEX IF NOT EXISTS idx_command_center_workers_live
                    ON command_center_workers(state, last_seen_at);

                CREATE TABLE IF NOT EXISTS agent_teams (
                    id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL,
                    generation INTEGER NOT NULL DEFAULT 1,
                    name TEXT NOT NULL,
                    leader_agent_id TEXT NOT NULL DEFAULT 'optimus',
                    status TEXT NOT NULL DEFAULT 'forming',
                    policy_version TEXT NOT NULL DEFAULT 'agent-team-v1',
                    max_members INTEGER NOT NULL DEFAULT 8,
                    max_parallel_tasks INTEGER NOT NULL DEFAULT 4,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT,
                    FOREIGN KEY(mission_id) REFERENCES orchestration_missions(id),
                    UNIQUE(mission_id, generation)
                );

                CREATE UNIQUE INDEX IF NOT EXISTS idx_agent_teams_one_active
                    ON agent_teams(mission_id)
                    WHERE status NOT IN ('completed', 'failed', 'cancelled');

                CREATE TABLE IF NOT EXISTS agent_team_roles (
                    id TEXT PRIMARY KEY,
                    team_id TEXT NOT NULL,
                    role_key TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    capabilities_json TEXT NOT NULL DEFAULT '[]',
                    required_tools_json TEXT NOT NULL DEFAULT '[]',
                    min_instances INTEGER NOT NULL DEFAULT 0,
                    max_instances INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'active',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(team_id) REFERENCES agent_teams(id),
                    UNIQUE(team_id, role_key)
                );

                CREATE TABLE IF NOT EXISTS agent_instances (
                    id TEXT PRIMARY KEY,
                    team_id TEXT NOT NULL,
                    role_id TEXT NOT NULL,
                    instance_key TEXT NOT NULL,
                    base_agent_id TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'starting',
                    capacity INTEGER NOT NULL DEFAULT 1,
                    active_claims INTEGER NOT NULL DEFAULT 0,
                    context_thread_id TEXT,
                    context_pack_id TEXT,
                    last_seen_at TEXT,
                    failure_count INTEGER NOT NULL DEFAULT 0,
                    circuit_open_until TEXT,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    stopped_at TEXT,
                    FOREIGN KEY(team_id) REFERENCES agent_teams(id),
                    FOREIGN KEY(role_id) REFERENCES agent_team_roles(id),
                    UNIQUE(team_id, instance_key)
                );

                CREATE INDEX IF NOT EXISTS idx_agent_instances_schedulable
                    ON agent_instances(team_id, status, active_claims, last_seen_at);

                CREATE TABLE IF NOT EXISTS shared_tasks (
                    id TEXT PRIMARY KEY,
                    team_id TEXT NOT NULL,
                    mission_id TEXT NOT NULL,
                    mission_step_id TEXT,
                    task_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    objective TEXT NOT NULL,
                    task_type TEXT NOT NULL DEFAULT 'general',
                    status TEXT NOT NULL DEFAULT 'draft',
                    priority INTEGER NOT NULL DEFAULT 50,
                    risk_class TEXT NOT NULL DEFAULT 'L1',
                    dependencies_json TEXT NOT NULL DEFAULT '[]',
                    required_capabilities_json TEXT NOT NULL DEFAULT '[]',
                    required_tools_json TEXT NOT NULL DEFAULT '[]',
                    input_contract_json TEXT NOT NULL DEFAULT '{}',
                    output_contract_json TEXT NOT NULL DEFAULT '{}',
                    acceptance_criteria_json TEXT NOT NULL DEFAULT '[]',
                    evidence_required_json TEXT NOT NULL DEFAULT '[]',
                    max_claims INTEGER NOT NULL DEFAULT 3,
                    idempotency_key TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT,
                    FOREIGN KEY(team_id) REFERENCES agent_teams(id),
                    FOREIGN KEY(mission_id) REFERENCES orchestration_missions(id),
                    FOREIGN KEY(mission_step_id) REFERENCES mission_steps(id),
                    UNIQUE(team_id, task_key),
                    UNIQUE(team_id, idempotency_key)
                );

                CREATE INDEX IF NOT EXISTS idx_shared_tasks_queue
                    ON shared_tasks(team_id, status, priority, updated_at);

                CREATE TABLE IF NOT EXISTS shared_task_dependencies (
                    id TEXT PRIMARY KEY,
                    team_id TEXT NOT NULL,
                    shared_task_id TEXT NOT NULL,
                    depends_on_task_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(team_id) REFERENCES agent_teams(id),
                    FOREIGN KEY(shared_task_id) REFERENCES shared_tasks(id),
                    FOREIGN KEY(depends_on_task_id) REFERENCES shared_tasks(id),
                    UNIQUE(shared_task_id, depends_on_task_id),
                    CHECK(shared_task_id <> depends_on_task_id)
                );

                CREATE INDEX IF NOT EXISTS idx_shared_task_dependencies_ready
                    ON shared_task_dependencies(team_id, shared_task_id, depends_on_task_id);

                CREATE TABLE IF NOT EXISTS task_claims (
                    id TEXT PRIMARY KEY,
                    team_id TEXT NOT NULL,
                    shared_task_id TEXT NOT NULL,
                    agent_instance_id TEXT NOT NULL,
                    attempt INTEGER NOT NULL,
                    fencing_token INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'claimed',
                    score REAL NOT NULL DEFAULT 0,
                    rationale_json TEXT NOT NULL DEFAULT '{}',
                    lease_owner TEXT,
                    lease_token TEXT,
                    lease_expires_at TEXT,
                    work_run_id TEXT,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    result_json TEXT NOT NULL DEFAULT '{}',
                    last_error TEXT,
                    claimed_at TEXT NOT NULL,
                    started_at TEXT,
                    completed_at TEXT,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(team_id) REFERENCES agent_teams(id),
                    FOREIGN KEY(shared_task_id) REFERENCES shared_tasks(id),
                    FOREIGN KEY(agent_instance_id) REFERENCES agent_instances(id),
                    UNIQUE(shared_task_id, attempt),
                    UNIQUE(shared_task_id, fencing_token)
                );

                CREATE INDEX IF NOT EXISTS idx_task_claims_active
                    ON task_claims(shared_task_id, status, lease_expires_at);

                CREATE UNIQUE INDEX IF NOT EXISTS idx_task_claims_one_active
                    ON task_claims(shared_task_id)
                    WHERE status IN ('claimed', 'running', 'verifying');

                CREATE TABLE IF NOT EXISTS agent_task_context_bindings (
                    id TEXT PRIMARY KEY,
                    team_id TEXT NOT NULL,
                    shared_task_id TEXT NOT NULL,
                    task_claim_id TEXT NOT NULL,
                    work_run_id TEXT,
                    context_pack_id TEXT NOT NULL,
                    owner_user_id TEXT NOT NULL,
                    project_id TEXT NOT NULL DEFAULT '',
                    source_refs_json TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'active',
                    created_at TEXT NOT NULL,
                    revoked_at TEXT,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    FOREIGN KEY(team_id) REFERENCES agent_teams(id),
                    FOREIGN KEY(shared_task_id) REFERENCES shared_tasks(id),
                    FOREIGN KEY(task_claim_id) REFERENCES task_claims(id)
                );

                CREATE INDEX IF NOT EXISTS idx_agent_task_context_active
                    ON agent_task_context_bindings(team_id, shared_task_id, task_claim_id, status);

                CREATE TABLE IF NOT EXISTS agent_messages (
                    id TEXT PRIMARY KEY,
                    team_id TEXT NOT NULL,
                    shared_task_id TEXT,
                    from_instance_id TEXT NOT NULL,
                    to_instance_id TEXT,
                    to_role_id TEXT,
                    message_type TEXT NOT NULL,
                    content TEXT NOT NULL,
                    artifact_refs_json TEXT NOT NULL DEFAULT '[]',
                    requires_ack INTEGER NOT NULL DEFAULT 0,
                    acknowledged_at TEXT,
                    correlation_id TEXT,
                    idempotency_key TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(team_id) REFERENCES agent_teams(id),
                    FOREIGN KEY(shared_task_id) REFERENCES shared_tasks(id),
                    FOREIGN KEY(from_instance_id) REFERENCES agent_instances(id),
                    FOREIGN KEY(to_instance_id) REFERENCES agent_instances(id),
                    FOREIGN KEY(to_role_id) REFERENCES agent_team_roles(id),
                    UNIQUE(team_id, idempotency_key),
                    CHECK(
                        (to_instance_id IS NOT NULL AND to_role_id IS NULL)
                        OR (to_instance_id IS NULL AND to_role_id IS NOT NULL)
                    )
                );

                CREATE INDEX IF NOT EXISTS idx_agent_messages_route
                    ON agent_messages(team_id, to_instance_id, to_role_id, created_at);

                CREATE TABLE IF NOT EXISTS team_events (
                    id TEXT PRIMARY KEY,
                    team_id TEXT NOT NULL,
                    mission_id TEXT NOT NULL,
                    sequence INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    agent_instance_id TEXT,
                    shared_task_id TEXT,
                    detail TEXT NOT NULL DEFAULT '',
                    event_key TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(team_id) REFERENCES agent_teams(id),
                    FOREIGN KEY(mission_id) REFERENCES orchestration_missions(id),
                    FOREIGN KEY(agent_instance_id) REFERENCES agent_instances(id),
                    FOREIGN KEY(shared_task_id) REFERENCES shared_tasks(id),
                    UNIQUE(team_id, sequence),
                    UNIQUE(team_id, event_key)
                );

                CREATE INDEX IF NOT EXISTS idx_team_events_stream
                    ON team_events(team_id, sequence);
                """
            )
            self._ensure_column(conn, "orchestration_missions", "owner_user_id", "TEXT")
            self._ensure_column(conn, "orchestration_missions", "mission_type", "TEXT")
            self._ensure_column(conn, "command_conversations", "owner_user_id", "TEXT")
            self._ensure_column(conn, "command_conversations", "profile_user_id", "TEXT")
            self._ensure_column(conn, "command_messages", "intent_type", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column(conn, "command_messages", "intent_confidence", "REAL NOT NULL DEFAULT 0")
            self._ensure_column(conn, "command_messages", "intent_reason", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column(conn, "command_messages", "execution_requested", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column(conn, "command_messages", "routing_status", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column(conn, "command_messages", "target_agent_id", "TEXT NOT NULL DEFAULT 'optimus'")
            self._ensure_column(conn, "command_messages", "resolved_project_id", "TEXT")
            self._ensure_column(conn, "command_messages", "reply_to_command_message_id", "TEXT")
            self._ensure_column(conn, "mission_steps", "lease_token", "TEXT")
            self._ensure_column(
                conn,
                "task_claims",
                "team_id",
                "TEXT NOT NULL DEFAULT ''",
            )
            self._ensure_column(
                conn,
                "task_claims",
                "fencing_token",
                "INTEGER NOT NULL DEFAULT 0",
            )
            conn.execute(
                """
                UPDATE task_claims
                SET team_id=COALESCE(
                    NULLIF(team_id, ''),
                    (SELECT team_id FROM shared_tasks WHERE id=task_claims.shared_task_id),
                    ''
                )
                WHERE team_id=''
                """
            )
            conn.execute(
                """
                UPDATE task_claims
                SET fencing_token=attempt
                WHERE fencing_token=0
                """
            )
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_task_claims_fencing
                ON task_claims(shared_task_id, fencing_token)
                """
            )
            self._ensure_column(
                conn,
                "mission_steps",
                "attempt_count",
                "INTEGER NOT NULL DEFAULT 0",
            )
            self._ensure_column(conn, "mission_events", "event_key", "TEXT")
            self._ensure_column(conn, "mission_events", "mission_run_id", "TEXT")
            self._ensure_column(conn, "mission_events", "correlation_id", "TEXT")
            self._ensure_column(
                conn,
                "mission_events",
                "run_sequence",
                "INTEGER NOT NULL DEFAULT 0",
            )
            self._ensure_column(conn, "workflow_runs", "mission_run_id", "TEXT")
            self._ensure_column(conn, "workflow_runs", "correlation_id", "TEXT")
            self._ensure_column(conn, "mission_artifacts", "mission_run_id", "TEXT")
            self._ensure_column(conn, "mission_artifacts", "correlation_id", "TEXT")
            self._ensure_column(conn, "mission_evidence", "mission_run_id", "TEXT")
            self._ensure_column(conn, "mission_evidence", "correlation_id", "TEXT")
            self._ensure_column(
                conn,
                "mission_acceptance_gates",
                "mission_run_id",
                "TEXT",
            )
            self._ensure_column(
                conn,
                "mission_acceptance_gates",
                "correlation_id",
                "TEXT",
            )
            self._ensure_column(conn, "mission_effects", "mission_run_id", "TEXT")
            self._ensure_column(conn, "mission_effects", "correlation_id", "TEXT")
            self._ensure_column(conn, "mission_compensations", "mission_run_id", "TEXT")
            self._ensure_column(conn, "mission_compensations", "correlation_id", "TEXT")
            self._ensure_column(
                conn,
                "mission_compensations",
                "authorization_expires_at",
                "TEXT",
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_command_missions_owner
                ON orchestration_missions(owner_user_id, created_at DESC)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_command_conversations_owner
                ON command_conversations(owner_user_id, updated_at DESC)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_command_messages_intent
                ON command_messages(intent_type, routing_status, created_at DESC)
                """
            )
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_mission_events_key
                ON mission_events(mission_id, event_key)
                WHERE event_key IS NOT NULL AND event_key != ''
                """
            )
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_mission_events_run_sequence
                ON mission_events(mission_run_id, run_sequence)
                WHERE mission_run_id IS NOT NULL AND mission_run_id != ''
                  AND run_sequence > 0
                """
            )
            self._backfill_mission_runs(conn)
            for mission in conn.execute(
                """
                SELECT id, requested_by, context_json
                FROM orchestration_missions
                WHERE owner_user_id IS NULL OR owner_user_id=''
                """
            ).fetchall():
                context = _loads(mission["context_json"], {})
                owner_user_id = str(
                    context.get("profile_user_id") or mission["requested_by"] or ""
                ).strip()
                if owner_user_id:
                    conn.execute(
                        "UPDATE orchestration_missions SET owner_user_id=? WHERE id=?",
                        (owner_user_id, mission["id"]),
                    )
            conn.execute(
                """
                UPDATE command_conversations
                SET owner_user_id=COALESCE(
                        NULLIF(owner_user_id, ''),
                        (SELECT internal_user_id FROM command_external_user_bindings bindings
                         WHERE bindings.channel=command_conversations.channel
                           AND bindings.external_user_id=command_conversations.user_external_id),
                        user_external_id
                    ),
                    profile_user_id=COALESCE(
                        NULLIF(profile_user_id, ''),
                        (SELECT profile_user_id FROM command_external_user_bindings bindings
                         WHERE bindings.channel=command_conversations.channel
                           AND bindings.external_user_id=command_conversations.user_external_id),
                        user_external_id
                    )
                WHERE owner_user_id IS NULL OR owner_user_id=''
                   OR profile_user_id IS NULL OR profile_user_id=''
                """
            )
            self._ensure_message_unique_index(conn)
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    id TEXT PRIMARY KEY,
                    description TEXT,
                    applied_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO schema_migrations (id, description, applied_at)
                VALUES (?, ?, ?)
                """,
                (
                    "011_command_center",
                    "Create Optimus command center missions, approvals, steps, events, and outbox",
                    _iso(),
                ),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO schema_migrations (id, description, applied_at)
                VALUES (?, ?, ?)
                """,
                (
                    "013_command_center_context",
                    "Bind versioned context packs to mission plans and execution steps",
                    _iso(),
                ),
            )
            conn.execute(
                """
                UPDATE mission_approvals
                SET decision='cancelled',
                    decided_at=COALESCE(decided_at, ?),
                    decided_by=COALESCE(decided_by, 'command-center'),
                    comment=COALESCE(comment, 'Mission already terminal')
                WHERE decision='pending'
                  AND mission_id IN (
                      SELECT id FROM orchestration_missions
                      WHERE status IN ('completed', 'failed', 'cancelled')
                  )
                """,
                (_iso(),),
            )
            conn.execute(
                """
                UPDATE orchestration_missions
                SET approval_status='cancelled', updated_at=?
                WHERE status='cancelled' AND approval_status='pending'
                """,
                (_iso(),),
            )

    @staticmethod
    def _ensure_message_unique_index(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_command_messages_external
            ON command_messages(conversation_id, external_message_id)
            WHERE external_message_id IS NOT NULL AND external_message_id != ''
            """
        )

    def _ensure_column(
        self,
        conn: sqlite3.Connection,
        table: str,
        column: str,
        definition: str,
    ) -> None:
        columns = self.repository.table_columns(conn, table)
        if column not in columns:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def _backfill_mission_runs(self, conn: sqlite3.Connection) -> None:
        missions = conn.execute(
            "SELECT id FROM orchestration_missions ORDER BY created_at, id"
        ).fetchall()
        for mission in missions:
            run = self._ensure_mission_run(conn, str(mission["id"]))
            sequence = int(
                conn.execute(
                    """
                    SELECT COALESCE(MAX(run_sequence), 0) AS value
                    FROM mission_events
                    WHERE mission_run_id=? AND run_sequence > 0
                    """,
                    (run["id"],),
                ).fetchone()["value"]
                or 0
            )
            pending_events = conn.execute(
                """
                SELECT id FROM mission_events
                WHERE mission_id=?
                  AND (mission_run_id IS NULL OR mission_run_id='' OR run_sequence=0)
                ORDER BY created_at, id
                """,
                (mission["id"],),
            ).fetchall()
            for event in pending_events:
                sequence += 1
                conn.execute(
                    """
                    UPDATE mission_events
                    SET mission_run_id=?, correlation_id=?, run_sequence=?
                    WHERE id=?
                    """,
                    (run["id"], run["correlation_id"], sequence, event["id"]),
                )

    def _ensure_mission_run(
        self,
        conn: sqlite3.Connection,
        mission_id: str,
    ) -> sqlite3.Row:
        mission = self._require_mission(conn, mission_id)
        row = conn.execute(
            "SELECT * FROM mission_runs WHERE mission_id=?",
            (mission_id,),
        ).fetchone()
        if not row:
            now = _iso()
            run_id = f"mrun-{uuid.uuid4().hex[:16]}"
            correlation_id = f"mission-{uuid.uuid4().hex[:16]}"
            conn.execute(
                """
                INSERT INTO mission_runs
                (id, mission_id, correlation_id, status, active_plan_version,
                 created_at, updated_at, ended_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    mission_id,
                    correlation_id,
                    mission["status"],
                    int(mission["plan_version"] or 0),
                    mission["created_at"] or now,
                    now,
                    mission["completed_at"],
                ),
            )
            row = conn.execute(
                "SELECT * FROM mission_runs WHERE id=?",
                (run_id,),
            ).fetchone()

        workflow = conn.execute(
            """
            SELECT id FROM workflow_runs
            WHERE mission_id=? AND plan_version=?
            """,
            (mission_id, mission["plan_version"]),
        ).fetchone()
        terminal = mission["status"] in TERMINAL_MISSION_STATES
        ended_at = (
            mission["completed_at"] or row["ended_at"] or _iso()
            if terminal
            else None
        )
        conn.execute(
            """
            UPDATE mission_runs
            SET status=?, active_plan_version=?, workflow_run_id=?,
                outcome=?, ended_at=?, updated_at=?
            WHERE id=?
            """,
            (
                mission["status"],
                int(mission["plan_version"] or 0),
                workflow["id"] if workflow else None,
                mission["status"] if terminal else "",
                ended_at,
                _iso(),
                row["id"],
            ),
        )
        conn.execute(
            """
            UPDATE workflow_runs
            SET mission_run_id=?, correlation_id=?
            WHERE mission_id=?
              AND (mission_run_id IS NULL OR mission_run_id=''
                   OR correlation_id IS NULL OR correlation_id='')
            """,
            (row["id"], row["correlation_id"], mission_id),
        )
        for table in (
            "mission_artifacts",
            "mission_evidence",
            "mission_acceptance_gates",
            "mission_effects",
            "mission_compensations",
        ):
            conn.execute(
                f"""
                UPDATE {table}
                SET mission_run_id=?, correlation_id=?
                WHERE mission_id=?
                  AND (mission_run_id IS NULL OR mission_run_id=''
                       OR correlation_id IS NULL OR correlation_id='')
                """,
                (row["id"], row["correlation_id"], mission_id),
            )
        return conn.execute(
            "SELECT * FROM mission_runs WHERE id=?",
            (row["id"],),
        ).fetchone()

    @staticmethod
    def _serialize_mission_run(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["metadata"] = _loads(item.pop("metadata_json", "{}"), {})
        return item

