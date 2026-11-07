"""Shared constants and helpers for the command-center package."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from services.business_flow_service import MISSION_LIFECYCLE

MISSION_STATES = tuple(MISSION_LIFECYCLE)

COMMAND_CENTER_REQUIRED_TABLES = (
    "command_conversations",
    "command_messages",
    "command_external_user_bindings",
    "orchestration_missions",
    "mission_runs",
    "mission_plan_versions",
    "mission_steps",
    "mission_step_approvals",
    "mission_effects",
    "mission_compensations",
    "mission_approvals",
    "mission_events",
    "mission_context_bindings",
    "workflow_runs",
    "mission_artifacts",
    "mission_evidence",
    "mission_acceptance_gates",
    "notification_outbox",
    "notification_deliveries",
    "command_center_workers",
    "agent_teams",
    "agent_team_roles",
    "agent_instances",
    "shared_tasks",
    "shared_task_dependencies",
    "task_claims",
    "agent_task_context_bindings",
    "agent_messages",
    "team_events",
)

TERMINAL_MISSION_STATES = {"completed", "failed", "cancelled"}
ACTIVE_STEP_STATES = {"running"}
TERMINAL_STEP_STATES = {"completed", "failed", "cancelled"}

MISSION_TRANSITIONS = {
    state: set(next_states)
    for state, next_states in MISSION_LIFECYCLE.items()
}

APPROVE_PATTERN = re.compile(r"^(批准|同意|通过|approve)\b", re.IGNORECASE)
REJECT_PATTERN = re.compile(r"^(驳回|拒绝|reject)\b", re.IGNORECASE)
CANCEL_PATTERN = re.compile(r"^(取消|停止|终止|cancel)\b", re.IGNORECASE)
MISSION_ID_PATTERN = re.compile(r"(mission-[a-f0-9]{12})", re.IGNORECASE)

INTENT_TYPES = {
    "discussion",
    "software_project",
    "document_project",
    "finance_operation",
    "mission_control",
    "clarification_required",
}
PROJECT_INTENT_TYPES = {"software_project", "document_project"}
PROJECT_TYPE_BY_INTENT = {
    "software_project": "software",
    "document_project": "document",
}
DISCUSSION_MARKERS = (
    "讨论",
    "分析",
    "给出方案",
    "方案如何",
    "是否可行",
    "评估一下",
    "怎么看",
    "解释",
    "介绍",
    "建议",
)
EXECUTION_MARKERS = (
    "执行",
    "开始开发",
    "开始实现",
    "开始撰写",
    "实施",
    "修复",
    "开发",
    "实现",
    "编写",
    "撰写",
    "生成",
    "创建",
    "部署",
    "修改",
    "优化",
    "重构",
)
SOFTWARE_MARKERS = (
    "程序",
    "代码",
    "接口",
    "api",
    "前端",
    "后端",
    "数据库",
    "bug",
    "软件",
    "3021",
    "openclaw",
    "one-sim",
)
DOCUMENT_MARKERS = (
    "论文",
    "文档",
    "报告",
    "文章",
    "章节",
    "专利",
    "教材",
    "课程",
    "课件",
    "手册",
)
FINANCE_MARKERS = (
    "财务",
    "经费",
    "预算",
    "报销",
    "发票",
    "付款",
    "收款",
    "银行流水",
    "对账",
    "入账",
    "支出",
    "冲销",
)
COMMAND_CENTER_AGENT_NAMES = {
    "optimus": "擎天柱",
    "wheeljack": "千斤顶",
    "ironhide": "铁皮",
    "ultra-magnus": "通天晓",
    "ratchet": "救护车",
    "perceptor": "感知器",
    "jazz": "爵士",
    "shockwave": "震荡波",
    "soundwave": "声波",
    "bumblebee": "大黄蜂",
    "leonardo": "李奥纳多",
    "raphael": "拉斐尔",
    "donatello": "多纳泰罗",
    "michelangelo": "米开朗基罗",
    "command-center": "指挥中心",
}

EXECUTION_CONFIRM_PATTERN = re.compile(
    r"^(同意|确认|批准)?[，,：:\s]*(按(刚才|上述|这个)?方案)?[，,：:\s]*(执行|开始|继续|实施)",
    re.IGNORECASE,
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None = None) -> str:
    return (value or _now()).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value if value is not None else {}, ensure_ascii=False, default=str)


def _loads(value: str | None, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return fallback
