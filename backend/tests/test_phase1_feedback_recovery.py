"""Feedback via a message must respect the same recovery fences as task feedback."""
import hashlib
import json

import pytest

from services.command_center import routing
from services.command_center_service import CommandCenterError, CommandCenterService


@pytest.fixture
def service(tmp_path, monkeypatch):
    # Keep these tests off the live guidance service and project database.
    monkeypatch.setattr(routing, "guidance_catalog", lambda: {"status": "unavailable"})
    return CommandCenterService(
        str(tmp_path / "feedback.db"),
        project_provider=lambda: [
            {"id": "fixture", "name": "反馈演练", "project_type": "software", "status": "active"}
        ],
    )


def failed_mission(service, channel, *, write):
    if channel == "feishu":
        service.upsert_external_user_binding(
            channel="feishu", external_user_id="owner", internal_user_id="19", profile_user_id="19"
        )
        mission = service.process_inbound(
            channel="feishu", external_conversation_id="room", user_external_id="owner",
            external_message_id="request", content="执行反馈演练任务",
            metadata={"intent_type": "software_project", "intent_confidence": 0.99,
                      "project_id": "fixture", "execution_requested": True},
        )["mission"]
    else:
        mission = service.create_mission(objective="执行反馈演练任务", requested_by="owner")
    mid = mission["id"]
    service.claim_planning_mission("planner")
    service.save_plan(mid, {"summary": "反馈演练", "steps": [{
        "title": "记录演练结果" if write else "检查演练结果",
        "agent_id": "optimus", "task_type": "coordination", "depends_on": [],
        "side_effect": write, "resources": ["fixture://result"], "max_attempts": 2,
    }]})
    service.approve(mid, decided_by="owner")
    service.activate_approved_missions()
    step = service.claim_ready_steps("worker")[0]
    if write:
        # Simulate loss of the worker after a possible write, before its receipt.
        with service.connect(immediate=True) as conn:
            conn.execute("UPDATE mission_steps SET lease_expires_at='2000-01-01T00:00:00+00:00' WHERE id=?",
                         (step["id"],))
        assert service.requeue_stale_steps() == 1
    else:
        service.complete_step(step["id"], result={"error": "未找到演练结果"}, success=False,
                              actor="worker", lease_token=step["lease_token"])
    service.claim_evaluation_mission("evaluator")
    assert service.get_mission(mid)["status"] == "waiting_feedback"
    return mid, step["id"]


def feedback(service, mid, channel, sender="owner"):
    text = f"补充说明，继续检查 {mid}"
    if channel == "task":
        return service.add_feedback(mid, actor=sender, content=text)
    return service.process_inbound(
        channel=channel, external_conversation_id="room" if channel == "feishu" else "dashboard:owner",
        user_external_id=sender, external_message_id="reply", content=text,
    )["mission"]


@pytest.mark.parametrize("channel", ["feishu", "dashboard", "task"])
@pytest.mark.parametrize("missing_case", [False, True])
def test_lost_write_stays_blocked_even_if_compensation_is_missing(service, channel, missing_case):
    mid, sid = failed_mission(service, channel, write=True)
    before = service.get_mission(mid)
    assert before["effects"][0]["status"] == "unknown"
    assert before["compensations"][0]["status"] == "pending_approval"
    if missing_case:
        # Incomplete legacy ledger: an unresolved effect must itself prevent replay.
        with service.connect(immediate=True) as conn:
            conn.execute("DELETE FROM mission_compensations WHERE step_id=?", (sid,))
    current = feedback(service, mid, channel)
    assert current["status"] == "waiting_feedback"
    assert current["steps"][0]["status"] == "failed"
    assert current["steps"][0]["result"] == before["steps"][0]["result"]
    assert current["effects"][0]["status"] == "unknown"
    assert not service.activate_approved_missions()
    assert not service.claim_ready_steps("replacement")
    if channel != "task":
        feedback(service, mid, channel)
    events = service.get_mission_run_ledger(mid)["events"]
    assert sum(e["event_type"] == "feedback_received" for e in events) == 1
    if channel == "feishu":
        with service.connect() as conn:
            replies = conn.execute("SELECT * FROM notification_outbox WHERE reply_to='reply'").fetchall()
        assert len(replies) == 1


