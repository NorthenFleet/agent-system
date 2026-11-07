"""Durable command-center state for the Optimus single-entry workflow."""

from __future__ import annotations

import os
from typing import Any, Callable, Iterator, Optional

from unified_data_manager import UNIFIED_DB_PATH
from repositories.command_center_repository import (
    CommandCenterRepository,
    create_command_center_repository,
)
from services.tool_control_service import ToolControlMixin
from services.workflow_runtime import select_workflow_runtime

from services.command_center.schema import SchemaMixin
from services.command_center.workers import WorkerRegistryMixin
from services.command_center.routing import InboundRoutingMixin
from services.command_center.missions import MissionLifecycleMixin
from services.command_center.approvals import StepApprovalMixin
from services.command_center.workflow import WorkflowRuntimeMixin
from services.command_center.execution import StepExecutionMixin
from services.command_center.compensation import CompensationMixin
from services.command_center.queries import QueriesMixin
from services.command_center.notifications import NotificationMixin
from services.command_center.serialization import SerializationMixin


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
