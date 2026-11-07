"""Durable command-center state for the Optimus single-entry workflow."""

from __future__ import annotations

import json
import hashlib
import logging
import os
import re
import sqlite3
import uuid
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator, Optional

from unified_data_manager import UNIFIED_DB_PATH, unified_data_manager
from repositories.command_center_repository import (
    CommandCenterRepository,
    create_command_center_repository,
)
from services.business_flow_service import MISSION_LIFECYCLE
from services.plan_quality_service import plan_quality_service
from services.execution_evidence_service import execution_evidence_service
from services.compensation_service import compensation_service
from services.decision_router_service import decision_router_service
from services import deterministic_executor_service as deterministic
from services import mission_code_workspace_service as code_workspace
from services.tool_control_service import ToolControlMixin
from services.workflow_runtime import (
    POSTGRES_CHECKPOINT_TABLES,
    postgres_checkpoint_required_version,
    select_workflow_runtime,
    workflow_runtime_catalog,
)

from services.command_center.missions import MissionLifecycleMixin
from services.command_center.approvals import StepApprovalMixin
from services.command_center.queries import QueriesMixin
from services.command_center.notifications import NotificationMixin
from services.command_center.routing import InboundRoutingMixin
from services.command_center.workflow import WorkflowRuntimeMixin
from services.command_center.execution import StepExecutionMixin
from services.command_center.compensation import CompensationMixin
from services.command_center.common import (
    ACTIVE_STEP_STATES,
    APPROVE_PATTERN,
    CANCEL_PATTERN,
    COMMAND_CENTER_AGENT_NAMES,
    COMMAND_CENTER_REQUIRED_TABLES,
    DISCUSSION_MARKERS,
    DOCUMENT_MARKERS,
    EXECUTION_CONFIRM_PATTERN,
    EXECUTION_MARKERS,
    FINANCE_MARKERS,
    INTENT_TYPES,
    MISSION_ID_PATTERN,
    MISSION_STATES,
    MISSION_TRANSITIONS,
    PROJECT_INTENT_TYPES,
    PROJECT_TYPE_BY_INTENT,
    REJECT_PATTERN,
    SOFTWARE_MARKERS,
    TERMINAL_MISSION_STATES,
    TERMINAL_STEP_STATES,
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
from services.command_center.schema import SchemaMixin
from services.command_center.serialization import SerializationMixin
from services.command_center.workers import WorkerRegistryMixin

logger = logging.getLogger(__name__)


class CommandCenterService(SchemaMixin, WorkerRegistryMixin, InboundRoutingMixin, MissionLifecycleMixin, StepApprovalMixin, WorkflowRuntimeMixin, StepExecutionMixin, CompensationMixin, QueriesMixin, NotificationMixin, SerializationMixin, ToolControlMixin):
    def __init__(
        self,
        db_path: str | None = None,
        project_provider: Optional[Callable[[], list[dict[str, Any]]]] = None,
        workflow_runtime_selector: Optional[
            Callable[[dict[str, Any]], dict[str, Any]]
        ] = None,
        repository: CommandCenterRepository | None = None,
    ):
        if repository is not None and db_path is not None:
            raise ValueError("Pass either db_path or repository, not both")
        self.repository = repository or create_command_center_repository(
            db_path=db_path or UNIFIED_DB_PATH,
            database_url=(
                os.getenv("COMMAND_CENTER_DATABASE_URL")
                if db_path is None
                else None
            ),
        )
        # Kept for compatibility with memory/context services that share the
        # controlled-pilot SQLite file. New code should use storage_info().
        self.db_path = self.repository.source_of_truth
        self.project_provider = project_provider
        self.workflow_runtime_selector = (
            workflow_runtime_selector or select_workflow_runtime
        )
        self.ensure_schema()

    def connect(self, *, immediate: bool = False) -> Iterator[Any]:
        """Compatibility facade; transaction ownership lives in the repository."""
        return self.repository.transaction(immediate=immediate)

    def storage_info(self) -> dict[str, Any]:
        return self.repository.describe()

    def storage_runtime_metrics(self) -> dict[str, Any]:
        return self.repository.runtime_metrics()




command_center_service = CommandCenterService()