@pytest.mark.parametrize("channel", ["feishu", "dashboard", "task"])
def test_controlled_recovery_retains_evidence_and_requires_new_plan(service, channel):
    mid, sid = failed_mission(service, channel, write=False)
    result = {"error": "旧批次不可再用", "recovery_control": {"requires_replan": True}}
    with service.connect(immediate=True) as conn:
        conn.execute("UPDATE mission_steps SET result_json=? WHERE id=?", (json.dumps(result), sid))
    current = feedback(service, mid, channel)
    assert current["status"] == "planning"
    assert current["steps"][0]["status"] == "failed"
    assert current["steps"][0]["result"] == result
    assert not service.claim_ready_steps("replacement")


@pytest.mark.parametrize("channel", ["feishu", "dashboard", "task"])
def test_safe_read_only_retry_preserves_normal_flow(service, channel):
    mid, sid = failed_mission(service, channel, write=False)
    with service.connect() as conn:
        prior = conn.execute("SELECT result_json FROM mission_steps WHERE id=?", (sid,)).fetchone()[0]
    assert feedback(service, mid, channel)["status"] == "dispatching"
    service.activate_approved_missions()
    retried = service.claim_ready_steps("replacement")
    assert [(step["id"], step["attempt_count"]) for step in retried] == [(sid, 2)]
    assert not retried[0]["result"]
    events = service.get_mission_run_ledger(mid)["events"]
    archived = [e["metadata"] for e in events if e["event_type"] == "step_retry_requested"]
    assert len(archived) == 1
    assert archived[0]["step_id"] == sid and archived[0]["attempt"] == 1
    assert archived[0]["result_hash"] == hashlib.sha256(prior.encode()).hexdigest()
    assert "未找到演练结果" not in json.dumps(archived, ensure_ascii=False)


def test_only_requester_can_resume_external_mission(service):
    mid, _ = failed_mission(service, "feishu", write=False)
    service.upsert_external_user_binding(
        channel="feishu", external_user_id="other", internal_user_id="20", profile_user_id="20"
    )
    with pytest.raises(CommandCenterError, match="requester"):
        feedback(service, mid, "feishu", sender="other")
    assert service.get_mission(mid)["status"] == "waiting_feedback"


def test_write_receipt_alone_is_enough_to_prevent_replay(service):
    mid, sid = failed_mission(service, "task", write=True)
    with service.connect(immediate=True) as conn:
        conn.execute("DELETE FROM mission_compensations WHERE step_id=?", (sid,))
        conn.execute("DELETE FROM mission_effects WHERE step_id=?", (sid,))
    state = feedback(service, mid, "task")
    assert state["status"] == "waiting_feedback"
    assert state["steps"][0]["result"]["side_effects"][0]["status"] == "unknown"


def test_verified_absence_can_move_to_a_new_plan_despite_old_unknown_receipt(service):
    mid, _ = failed_mission(service, "feishu", write=True)
    case = service.get_mission(mid)["compensations"][0]
    service.decide_compensation(
        case["id"], expected_mission_id=mid, contract_hash=case["contract_hash"],
        decision="approved", decided_by="owner",
    )
    verification = service.claim_ready_compensation("verifier")
    service.complete_compensation(
        case["id"], lease_token=verification["lease_token"], actor="verifier",
        result={"status": "not_needed", "summary": "目标不存在，未写入",
                "receipt_ref": "fixture:absent", "evidence_refs": ["fixture:absent"]},
    )
    state = service.add_feedback(mid, actor="owner", content="以核实结果重新规划", replan=True)
    assert state["status"] == "planning"
    assert state["effects"][0]["status"] == "not_applied"
    assert state["steps"][0]["result"]["side_effects"][0]["status"] == "unknown"
