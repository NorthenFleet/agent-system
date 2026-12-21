"""Progress comes from step outcomes in the selected plan, never from estimates."""
import pytest
from services.command_center.routing import InboundRoutingMixin


def _step(name, state, agent="raphael", **extra):
    return dict(id=name, title=name, status=state, agent_id=agent, **extra)


def _view(status, steps, **extra):
    mission = dict(id="chosen", status=status, steps=steps, **extra)
    return InboundRoutingMixin()._workbench_item(mission, task_ledger=[], project_lookup={})


def test_workbench_counts_only_completed_steps_and_prefers_running_over_earlier_waits():
    item = _view("running", [
        _step("draft", "completed"),
        _step("qa", "ready", dependencies=["edit"]),
        _step("publish", "ready", approval_required=True, step_approval={"status": "pending"}),
        _step("edit", "running", "leonardo"),
    ])
    assert item["progress"] == 25
    assert item["current_agent_id"] == "leonardo"
    assert item["active_step"]["title"] == "edit"
    assert item["execution_label"] == "执行中"
    assert item["steps_summary"]["waiting_dependency"] == 1
    assert item["steps_summary"]["waiting_approval"] == 1


@pytest.mark.parametrize("status,label", [
    ("received", "已接收"), ("planning", "规划中"), ("awaiting_approval", "等待计划审批"),
    ("dispatching", "派发中"), ("waiting_feedback", "等待用户反馈"), ("cancelled", "任务已取消"),
])
def test_unplanned_mission_has_no_guessed_progress(status, label):
    row = _view(status, [])
    assert row["progress"] == 0
    assert row["execution_label"] == label
    assert row["active_step"] is None


def test_all_steps_done_is_separate_from_final_acceptance():
    row = _view("evaluating", [_step("edit", "completed")])
    assert row["progress"] == 100
    assert row["execution_label"] == "验收中"
    assert row["active_step"] is None
    assert row["current_agent_id"] == "optimus"


def test_step_approval_and_pending_recovery_distinguished():
    row = _view("running", [_step("upload", "ready", approval_required=True,
                                  step_approval={"status": "pending"})])
    assert row["execution_label"] == "等待步骤审批"
    assert "upload" in row["waiting_reason"]
    row = _view("waiting_feedback", [_step("upload", "failed")],
                compensations=[{"status":"pending", "plan_version": 1}], plan_version=1)
    assert row["execution_label"] == "等待补偿处理"
    assert row["progress"] == 0


def test_expired_lease_is_not_displayed_as_confirmed_activity():
    row = _view("running", [_step("stale", "running", lease_expires_at="2020-01-01T00:00:00+00:00")])
    assert row["execution_label"] == "执行待核实"
    assert row["steps_summary"]["running"] == 0
    assert row["progress"] == 0


def test_agent_space_respects_selected_mission_and_dependency_names(monkeypatch):
    service = InboundRoutingMixin()
    nodes = [{"id": name, "node_type": "agent", "agent_id": name, "name": name}
             for name in ("optimus","raphael","leonardo","jazz")]
    chosen = dict(id="chosen", status="running", steps=[
        _step("design", "completed"),
        _step("review", "ready", dependencies=["build"]),
        _step("build", "running", "leonardo"),
    ])
    other = dict(id="other", status="running", steps=[_step("other job", "running", "jazz")])
    monkeypatch.setattr(service, "list_missions", lambda **kw: [other,chosen], raising=False)
    monkeypatch.setattr(service, "get_mission", lambda *a, **kw: chosen, raising=False)
    monkeypatch.setattr(service, "_load_task_ledger", lambda: [])
    monkeypatch.setattr(service, "_project_lookup", lambda: {})
    monkeypatch.setattr("services.command_center.routing.unified_data_manager.get_agent_organization_document",
                        lambda: {"nodes": nodes})
    view = service.agent_space(mission_id="chosen")
    agents = {n["id"]:n for n in view["nodes"]}
    assert agents["raphael"]["progress"] == 50
    assert agents["raphael"]["execution_label"] == "等待前置步骤"
    assert "build" in agents["raphael"]["waiting_reason"]
    assert agents["optimus"]["progress"] == 33
    assert agents["leonardo"]["progress"] == 0
    assert agents["leonardo"]["execution_label"] == "执行中"
    assert agents["jazz"]["steps_summary"]["total"] == 0
    assert agents["jazz"]["progress"] == 0
    # Other work still belongs in the global activity overview, without
    # passing its completion fraction off as progress on the selected mission.
    assert agents["jazz"]["status"] == "working"
    assert "其他任务" in agents["jazz"]["execution_label"]
    assert agents["jazz"]["current_task"] == "other job"
    assert agents["jazz"]["active_mission_count"] == 1


def test_waiting_for_write_verification_without_a_compensation_entry():
    row = _view("waiting_feedback", [_step("send", "failed")],
                effects=[{"status": "unknown", "step_id": "send", "plan_version": 2}],
                plan_version=2)
    assert row["execution_label"] == "写入待核实"
    assert "重试" in row["waiting_reason"]
