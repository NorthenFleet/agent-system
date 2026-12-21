"""One read-only projection for mission and per-agent step progress."""
from collections import Counter
from datetime import datetime
from typing import Any

from services.command_center.common import _now


def _expired(stamp: str | None) -> bool:
    if not stamp:
        return False
    try:
        return datetime.fromisoformat(stamp) <= _now()
    except (TypeError, ValueError):
        return True


def _state(step, by_id):
    state = step.get("status")
    if state == "running" and _expired(step.get("lease_expires_at")):
        return "unverified"
    if state == "awaiting_approval":
        return "waiting_approval"
    if state == "ready":
        if any(by_id.get(dep, {}).get("status") != "completed" for dep in step.get("dependencies") or []):
            return "waiting_dependency"
        approval = step.get("step_approval") or {}
        if step.get("approval_required") and (
            approval.get("status") != "approved" or _expired(approval.get("expires_at"))
        ):
            return "waiting_approval"
    return state


_PHASES = {
    "received": "已接收", "planning": "规划中", "awaiting_approval": "等待计划审批",
    "dispatching": "派发中", "waiting_feedback": "等待用户反馈", "evaluating": "验收中",
    "completed": "任务已完成", "cancelled": "任务已取消", "failed": "任务失败",
}
_STEP_LABELS = {
    "running": "执行中", "unverified": "执行待核实", "failed": "步骤失败",
    "waiting_approval": "等待步骤审批", "ready": "等待领取",
    "waiting_dependency": "等待前置步骤", "draft": "待派发",
}


def execution_progress(mission: dict[str, Any], *, agent_id: str = "") -> dict[str, Any]:
    """Use all steps to resolve dependencies, but count only the requested scope."""
    phase = mission.get("status")
    # Replanning retains old steps in the detail response until the new plan is saved.
    steps = [] if phase == "planning" else (mission.get("steps") or [])
    by_id = {s["id"]: s for s in steps}
    rows = [(s, _state(s, by_id)) for s in steps if not agent_id or s.get("agent_id") == agent_id]
    counts = Counter(state for _, state in rows)
    total = len(rows)
    completed = counts["completed"]
    summary = {key: counts[key] for key in (
        "completed", "running", "failed", "waiting_dependency", "waiting_approval", "cancelled", "unverified",
    )}
    summary.update(total=total, pending=sum(counts[k] for k in (
        "draft", "ready", "waiting_dependency", "waiting_approval",
    )))
    step = None
    label = _PHASES.get(phase, "等待执行")
    reason = ""
    if agent_id and not rows:
        label = "空闲"
    elif phase in {"cancelled", "completed", "failed"}:
        if phase == "failed":
            reason = mission.get("last_error") or "任务执行失败，需要处理"
    elif agent_id and completed == total:
        label = "步骤已完成"
    elif phase == "waiting_feedback":
        step = next((s for s, state in rows if state == "failed"), None)
        reason = mission.get("last_error") or "等待用户补充反馈后继续推进"
        if any(c.get("status") != "completed" and c.get("plan_version") == mission.get("plan_version")
               for c in mission.get("compensations") or []):
            label, reason = "等待补偿处理", "仍有未完成的核实或补偿，暂不重试"
        elif any(e.get("status") == "unknown" and e.get("plan_version") == mission.get("plan_version")
                 for e in mission.get("effects") or []):
            label, reason = "写入待核实", "写入结果未知，核实前暂停重试"
        elif any(((s.get("result") or {}).get("recovery_control") or {}).get("requires_replan")
                 for s, state in rows if state == "failed"):
            label = "等待重新规划"
    elif phase == "awaiting_approval":
        reason = "等待您审批擎天柱生成的执行计划"
    elif phase == "running":
        first = {state: s for s, state in reversed(rows)}
        state = next((key for key in _STEP_LABELS if key in first), None)
        if state:
            step = first[state]
            label = _STEP_LABELS[state]
            title = step.get("title") or "当前步骤"
            if state == "waiting_dependency":
                names = [by_id.get(d, {}).get("title") or "未找到的前置步骤"
                         for d in step.get("dependencies") or [] if by_id.get(d, {}).get("status") != "completed"]
                reason = "尚未完成：" + "、".join(names)
            elif state == "waiting_approval":
                reason = f"需审批步骤「{title}」"
            elif state == "unverified":
                reason = f"「{title}」租约已失效，等待核实执行结果"
            elif state == "failed":
                reason = f"「{title}」执行失败，待处理"
        elif total and completed == total:
            label = "等待验收"
    return {
        "steps_summary": summary,
        "progress": round(completed * 100 / total) if total else 0,
        "active_step": step, "execution_label": label, "waiting_reason": reason,
    }
