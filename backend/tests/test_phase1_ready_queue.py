"""Real command-center claims against a private SQLite database."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from services.command_center_service import CommandCenterService


def test_malformed_dependency_record_cannot_stop_unrelated_work(tmp_path):
    service, mission_id = _activate(tmp_path, [[], [], []])
    with service.connect(immediate=True) as conn:
        conn.execute("UPDATE mission_steps SET dependencies_json='broken' WHERE title='S1'")
        conn.execute("UPDATE mission_steps SET dependencies_json='{}' WHERE title='S2'")
    assert [step["title"] for step in service.claim_ready_steps("worker", limit=1)] == ["S3"]
    assert [s["attempt_count"] for s in service.get_mission(mission_id)["steps"]] == [0, 0, 1]


def _activate(tmp_path, dependencies, *, approval_at=()):
    service = CommandCenterService(str(tmp_path / "queue.db"), project_provider=lambda: [])
    return service, _add_mission(service, dependencies, approval_at=approval_at)


def _add_mission(service, dependencies, *, approval_at=()):
    mission = service.create_mission(objective="验证独立步骤领取", requested_by="admin")
    service.claim_planning_mission("planner")
    steps = [
        {
            "order_index": index,
            "title": f"S{index}",
            "task_type": "coordination",
            "agent_id": "optimus",
            "depends_on": deps,
            "approval_required": index in approval_at,
            "max_attempts": 1,
        }
        for index, deps in enumerate(dependencies, 1)
    ]
    service.save_plan(mission["id"], {"summary": "并行执行", "steps": steps})
    service.approve(mission["id"], decided_by="admin")
    assert service.activate_approved_missions() == 1
    return mission["id"]


def test_blocked_dependencies_do_not_spend_capacity_and_resume_in_order(tmp_path):
    service, mission_id = _activate(tmp_path, [[], [1], [1], []])
    first, = service.claim_ready_steps("primary", limit=1)
    assert first["title"] == "S1"
    batch = service.claim_ready_steps("parallel", limit=2)
    assert [step["title"] for step in batch] == ["S4"]
    steps = service.get_mission(mission_id)["steps"]
    assert [step["attempt_count"] for step in steps] == [1, 0, 0, 1]
    service.complete_step(
        first["id"], result={"success": True, "output": "done"},
        success=True, actor="optimus", lease_token=first["lease_token"],
    )
    assert [s["title"] for s in service.claim_ready_steps("next", limit=1)] == ["S2"]
    assert [s["title"] for s in service.claim_ready_steps("last", limit=1)] == ["S3"]


def test_pending_approval_does_not_delay_independent_step_or_spend_grant(tmp_path):
    service, mission_id = _activate(tmp_path, [[], [], []], approval_at={1})
    claimed = service.claim_ready_steps("runner", limit=1)
    assert [step["title"] for step in claimed] == ["S2"]
    snapshot = service.get_mission(mission_id)
    assert [s["status"] for s in snapshot["steps"]] == ["awaiting_approval", "running", "ready"]
    grant, = snapshot["step_approvals"]
    assert grant["status"] == "pending"
    service.decide_step_approval(
        mission_id, snapshot["steps"][0]["id"], approval_id=grant["id"],
        contract_hash=grant["contract_hash"], decision="approved", decided_by="admin",
    )
    approved, = service.claim_ready_steps("authorized", limit=1)
    assert approved["title"] == "S1"
    assert approved["step_approval"]["status"] == "consumed"
    assert [s["title"] for s in service.claim_ready_steps("last", limit=1)] == ["S3"]


def test_concurrent_workers_pass_blocked_head_and_keep_distinct_leases(tmp_path):
    service, mission_id = _activate(tmp_path, [[], [1], [1], [], []])
    service.claim_ready_steps("primary", limit=1)
    start = Barrier(2)

    def claim(owner):
        start.wait(timeout=10)
        return service.claim_ready_steps(owner, limit=1)

    with ThreadPoolExecutor(max_workers=2) as pool:
        batches = list(pool.map(claim, ["alice", "bob"]))
    assert [len(batch) for batch in batches] == [1, 1]
    leased = [batch[0] for batch in batches]
    assert {step["title"] for step in leased} == {"S4", "S5"}
    assert [step["lease_owner"] for step in leased] == ["alice", "bob"]
    assert len({step["lease_token"] for step in leased}) == 2
    assert service.claim_ready_steps("late", limit=1) == []
    assert [s["attempt_count"] for s in service.get_mission(mission_id)["steps"]] == [1, 0, 0, 1, 1]


def test_dependency_backlog_cannot_starve_a_later_independent_step(tmp_path):
    service, _ = _activate(tmp_path, [[]] + [[1]] * 11)
    for _ in range(5):
        _add_mission(service, [[]] + [[1]] * 11)
    independent = _add_mission(service, [[]])
    batch = service.claim_ready_steps("runner", limit=7)
    assert len(batch) == 7
    assert all(s["title"] == "S1" for s in batch)
    assert batch[-1]["mission_id"] == independent


def test_no_capacity_neither_claims_nor_requests_approval(tmp_path):
    service, mission_id = _activate(tmp_path, [[], []], approval_at={1})
    assert service.claim_ready_steps("full", limit=0) == []
    assert service.claim_ready_steps("overloaded", limit=-1) == []
    snapshot = service.get_mission(mission_id)
    assert snapshot["step_approvals"] == []
    assert [s["status"] for s in snapshot["steps"]] == ["ready", "ready"]


def test_exhausted_attempt_budget_does_not_delay_next_step(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMAND_CENTER_RECOVERY_CONTROL_ENABLED", "true")
    service, mission_id = _activate(tmp_path, [[], []])
    with service.connect(immediate=True) as conn:
        conn.execute(
            "UPDATE mission_steps SET attempt_count=1 WHERE mission_id=? AND order_index=1",
            (mission_id,),
        )
    assert [s["title"] for s in service.claim_ready_steps("runner", limit=1)] == ["S2"]
    first = service.get_mission(mission_id)["steps"][0]
    assert first["status"] == "failed"
    assert first["result"]["recovery_control"]["reason_code"] == "attempt_budget_exhausted"
