"""Inbound routing and project/workbench/agent-space helpers."""

from __future__ import annotations

import logging
import re
import sqlite3
import uuid
from datetime import timedelta
from typing import Any, Optional

from unified_data_manager import unified_data_manager
from services.zhixing_guidance import bind_guidance, guidance_catalog
from services.zhixing_receipts import project_feedback, project_rules
from services.command_center.common import (
    APPROVE_PATTERN,
    CANCEL_PATTERN,
    COMMAND_CENTER_AGENT_NAMES,
    DISCUSSION_MARKERS,
    DOCUMENT_MARKERS,
    EXECUTION_CONFIRM_PATTERN,
    EXECUTION_MARKERS,
    FINANCE_MARKERS,
    INTENT_TYPES,
    PROJECT_INTENT_TYPES,
    PROJECT_TYPE_BY_INTENT,
    REJECT_PATTERN,
    SOFTWARE_MARKERS,
    TERMINAL_MISSION_STATES,
    _iso,
    _json,
    _loads,
    _now,
)
from services.command_center.errors import (
    CommandCenterError,
    InvalidMissionTransition,
)

logger = logging.getLogger(__name__)


class InboundRoutingMixin:
    def _list_projects(self) -> list[dict[str, Any]]:
        if self.project_provider is not None:
            return list(self.project_provider() or [])
        from project_manager import project_manager

        return list(project_manager.list_projects() or [])

    @staticmethod
    def _normalize_project_type(value: Any) -> str:
        clean = str(value or "").strip().lower()
        if clean in {"document", "doc", "writing", "paper"}:
            return "document"
        return "software"

    @staticmethod
    def _normalize_intent_type(value: Any) -> str:
        clean = str(value or "").strip().lower()
        aliases = {
            "software": "software_project",
            "development": "software_project",
            "document": "document_project",
            "writing": "document_project",
            "finance": "finance_operation",
            "financial": "finance_operation",
            "accounting": "finance_operation",
            "conversation": "discussion",
            "chat": "discussion",
            "clarification": "clarification_required",
            "control": "mission_control",
        }
        clean = aliases.get(clean, clean)
        return clean if clean in INTENT_TYPES else ""

    @staticmethod
    def _as_bool(value: Any, default: bool = False) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        clean = str(value or "").strip().lower()
        if clean in {"1", "true", "yes", "y", "on"}:
            return True
        if clean in {"0", "false", "no", "n", "off"}:
            return False
        return default

    @staticmethod
    def _project_summary(project: dict[str, Any], score: int = 0) -> dict[str, Any]:
        return {
            "id": str(project.get("id") or ""),
            "name": str(project.get("name") or ""),
            "project_type": InboundRoutingMixin._normalize_project_type(
                project.get("project_type") or project.get("type")
            ),
            "status": str(project.get("status") or ""),
            "score": score,
        }

    @staticmethod
    def _project_aliases(project: dict[str, Any]) -> list[str]:
        aliases = {
            str(project.get("id") or "").strip(),
            str(project.get("name") or "").strip(),
        }
        context = project.get("context") if isinstance(project.get("context"), dict) else {}
        for alias in context.get("aliases") or []:
            aliases.add(str(alias or "").strip())
        bindings = project.get("product_bindings") or context.get("product_bindings") or []
        for binding in bindings:
            if isinstance(binding, dict):
                aliases.add(str(binding.get("product_id") or "").strip())
        return sorted((alias for alias in aliases if alias), key=len, reverse=True)

    def validate_project_target(
        self,
        project_id: str,
        mission_type: str,
    ) -> dict[str, Any]:
        clean_id = str(project_id or "").strip()
        clean_type = self._normalize_project_type(mission_type)
        project = next(
            (item for item in self._list_projects() if str(item.get("id") or "") == clean_id),
            None,
        )
        if not project:
            raise CommandCenterError(f"project not found: {clean_id or 'empty'}")
        actual_type = self._normalize_project_type(
            project.get("project_type") or project.get("type")
        )
        if actual_type != clean_type:
            raise CommandCenterError(
                f"project type mismatch: expected {clean_type}, got {actual_type}"
            )
        if str(project.get("status") or "").lower() in {"archived", "deleted", "cancelled"}:
            raise CommandCenterError(f"project is not active: {clean_id}")
        return self._project_summary(project)

    def _resolve_project_target(
        self,
        *,
        project_id: str,
        mission_type: str,
        text: str,
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]], str]:
        projects = [
            project
            for project in self._list_projects()
            if self._normalize_project_type(
                project.get("project_type") or project.get("type")
            ) == mission_type
            and str(project.get("status") or "").lower()
            not in {"archived", "deleted", "cancelled"}
        ]
        clean_id = str(project_id or "").strip()
        if clean_id:
            project = next(
                (item for item in projects if str(item.get("id") or "") == clean_id),
                None,
            )
            if project:
                return project, [self._project_summary(project, 100)], ""
            return None, [self._project_summary(item) for item in projects[:8]], (
                f"项目 {clean_id} 不存在、已停用或类型与 {mission_type} 不一致"
            )

        normalized_text = " ".join(str(text or "").lower().split())
        scored: list[tuple[int, dict[str, Any]]] = []
        for project in projects:
            score = 0
            for alias in self._project_aliases(project):
                normalized_alias = " ".join(alias.lower().split())
                if normalized_alias and normalized_alias in normalized_text:
                    score = max(score, 100 if alias == project.get("id") else 80 + min(len(alias), 15))
            name_tokens = [
                token
                for token in re.split(r"[\s·._\-/]+", str(project.get("name") or "").lower())
                if len(token) >= 2
            ]
            score += 8 * sum(1 for token in name_tokens if token in normalized_text)
            if score:
                scored.append((score, project))
        scored.sort(key=lambda item: (-item[0], str(item[1].get("name") or "")))
        if scored and (len(scored) == 1 or scored[0][0] > scored[1][0]):
            return scored[0][1], [
                self._project_summary(project, score) for score, project in scored[:8]
            ], ""
        candidates = scored or [(0, project) for project in projects]
        return None, [
            self._project_summary(project, score) for score, project in candidates[:8]
        ], "无法唯一确定任务所属项目"

    @staticmethod
    def _heuristic_intent(text: str) -> tuple[str, bool, str, float]:
        lowered = str(text or "").lower()
        discussion = any(marker in lowered for marker in DISCUSSION_MARKERS)
        confirmed_execution = bool(EXECUTION_CONFIRM_PATTERN.search(lowered))
        execution = confirmed_execution or any(marker in lowered for marker in EXECUTION_MARKERS)
        software = any(marker in lowered for marker in SOFTWARE_MARKERS)
        document = any(marker in lowered for marker in DOCUMENT_MARKERS)
        finance = any(marker in lowered for marker in FINANCE_MARKERS)
        if finance and not (execution and software):
            return "finance_operation", execution, "检测到财务查询或财务作业语义", 0.86
        if discussion and not confirmed_execution:
            suggested = "document_project" if document and not software else "software_project" if software else ""
            return "discussion", False, (
                f"方案或分析请求，仅讨论不执行{f'；潜在类型 {suggested}' if suggested else ''}"
            ), 0.78
        if software and document:
            return "clarification_required", execution, "软件与文档交付特征同时存在", 0.55
        if execution and software:
            return "software_project", True, "检测到软件开发交付与执行语义", 0.74
        if execution and document:
            return "document_project", True, "检测到文档交付与执行语义", 0.74
        if execution:
            return "clarification_required", True, "检测到执行要求，但无法判断项目类型", 0.52
        return "discussion", False, "未检测到需要启动项目任务的执行要求", 0.72

    @staticmethod
    def _recent_inbound_context(
        conn: sqlite3.Connection,
        conversation_id: str,
        current_text: str,
    ) -> str:
        rows = conn.execute(
            """
            SELECT content FROM command_messages
            WHERE conversation_id=? AND direction='inbound'
            ORDER BY created_at DESC LIMIT 6
            """,
            (conversation_id,),
        ).fetchall()
        values = [str(row["content"] or "").strip() for row in reversed(rows)]
        values.append(str(current_text or "").strip())
        return "\n".join(value for value in values if value)

    @staticmethod
    def _execution_objective(
        conn: sqlite3.Connection,
        conversation_id: str,
        current_text: str,
    ) -> str:
        if not EXECUTION_CONFIRM_PATTERN.search(str(current_text or "").strip()):
            return str(current_text or "").strip()
        row = conn.execute(
            """
            SELECT content FROM command_messages
            WHERE conversation_id=? AND direction='inbound'
              AND intent_type IN ('discussion','clarification_required')
            ORDER BY created_at DESC LIMIT 1
            """,
            (conversation_id,),
        ).fetchone()
        if not row:
            return str(current_text or "").strip()
        return f"{str(row['content'] or '').strip()}\n用户确认执行：{str(current_text or '').strip()}"


    @staticmethod
    def _task_tag_value(tags: list[str], prefix: str) -> str:
        return next((tag.split(":", 1)[1] for tag in tags if tag.startswith(prefix)), "")

    @staticmethod
    def _agent_name(agent_id: str) -> str:
        clean = str(agent_id or "").strip()
        return COMMAND_CENTER_AGENT_NAMES.get(clean, clean or "系统")

    @staticmethod
    def _serialize_ledger_task(task: Any) -> dict[str, Any]:
        item = task.to_dict() if hasattr(task, "to_dict") else dict(task)
        tags = item.get("tags") or []
        item["project_id"] = InboundRoutingMixin._task_tag_value(tags, "project-id:")
        item["project_name"] = InboundRoutingMixin._task_tag_value(tags, "project:")
        item["mission_id"] = InboundRoutingMixin._task_tag_value(tags, "mission-id:")
        item["mission_type"] = InboundRoutingMixin._task_tag_value(tags, "mission-type:")
        item["work_item_type"] = InboundRoutingMixin._task_tag_value(tags, "entity:") or "task"
        item["agent_name"] = InboundRoutingMixin._agent_name(str(item.get("assignee") or ""))
        return item

    def _load_task_ledger(self) -> list[dict[str, Any]]:
        try:
            from database import SessionLocal
            from models.v2_models import Task
        except Exception:
            return []
        db = SessionLocal()
        try:
            rows = db.query(Task).all()
            return [self._serialize_ledger_task(row) for row in rows]
        except Exception:
            logger.exception("Failed to load shared task ledger for command-center workbench")
            return []
        finally:
            db.close()

    def _sync_mission_ledger_safe(self, conn: sqlite3.Connection, mission_id: str) -> None:
        try:
            from services.project_task_sync import sync_command_center_mission_to_v2
            mission = self._serialize_mission(conn, self._require_mission(conn, mission_id))
            sync_command_center_mission_to_v2(mission)
        except Exception:
            logger.exception("Failed to sync command-center mission to task ledger: %s", mission_id)

    def _project_lookup(self) -> dict[str, dict[str, Any]]:
        return {str(project.get("id") or ""): project for project in self._list_projects()}

    def _workbench_item(
        self,
        mission: dict[str, Any],
        *,
        task_ledger: list[dict[str, Any]],
        project_lookup: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        mission_id = str(mission.get("id") or "")
        project_id = str(mission.get("project_id") or "")
        project = project_lookup.get(project_id) or {}
        context = mission.get("context") if isinstance(mission.get("context"), dict) else {}
        project_name = str(project.get("name") or context.get("project_name") or "")
        command_tasks = [task for task in task_ledger if task.get("mission_id") == mission_id]
        project_tasks = [
            task for task in task_ledger
            if project_id and task.get("project_id") == project_id and task.get("source") in {"project-dev", "project-doc"}
        ]
        linked_tasks = command_tasks or project_tasks[:8]
        steps = list(mission.get("steps") or [])
        active_step = next(
            (step for step in steps if step.get("status") in {"running", "ready", "draft", "failed"}),
            steps[-1] if steps else None,
        )
        current_agent_id = str((active_step or {}).get("agent_id") or "optimus")
        completed_steps = sum(1 for step in steps if step.get("status") == "completed")
        running_steps = sum(1 for step in steps if step.get("status") == "running")
        if mission.get("status") == "completed":
            progress = 100
        elif steps:
            progress = max(0, min(99, round((completed_steps + running_steps * 0.5) / len(steps) * 100)))
        else:
            progress = {"received": 5, "planning": 12, "awaiting_approval": 25, "dispatching": 35}.get(str(mission.get("status") or ""), 0)
        waiting_reason = ""
        if mission.get("status") == "awaiting_approval":
            waiting_reason = "等待您审批擎天柱生成的执行计划"
        elif mission.get("status") == "waiting_feedback":
            waiting_reason = mission.get("last_error") or "等待用户补充反馈后继续推进"
        elif mission.get("status") == "failed":
            waiting_reason = mission.get("last_error") or "任务执行失败，需要处理"
        return {
            "mission_id": mission_id,
            "mission_title": mission.get("title") or mission_id,
            "mission_status": mission.get("status"),
            "mission_type": mission.get("mission_type") or "software",
            "project_id": project_id,
            "project_name": project_name,
            "objective": mission.get("objective") or "",
            "approval_status": mission.get("approval_status") or "",
            "current_agent_id": current_agent_id,
            "current_agent_name": self._agent_name(current_agent_id),
            "active_step": active_step,
            "steps_summary": {
                "total": len(steps),
                "completed": completed_steps,
                "running": running_steps,
                "failed": sum(1 for step in steps if step.get("status") == "failed"),
                "pending": sum(1 for step in steps if step.get("status") in {"draft", "ready"}),
            },
            "linked_tasks": linked_tasks,
            "progress": progress,
            "updated_at": mission.get("updated_at"),
            "waiting_reason": waiting_reason,
        }

    def list_task_workbench(
        self,
        *,
        status: str = "",
        mission_type: str = "",
        project_id: str = "",
        agent_id: str = "",
        source: str = "",
        search: str = "",
        limit: int = 100,
        offset: int = 0,
        owner_user_id: str = "",
    ) -> dict[str, Any]:
        missions = self.list_missions(
            status=status,
            limit=max(1, min(int(limit), 500)),
            offset=max(0, int(offset)),
            owner_user_id=owner_user_id,
        )
        project_lookup = self._project_lookup()
        task_ledger = self._load_task_ledger()
        for mission in missions:
            if not any(task.get("mission_id") == mission.get("id") for task in task_ledger):
                with self.connect() as conn:
                    self._sync_mission_ledger_safe(conn, str(mission.get("id") or ""))
                task_ledger = self._load_task_ledger()
        items = [
            self._workbench_item(mission, task_ledger=task_ledger, project_lookup=project_lookup)
            for mission in missions
        ]
        if mission_type:
            items = [item for item in items if item["mission_type"] == mission_type]
        if project_id:
            items = [item for item in items if item["project_id"] == project_id]
        if agent_id:
            items = [
                item for item in items
                if item["current_agent_id"] == agent_id
                or any(task.get("assignee") == agent_id for task in item["linked_tasks"])
            ]
        if source:
            items = [item for item in items if any(task.get("source") == source for task in item["linked_tasks"])]
        if search:
            needle = search.lower()
            items = [
                item for item in items
                if needle in " ".join([
                    str(item.get("mission_title") or ""),
                    str(item.get("objective") or ""),
                    str(item.get("project_name") or ""),
                    str(item.get("current_agent_name") or ""),
                    " ".join(str(task.get("title") or "") for task in item["linked_tasks"]),
                ]).lower()
            ]
        return {"items": items, "total": len(items)}

    @staticmethod
    def _space_node_position(agent_id: str, parent_id: str = "") -> tuple[int, int, str]:
        positions = {
            "optimus": (50, 18, "commander"),
            "main": (76, 18, "assistant"),
            "wheeljack": (25, 38, "pm"),
            "ironhide": (50, 38, "pm"),
            "ultra-magnus": (75, 38, "pm"),
            "leonardo": (28, 61, "development"),
            "raphael": (43, 68, "development"),
            "donatello": (58, 68, "development"),
            "michelangelo": (73, 61, "development"),
            "bumblebee": (18, 84, "support"),
            "perceptor": (33, 87, "support"),
            "ratchet": (48, 88, "support"),
            "jazz": (63, 87, "support"),
            "shockwave": (78, 84, "support"),
            "soundwave": (90, 76, "support"),
            "inspector": (90, 61, "support"),
        }
        if agent_id in positions:
            return positions[agent_id]
        lane = {
            "executive-office": "assistant",
            "project-managers": "pm",
            "development": "development",
            "business-support": "support",
        }.get(parent_id, "agent")
        return (50, 50, lane)

    @staticmethod
    def _space_status_from_step(status: str) -> str:
        if status == "completed":
            return "completed"
        if status == "failed":
            return "blocked"
        if status == "running":
            return "working"
        if status in {"ready", "draft"}:
            return "assigned"
        return "idle"

    @staticmethod
    def _space_progress_from_step(status: str) -> int:
        return {
            "completed": 100,
            "running": 55,
            "ready": 20,
            "draft": 10,
            "failed": 70,
            "cancelled": 0,
        }.get(status, 0)

    def agent_space(
        self,
        *,
        mission_id: str = "",
        owner_user_id: str = "",
    ) -> dict[str, Any]:
        """Project the single-entry Optimus workflow into a read-only topology."""
        missions = self.list_missions(limit=150, owner_user_id=owner_user_id)
        project_lookup = self._project_lookup()
        task_ledger = self._load_task_ledger()
        items = [
            self._workbench_item(mission, task_ledger=task_ledger, project_lookup=project_lookup)
            for mission in missions
        ]
        terminal = TERMINAL_MISSION_STATES
        selected_item = next((item for item in items if item.get("mission_id") == mission_id), None)
        if not selected_item:
            selected_item = next((item for item in items if item.get("mission_status") not in terminal), None)
        if not selected_item and items:
            selected_item = items[0]

        selected_mission_id = str((selected_item or {}).get("mission_id") or mission_id or "")
        selected_mission: dict[str, Any] = {}
        if selected_mission_id:
            try:
                selected_mission = self.get_mission(
                    selected_mission_id,
                    owner_user_id=owner_user_id,
                )
            except CommandCenterError:
                selected_mission = {}

        try:
            org = unified_data_manager.get_agent_organization_document()
        except Exception:
            org = {"root": {}, "nodes": [], "relations": []}

        org_nodes = [org.get("root"), *(org.get("nodes") or [])]
        visible_agents: list[dict[str, Any]] = []
        for node in org_nodes:
            if not isinstance(node, dict):
                continue
            if node.get("node_type") not in {"agent", "assistant"}:
                continue
            agent_id = str(node.get("agent_id") or node.get("id") or "")
            if not agent_id:
                continue
            x, y, lane = self._space_node_position(agent_id, str(node.get("parent_id") or ""))
            visible_agents.append({
                "id": agent_id,
                "agent_id": agent_id,
                "name": node.get("name") or self._agent_name(agent_id),
                "role": node.get("title") or "",
                "emoji": node.get("emoji") or "",
                "node_type": node.get("node_type"),
                "parent_id": node.get("parent_id") or "",
                "lane": lane,
                "x": x,
                "y": y,
            })

        steps = selected_mission.get("steps") or []
        steps_by_agent: dict[str, list[dict[str, Any]]] = {}
        steps_by_id: dict[str, dict[str, Any]] = {}
        for step in steps:
            if not isinstance(step, dict):
                continue
            steps_by_id[str(step.get("id") or "")] = step
            steps_by_agent.setdefault(str(step.get("agent_id") or "optimus"), []).append(step)

        active_agent_ids = {
            str(step.get("agent_id") or "")
            for step in steps
            if isinstance(step, dict) and step.get("status") in {"running", "ready", "draft", "failed"}
        }
        active_agent_ids.discard("")
        active_mission_counts: dict[str, int] = {}
        active_items_by_agent: dict[str, list[dict[str, Any]]] = {}
        for item in items:
            if item.get("mission_status") in terminal:
                continue
            agent_id = str(item.get("current_agent_id") or "optimus")
            active_mission_counts[agent_id] = active_mission_counts.get(agent_id, 0) + 1
            active_items_by_agent.setdefault(agent_id, []).append(item)

        nodes = []
        for node in visible_agents:
            agent_id = node["agent_id"]
            agent_steps = steps_by_agent.get(agent_id, [])
            current_step = next(
                (step for step in agent_steps if step.get("status") in {"running", "failed", "ready", "draft"}),
                agent_steps[-1] if agent_steps else None,
            )
            status = "coordinating" if agent_id == "optimus" and selected_mission else "idle"
            progress = 0
            current_task = ""
            if current_step:
                status = self._space_status_from_step(str(current_step.get("status") or ""))
                progress = self._space_progress_from_step(str(current_step.get("status") or ""))
                current_task = str(current_step.get("title") or "")
            elif active_mission_counts.get(agent_id):
                agent_items = active_items_by_agent[agent_id]
                if any(item.get("mission_status") in {"running", "planning", "evaluating"} for item in agent_items):
                    status = "working"
                    progress = 35
                elif any(item.get("mission_status") == "waiting_feedback" for item in agent_items):
                    status = "blocked"
                else:
                    status = "assigned"
            if current_step and selected_mission.get("status") == "waiting_feedback":
                status = "blocked"
            if agent_id in active_agent_ids and status == "idle":
                status = "assigned"
            if selected_item and agent_id == "optimus":
                mission_status = selected_item.get("mission_status")
                status = (
                    "completed" if mission_status == "completed" else
                    "idle" if mission_status in terminal else
                    "blocked" if mission_status == "waiting_feedback" else
                    "assigned" if mission_status in {"received", "awaiting_approval"} else
                    "coordinating"
                )
                progress = max(progress, min(100, int(selected_item.get("progress") or 0)))
                current_task = selected_item.get("active_step", {}).get("title") if isinstance(selected_item.get("active_step"), dict) else ""
                current_task = {
                    "waiting_feedback": "等待用户反馈",
                    "awaiting_approval": "等待计划审批",
                    "completed": "任务已完成",
                    "cancelled": "任务已取消",
                    "failed": "任务失败",
                }.get(str(mission_status), current_task or "拆分、协调、验收与汇报")
            nodes.append({
                **node,
                "status": status,
                "progress": progress,
                "current_task": current_task,
                "active_mission_count": active_mission_counts.get(agent_id, 0),
                "is_commander": agent_id == "optimus",
                "can_direct_command": agent_id == "optimus",
            })

        node_ids = {node["id"] for node in nodes}
        edges: list[dict[str, Any]] = []

        def add_edge(source: str, target: str, edge_type: str, label: str, *, step_id: str = "", active: bool = False) -> None:
            if source not in node_ids or target not in node_ids or source == target:
                return
            edge_id = f"{edge_type}:{source}:{target}:{step_id or label}"
            if any(edge["id"] == edge_id for edge in edges):
                return
            edges.append({
                "id": edge_id,
                "from": source,
                "to": target,
                "type": edge_type,
                "label": label,
                "step_id": step_id,
                "active": active,
            })

        for target in ("main", "wheeljack", "ironhide", "ultra-magnus", "leonardo", "bumblebee", "perceptor", "ratchet", "jazz", "shockwave", "soundwave"):
            add_edge("optimus", target, "command", "擎天柱统一调度")
        for target in ("raphael", "donatello", "michelangelo"):
            add_edge("leonardo", target, "development", "开发级协同")
        add_edge("optimus", "inspector", "review", "质量观察")

        for step in steps:
            if not isinstance(step, dict):
                continue
            target = str(step.get("agent_id") or "")
            step_id = str(step.get("id") or "")
            step_status = str(step.get("status") or "")
            add_edge(
                "optimus",
                target,
                "delegates",
                str(step.get("title") or "任务分工"),
                step_id=step_id,
                active=step_status in {"running", "ready", "draft", "failed"},
            )
            for dependency_id in step.get("dependencies") or []:
                dependency = steps_by_id.get(str(dependency_id))
                if dependency:
                    add_edge(
                        str(dependency.get("agent_id") or ""),
                        target,
                        "depends_on",
                        "依赖",
                        step_id=step_id,
                        active=step_status in {"running", "ready", "draft", "failed"},
                    )

        return {
            "commander": "optimus",
            "single_entry": True,
            "mission": {
                "id": selected_mission.get("id") or selected_mission_id,
                "title": selected_mission.get("title") or (selected_item or {}).get("mission_title") or "",
                "status": selected_mission.get("status") or (selected_item or {}).get("mission_status") or "",
                "progress": (selected_item or {}).get("progress") or 0,
                "active_step": (selected_item or {}).get("active_step"),
            },
            "nodes": nodes,
            "edges": edges,
            "lanes": [
                {"id": "commander", "label": "总指挥"},
                {"id": "pm", "label": "项目经理"},
                {"id": "development", "label": "开发执行"},
                {"id": "support", "label": "保障能力"},
            ],
            "updated_at": _iso(),
        }

    def _route_inbound(
        self,
        conn: sqlite3.Connection,
        *,
        conversation_id: str,
        text: str,
        metadata: dict[str, Any],
        related_mission: sqlite3.Row | None,
    ) -> dict[str, Any]:
        if related_mission:
            return {
                "intent_type": "mission_control",
                "confidence": 1.0,
                "reason": "消息明确引用或回复已有 mission",
                "execution_requested": False,
                "routing_status": "mission_control",
                "project": None,
                "project_candidates": [],
                "clarification_question": "",
                "objective": text,
            }

        if self._as_bool(metadata.get("_direct_mission")):
            direct_intent = self._normalize_intent_type(metadata.get("intent_type"))
            if direct_intent not in PROJECT_INTENT_TYPES:
                heuristic_type, _, _, _ = self._heuristic_intent(text)
                direct_intent = (
                    heuristic_type
                    if heuristic_type in PROJECT_INTENT_TYPES
                    else "software_project"
                )
            direct_project_id = str(metadata.get("project_id") or "").strip()
            return {
                "intent_type": direct_intent,
                "confidence": 1.0,
                "reason": "由已认证的项目任务入口显式创建",
                "execution_requested": True,
                "routing_status": "mission_created",
                "project": {
                    "id": direct_project_id,
                    "name": direct_project_id,
                    "project_type": PROJECT_TYPE_BY_INTENT[direct_intent],
                    "status": "active",
                },
                "project_candidates": [],
                "clarification_question": "",
                "objective": text,
            }

        hint = self._normalize_intent_type(
            metadata.get("intent_type") or metadata.get("intent_hint")
        )
        heuristic_type, heuristic_execution, heuristic_reason, heuristic_confidence = (
            self._heuristic_intent(text)
        )
        intent_type = hint or heuristic_type
        execution_requested = self._as_bool(
            metadata.get("execution_requested"),
            default=heuristic_execution,
        )
        try:
            confidence = float(metadata.get("intent_confidence", heuristic_confidence))
        except (TypeError, ValueError):
            confidence = heuristic_confidence
        confidence = max(0.0, min(confidence, 1.0))
        reason = str(metadata.get("intent_reason") or heuristic_reason).strip()[:1000]

        if intent_type == "finance_operation":
            return {
                "intent_type": intent_type,
                "confidence": confidence,
                "reason": reason,
                "execution_requested": execution_requested,
                "routing_status": "awaiting_finance_processing",
                "target_agent_id": "soundwave",
                "project": None,
                "project_candidates": [],
                "clarification_question": "",
                "objective": text,
            }

        if intent_type == "mission_control":
            return {
                "intent_type": "clarification_required",
                "confidence": confidence,
                "reason": "任务控制消息未找到可关联的 mission",
                "execution_requested": False,
                "routing_status": "awaiting_clarification",
                "project": None,
                "project_candidates": [],
                "clarification_question": "请提供要操作的 mission 编号。",
                "objective": text,
            }

        if intent_type in PROJECT_INTENT_TYPES and not execution_requested:
            intent_type = "discussion"
            reason = f"{reason}；用户尚未明确要求执行"

        if intent_type == "discussion":
            return {
                "intent_type": intent_type,
                "confidence": confidence,
                "reason": reason,
                "execution_requested": False,
                "routing_status": "awaiting_response",
                "target_agent_id": "optimus",
                "project": None,
                "project_candidates": [],
                "clarification_question": "",
                "objective": text,
            }

        if intent_type == "clarification_required" or (
            intent_type in PROJECT_INTENT_TYPES and confidence < 0.65
        ):
            return {
                "intent_type": "clarification_required",
                "confidence": confidence,
                "reason": reason,
                "execution_requested": execution_requested,
                "routing_status": "awaiting_clarification",
                "target_agent_id": "optimus",
                "project": None,
                "project_candidates": [],
                "clarification_question": "这是一般讨论，还是需要执行的程序开发或文档撰写任务？",
                "objective": text,
            }

        mission_type = PROJECT_TYPE_BY_INTENT[intent_type]
        context_text = self._recent_inbound_context(conn, conversation_id, text)
        project, candidates, project_error = self._resolve_project_target(
            project_id=str(metadata.get("project_id") or ""),
            mission_type=mission_type,
            text=context_text,
        )
        if not project:
            names = "、".join(
                f"{item['name']}（{item['id']}）" for item in candidates[:5]
            )
            question = (
                f"请确认任务归属项目：{names}。" if names else "当前没有可用的同类型项目，请先创建项目。"
            )
            return {
                "intent_type": "clarification_required",
                "suggested_intent_type": intent_type,
                "confidence": confidence,
                "reason": project_error or reason,
                "execution_requested": True,
                "routing_status": "awaiting_clarification",
                "project": None,
                "project_candidates": candidates,
                "clarification_question": question,
                "objective": self._execution_objective(conn, conversation_id, text),
            }
        return {
            "intent_type": intent_type,
            "confidence": confidence,
            "reason": reason,
            "execution_requested": True,
            "routing_status": "mission_created",
            "project": project,
            "project_candidates": candidates,
            "clarification_question": "",
            "objective": self._execution_objective(conn, conversation_id, text),
        }

    def upsert_external_user_binding(
        self,
        *,
        channel: str,
        external_user_id: str,
        internal_user_id: str,
        profile_user_id: str,
        display_name: str = "",
        status: str = "active",
    ) -> dict[str, Any]:
        clean_channel = str(channel or "").strip().lower()
        clean_external = str(external_user_id or "").strip()
        clean_internal = str(internal_user_id or "").strip()
        clean_profile = str(profile_user_id or "").strip()
        clean_status = str(status or "active").strip().lower()
        if (
            not clean_channel
            or clean_channel == "dashboard"
            or not clean_external
            or not clean_internal
            or not clean_profile
        ):
            raise CommandCenterError(
                "external binding requires a non-dashboard channel and all user identifiers"
            )
        if clean_status not in {"active", "disabled"}:
            raise CommandCenterError(f"invalid external binding status: {status}")
        now = _iso()
        with self.connect(immediate=True) as conn:
            existing = conn.execute(
                """
                SELECT * FROM command_external_user_bindings
                WHERE channel=? AND external_user_id=?
                """,
                (clean_channel, clean_external),
            ).fetchone()
            binding_id = (
                existing["id"]
                if existing
                else f"external-binding-{uuid.uuid4().hex[:12]}"
            )
            conn.execute(
                """
                INSERT INTO command_external_user_bindings
                (id, channel, external_user_id, internal_user_id, profile_user_id,
                 display_name, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(channel, external_user_id) DO UPDATE SET
                    internal_user_id=excluded.internal_user_id,
                    profile_user_id=excluded.profile_user_id,
                    display_name=excluded.display_name,
                    status=excluded.status,
                    updated_at=excluded.updated_at
                """,
                (
                    binding_id,
                    clean_channel,
                    clean_external,
                    clean_internal,
                    clean_profile,
                    str(display_name or "").strip()[:200],
                    clean_status,
                    existing["created_at"] if existing else now,
                    now,
                ),
            )
            return dict(
                conn.execute(
                    """
                    SELECT * FROM command_external_user_bindings
                    WHERE channel=? AND external_user_id=?
                    """,
                    (clean_channel, clean_external),
                ).fetchone()
            )

    def list_external_user_bindings(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            return [
                dict(row)
                for row in conn.execute(
                    """
                    SELECT * FROM command_external_user_bindings
                    ORDER BY channel, display_name, external_user_id
                    """
                ).fetchall()
            ]

    def get_external_user_binding(self, *, channel: str, external_user_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            return dict(
                self._require_external_user_binding(
                    conn,
                    channel=channel,
                    external_user_id=external_user_id,
                )
            )

    @staticmethod
    def _require_external_user_binding(
        conn: sqlite3.Connection,
        *,
        channel: str,
        external_user_id: str,
    ) -> sqlite3.Row:
        clean_external = str(external_user_id or "").strip()
        if not clean_external:
            raise CommandCenterError(
                f"{channel} command requires a verified non-empty sender identity"
            )
        row = conn.execute(
            """
            SELECT * FROM command_external_user_bindings
            WHERE channel=? AND external_user_id=? AND status='active'
            """,
            (str(channel or "").strip().lower(), clean_external),
        ).fetchone()
        if not row:
            raise CommandCenterError(
                f"external user is not mapped: {channel}:{clean_external}"
            )
        return row

    def process_inbound(
        self,
        *,
        channel: str,
        external_conversation_id: str,
        user_external_id: str,
        content: str,
        external_message_id: str = "",
        reply_to_external_message_id: str = "",
        metadata: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        text = str(content or "").strip()
        if not text:
            raise CommandCenterError("message content is required")
        channel = str(channel or "feishu").strip().lower()
        conversation_key = str(external_conversation_id or user_external_id or "").strip()
        if not conversation_key:
            raise CommandCenterError("external conversation id is required")
        now = _iso()
        metadata = metadata or {}
        # Resolve before opening a write transaction. Never send task data to the graph.
        graph = guidance_catalog()

        with self.connect(immediate=True) as conn:
            if channel == "dashboard":
                profile_user_id = str(
                    metadata.get("profile_user_id")
                    or metadata.get("context_user_id")
                    or user_external_id
                ).strip()
                owner_user_id = profile_user_id or str(user_external_id or "").strip()
                if not owner_user_id:
                    raise CommandCenterError(
                        "dashboard command requires an authenticated user identity"
                    )
            else:
                binding = self._require_external_user_binding(
                    conn,
                    channel=channel,
                    external_user_id=user_external_id,
                )
                profile_user_id = str(binding["profile_user_id"]).strip()
                owner_user_id = str(binding["internal_user_id"]).strip()

            if metadata.get("_creation_fingerprint"):
                self.repository.lock_key(conn, f"mission-create:{channel}:{conversation_key}")
            conversation = conn.execute(
                """
                SELECT * FROM command_conversations
                WHERE channel=? AND external_conversation_id=?
                """,
                (channel, conversation_key),
            ).fetchone()
            if not conversation:
                conversation_id = f"conv-{uuid.uuid4().hex[:12]}"
                conn.execute(
                    """
                    INSERT INTO command_conversations
                    (id, channel, external_conversation_id, user_external_id,
                     owner_user_id, profile_user_id, metadata, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        conversation_id,
                        channel,
                        conversation_key,
                        user_external_id or None,
                        owner_user_id,
                        profile_user_id,
                        _json(metadata),
                        now,
                        now,
                    ),
                )
            else:
                conversation_id = conversation["id"]
                conn.execute(
                    """
                    UPDATE command_conversations
                    SET user_external_id=COALESCE(NULLIF(?, ''), user_external_id),
                        owner_user_id=?, profile_user_id=?, metadata=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        user_external_id,
                        owner_user_id,
                        profile_user_id,
                        _json(metadata),
                        now,
                        conversation_id,
                    ),
                )

            if external_message_id:
                duplicate = conn.execute(
                    """
                    SELECT m.*, c.channel
                    FROM command_messages m
                    JOIN command_conversations c ON c.id=m.conversation_id
                    WHERE m.conversation_id=? AND m.external_message_id=?
                    """,
                    (conversation_id, external_message_id),
                ).fetchone()
                if duplicate:
                    if metadata.get("_creation_fingerprint") and _loads(duplicate["metadata"], {}).get("_creation_fingerprint") != metadata["_creation_fingerprint"]:
                        raise InvalidMissionTransition("同一提交标识对应的任务内容已变化，请使用新的提交标识")
                    mission = self._mission_from_message(conn, duplicate["id"])
                    return {
                        "action": "duplicate",
                        "message": self._serialize_message(duplicate),
                        "mission": self._serialize_mission(conn, mission) if mission else None,
                    }

            related_mission = self._resolve_related_mission(
                conn,
                conversation_id=conversation_id,
                content=text,
                reply_to_external_message_id=reply_to_external_message_id,
            )
            if (
                related_mission
                and channel != "dashboard"
                and (
                    not str(related_mission["requested_by"] or "").strip()
                    or str(related_mission["requested_by"] or "").strip()
                    != str(user_external_id or "").strip()
                )
            ):
                raise CommandCenterError(
                    "only the mission requester may approve, reject, cancel, or add feedback"
                )
            route = self._route_inbound(
                conn,
                conversation_id=conversation_id,
                text=text,
                metadata=metadata,
                related_mission=related_mission,
            )
            conn.execute(
                """
                UPDATE command_messages
                SET routing_status='resolved'
                WHERE conversation_id=? AND direction='inbound'
                  AND intent_type='clarification_required'
                  AND routing_status IN ('awaiting_clarification','clarification_sent')
                """,
                (conversation_id,),
            )
            message_id = f"msg-{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO command_messages
                (id, conversation_id, mission_id, direction, external_message_id,
                 reply_to_external_message_id, sender_id, content, intent_type,
                 intent_confidence, intent_reason, execution_requested, routing_status,
                 target_agent_id, resolved_project_id, metadata, created_at)
                VALUES (?, ?, ?, 'inbound', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    message_id,
                    conversation_id,
                    related_mission["id"] if related_mission else None,
                    external_message_id or None,
                    reply_to_external_message_id or None,
                    user_external_id or None,
                    text,
                    route["intent_type"],
                    route["confidence"],
                    route["reason"],
                    int(bool(route["execution_requested"])),
                    route["routing_status"],
                    route.get("target_agent_id") or "optimus",
                    (route.get("project") or {}).get("id") or None,
                    _json(metadata),
                    now,
                ),
            )

            if related_mission and APPROVE_PATTERN.search(text):
                mission = self._decide_approval(
                    conn,
                    related_mission,
                    decision="approved",
                    decided_by=user_external_id or "feishu-user",
                    comment=text,
                )
                return {
                    "action": "approved",
                    "message": self._get_message(conn, message_id),
                    "mission": self._serialize_mission(conn, mission),
                }

            if related_mission and REJECT_PATTERN.search(text):
                mission = self._decide_approval(
                    conn,
                    related_mission,
                    decision="rejected",
                    decided_by=user_external_id or "feishu-user",
                    comment=text,
                )
                return {
                    "action": "rejected",
                    "message": self._get_message(conn, message_id),
                    "mission": self._serialize_mission(conn, mission),
                }

            if related_mission and CANCEL_PATTERN.search(text):
                mission = self._cancel_mission(
                    conn,
                    related_mission,
                    actor=user_external_id or "feishu-user",
                    comment=text,
                )
                return {
                    "action": "cancelled",
                    "message": self._get_message(conn, message_id),
                    "mission": self._serialize_mission(conn, mission),
                }

            if related_mission:
                conn.execute(
                    "UPDATE command_messages SET mission_id=? WHERE id=?",
                    (related_mission["id"], message_id),
                )
                self._add_event(
                    conn,
                    related_mission["id"],
                    "feedback_received",
                    related_mission["status"],
                    related_mission["status"],
                    user_external_id or "feishu-user",
                    text,
                    {"message_id": message_id},
                )
                if related_mission["status"] == "waiting_feedback":
                    failed_steps = conn.execute(
                        """
                        SELECT COUNT(*) AS count FROM mission_steps
                        WHERE mission_id=? AND plan_version=? AND status='failed'
                        """,
                        (related_mission["id"], related_mission["plan_version"]),
                    ).fetchone()["count"]
                    next_status = "dispatching" if failed_steps else "planning"
                    if failed_steps:
                        conn.execute(
                            """
                            UPDATE mission_steps
                            SET status='ready', result_json='{}', lease_owner=NULL,
                                lease_token=NULL,
                                lease_expires_at=NULL, updated_at=?
                            WHERE mission_id=? AND plan_version=? AND status='failed'
                            """,
                            (now, related_mission["id"], related_mission["plan_version"]),
                        )
                    related_mission = self._transition(
                        conn,
                        related_mission,
                        next_status,
                        actor=user_external_id or "feishu-user",
                        detail="User feedback received; orchestration resumed",
                    )
                self._queue_notification(
                    conn,
                    mission=related_mission,
                    text=f"已收到对 {related_mission['id']} 的反馈，擎天柱会纳入后续执行。",
                    event_key=f"feedback-ack:{message_id}",
                    reply_to=external_message_id,
                )
                return {
                    "action": "feedback",
                    "message": self._get_message(conn, message_id),
                    "mission": self._serialize_mission(conn, related_mission),
                }

            if route["intent_type"] in {"discussion", "clarification_required", "finance_operation"}:
                return {
                    "action": (
                        "finance_intake"
                        if route["intent_type"] == "finance_operation"
                        else "discussion"
                        if route["intent_type"] == "discussion"
                        else "clarification"
                    ),
                    "message": self._get_message(conn, message_id),
                    "mission": None,
                    "intent": {
                        "type": route["intent_type"],
                        "suggested_type": route.get("suggested_intent_type", ""),
                        "confidence": route["confidence"],
                        "reason": route["reason"],
                        "execution_requested": route["execution_requested"],
                    },
                    "project_candidates": route.get("project_candidates") or [],
                    "clarification_question": route.get("clarification_question") or "",
                    "target_agent_id": route.get("target_agent_id") or "optimus",
                }

            mission_id = f"mission-{uuid.uuid4().hex[:12]}"
            objective = str(route.get("objective") or text).strip()
            title = str(metadata.get("title") or self._title_from_objective(objective)).strip()[:160]
            project_id = str((route.get("project") or {}).get("id") or "").strip()
            mission_type = PROJECT_TYPE_BY_INTENT[route["intent_type"]]
            reserve_planning = bool(metadata.get("_reserve_planning"))
            initial_status = "planning" if reserve_planning else "received"
            planning_owner = (
                str(
                    metadata.get("_planning_owner")
                    or user_external_id
                    or "dashboard-planner"
                ).strip()
                if reserve_planning
                else None
            )
            planning_lease_expires_at = (
                _iso(_now() + timedelta(seconds=120))
                if reserve_planning
                else None
            )
            mission_context = {
                "source": channel,
                "profile_user_id": profile_user_id,
                "mission_type": mission_type,
                "intent_decision": {
                    "type": route["intent_type"],
                    "confidence": route["confidence"],
                    "reason": route["reason"],
                    "execution_requested": route["execution_requested"],
                },
                "user_context": bind_guidance(
                    metadata.get("context"), project_id, mission_type, graph,
                    feedback=project_feedback(conn, owner_user_id, project_id, mission_type),
                    rules=project_rules(owner_user_id, project_id, mission_type),
                ),
                "metadata": metadata,
            }
            conn.execute(
                """
                INSERT INTO orchestration_missions
                (id, conversation_id, source_message_id, title, objective, status,
                 project_id, mission_type, requested_by, owner_user_id, context_json,
                 lease_owner, lease_expires_at, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mission_id,
                    conversation_id,
                    message_id,
                    title,
                    objective,
                    initial_status,
                    project_id or None,
                    mission_type,
                    user_external_id or None,
                    owner_user_id,
                    _json(mission_context),
                    planning_owner,
                    planning_lease_expires_at,
                    now,
                    now,
                ),
            )
            conn.execute(
                "UPDATE command_messages SET mission_id=? WHERE id=?",
                (mission_id, message_id),
            )
            mission = conn.execute(
                "SELECT * FROM orchestration_missions WHERE id=?",
                (mission_id,),
            ).fetchone()
            self._add_event(
                conn,
                mission_id,
                "mission_received",
                None,
                initial_status,
                user_external_id or "feishu-user",
                objective,
                {
                    "message_id": message_id,
                    "channel": channel,
                    "preplanned": reserve_planning,
                    "mission_type": mission_type,
                    "project_id": project_id,
                    "intent_confidence": route["confidence"],
                },
            )
            self._queue_notification(
                conn,
                mission=mission,
                text=(
                    f"已收到任务：{title}\n"
                    f"任务编号：{mission_id}\n"
                    "擎天柱正在梳理目标、风险和协作计划。计划生成后会请您批准，批准前不会执行。"
                ),
                event_key=f"received:{mission_id}",
                reply_to=external_message_id,
            )
            self._sync_mission_ledger_safe(conn, mission_id)
            return {
                "action": "mission_created",
                "message": self._get_message(conn, message_id),
                "mission": self._serialize_mission(conn, mission),
                "intent": {
                    "type": route["intent_type"],
                    "confidence": route["confidence"],
                    "reason": route["reason"],
                    "execution_requested": True,
                },
            }

