"""Command-center pilot. Only the SSH process is substituted by a bounded local process."""
import asyncio
import json
import sys
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from routers import command_center_router as api
from services.command_center_service import CommandCenterService
from services.work_run_service import WorkRunService
from tests.test_cluster_admission import ready, ADMIN, host_record

BASE = "/api/v3/command-center"
PLAN = BASE + "/remote-execution/plan"
BODY = {"request_id": "remote-unique-001", "node_id": "fixture", "tailscale_id": "nTest"}


@pytest.fixture()
def pilot(tmp_path, ready, monkeypatch):
    snapshot, root = ready
    runs = WorkRunService(str(tmp_path / "pilot.db"))
    service = CommandCenterService(repository=runs.repository, project_provider=lambda: [])
    app = FastAPI()
    app.include_router(api.router)
    cfg = SimpleNamespace(admin=dict(ADMIN, username="admin"), cc=service, runs=runs, root=root,
                          calls=[], login=True, snapshot=snapshot, code="print('Linux 6.8 x86_64')", on_start=None)
    app.dependency_overrides[api.get_current_user] = lambda: cfg.admin
    app.dependency_overrides[api.get_db] = lambda: None
    cfg.account = SimpleNamespace(id=42, is_active=True, role="admin", username="admin")
    app.dependency_overrides[api.get_user_service] = lambda: SimpleNamespace(
        get_active_user_by_id=lambda uid: cfg.account if uid == cfg.account.id else None)
    monkeypatch.setattr(api, "command_center_service", service)
    from services import cluster_inventory_service, auth_settings_service
    monkeypatch.setattr(cluster_inventory_service.ClusterInventoryService, "snapshot", lambda self: cfg.snapshot)
    monkeypatch.setattr(auth_settings_service, "is_login_enabled", lambda db: cfg.login)

    async def local(*args, **kwargs):
        cfg.calls.append(args)
        if cfg.on_start:
            cfg.on_start()
        return await cfg.spawn(sys.executable, "-c", cfg.code, **kwargs)

    cfg.spawn = asyncio.create_subprocess_exec
    monkeypatch.setattr(asyncio, "create_subprocess_exec", local)
    with TestClient(app) as client:
        cfg.client = client
        yield cfg


def plan(p):
    res = p.client.post(PLAN, json=BODY)
    assert res.status_code in (200, 201), res.text[:160]
    m = res.json()
    assert m["status"] == "awaiting_approval"
    p.mid, p.sid = m["id"], m["steps"][0]["id"]
    p.url = f"{BASE}/missions/{p.mid}/steps/{p.sid}/remote-execute"
    return m


def approve(p):
    plan(p)
    assert p.client.post(p.url).status_code == 409
    res = p.client.post(f"{BASE}/missions/{p.mid}/approve", json={})
    assert res.status_code == 200, res.text[:160]
    p.cc.activate_approved_missions()
    m = p.cc.get_mission(p.mid)
    if m["steps"][0]["status"] == "ready":
        assert p.client.post(p.url).status_code == 200
        m = p.cc.get_mission(p.mid)
    a = m["steps"][0]["step_approval"]
    p.proof = {"approval_id":a["id"], "contract_hash":a["contract_hash"]}
    assert a["status"] == "pending" and not p.calls
    res = p.client.post(f"{BASE}/missions/{p.mid}/steps/{p.sid}/approve",
                        json={"approval_id": a["id"], "contract_hash": a["contract_hash"]})
    assert res.status_code == 200, res.text[:160]
    assert not p.calls


def test_admission_never_sends_with_login_disabled_or_development(pilot):
    p = pilot
    p.login = False
    res = p.client.get(BASE + "/remote-execution")
    assert res.status_code == 200
    assert not res.json()["enabled"]
    assert p.client.post(PLAN, json=BODY).status_code == 403
    p.login = True
    for user in (dict(ADMIN, role="viewer"), dict(ADMIN, auth_mode="development")):
        p.admin = user
        assert p.client.post(PLAN, json=BODY).status_code == 403
    assert not p.calls and not p.cc.list_missions()


def test_fixed_plan_is_immutable_and_idempotent(pilot):
    p = pilot
    assert p.client.post(PLAN, json=dict(BODY, command="echo")).status_code == 422
    mission = plan(p)
    assert plan(p)["id"] == mission["id"]
    assert len(p.cc.list_missions()) == 1
    assert mission["remote_executions"][0]["status"] == "registered"
    assert mission["steps"][0]["input"]["cluster_operation"]["operation"] == "host.info"
    assert p.client.post(PLAN, json=dict(BODY, tailscale_id="nChanged")).status_code in (403,409)
    assert not p.calls


def test_receipt_and_history_survive_reconnect_without_redispatch(pilot):
    p = pilot
    approve(p)
    res = p.client.post(p.url,json=p.proof)
    assert res.status_code == 200, res.text[:180]
    m = res.json()
    assert m["steps"][0]["status"] == "completed"
    r = m["remote_executions"][0]
    assert r["status"] == "confirmed" and r["remote_outcome"] == "confirmed"
    assert r["run_id"] == m["steps"][0]["work_run_id"]
    assert r["summary"] == "Linux 6.8 x86_64"
    assert r["node_id"] == "fixture" and r["attempt"] == 1
    assert [e["sequence"] for e in r["events"]] == [1,2,3]
    assert p.runs.get(r["run_id"])["status"] == "completed"
    assert p.client.post(p.url).json()["remote_executions"] == [r]
    assert len(p.calls) == 1 and p.calls[0][-1] == "/usr/bin/uname -srm"
    cc = CommandCenterService(repository=p.runs.repository, project_provider=lambda: [])
    assert cc.get_mission(p.mid)["remote_executions"] == [r]
    page = cc._workbench_item(cc.list_missions()[0], task_ledger=[], project_lookup={})
    assert page["remote_executions"] == [r]
    assert "lease_token" not in json.dumps(r)
    assert "id_ed25519" not in json.dumps(r)


@pytest.mark.parametrize("change", ["rotation","owner","offline","disabled","step_mismatch"])
def test_recheck_before_using_approval(pilot, change, monkeypatch):
    p = pilot
    approve(p)
    if change == "rotation":
        (p.root / "known_hosts").write_text(host_record(b"B"))
    if change == "owner":
        p.admin = dict(ADMIN, sub="43")
    if change == "disabled":
        monkeypatch.setenv("CLUSTER_HOST_INFO_ENABLED","0")
    if change == "offline":
        p.snapshot["nodes"][0]["network"]["state"]="offline"
    if change == "step_mismatch":
        p.url = p.url.replace(p.sid, "step-absent")
    assert p.client.post(p.url,json=p.proof).status_code in (403,404,409)
    assert not p.calls and not p.runs.list()
    assert p.cc.get_mission(p.mid)["steps"][0]["step_approval"]["status"] == "approved"


@pytest.mark.parametrize("code",["import sys;sys.exit(255)", "print('arbitrary secret')"])
def test_transport_ambiguity_stays_held_after_feedback(pilot,code):
    p = pilot
    approve(p)
    p.code = code
    m = p.client.post(p.url,json=p.proof).json()
    r = m["remote_executions"][0]
    assert r["status"] == "unverified" and not r["summary"]
    assert "arbitrary secret" not in json.dumps(m)
    assert p.runs.get(r["run_id"])["status"] == "blocked"
    p.cc.claim_evaluation_mission("reviewer")
    assert p.cc.get_mission(p.mid)["status"] == "waiting_feedback"
    feedback = p.cc.add_feedback(p.mid,actor="42",content="继续")
    assert feedback["status"] == "waiting_feedback"
    assert p.client.post(p.url).json()["remote_executions"][0]["status"] == "unverified"
    assert len(p.calls) == 1


def test_cancel_during_transport_never_marks_remote_stopped_or_delivered(pilot):
    p = pilot
    approve(p)
    seen = []
    def stop():
        seen.append(p.cc.get_mission(p.mid)["remote_executions"][0]["status"])
        p.cc.cancel(p.mid, actor="42")
    p.on_start = stop
    p.code = "import time;time.sleep(3);print('Linux 6.8 x86_64')"
    m = p.client.post(p.url,json=p.proof).json()
    assert seen == ["dispatching"]
    assert m["status"] == "cancelled"
    r = m["remote_executions"][0]
    assert r["stop_status"] == "pending" and r["remote_outcome"] == "unknown"
    assert p.runs.get(r["run_id"])["status"] == "blocked"
    assert m["steps"][0]["status"] == "cancelled" and len(p.calls) == 1


def test_expired_after_dispatch_does_not_requeue_or_accept_late_success(pilot):
    p = pilot
    approve(p)
    def expire():
        with p.cc.connect(immediate=True) as c:
            c.execute("UPDATE mission_steps SET lease_expires_at='2000-01-01T00:00:00+00:00' WHERE id=?",(p.sid,))
        p.cc.requeue_stale_steps()
    p.on_start = expire
    m = p.client.post(p.url,json=p.proof).json()
    r = m["remote_executions"][0]
    assert r["remote_outcome"] == "unknown"
    assert p.runs.get(r["run_id"])["status"] == "blocked"
    assert m["steps"][0]["status"] == "failed"
    assert not p.cc.claim_ready_steps("ordinary")
    assert len(p.calls) == 1


def test_empty_or_outdated_dispatch_cannot_consume_approval(pilot):
    p = pilot
    approve(p)
    for body in ({}, dict(p.proof, approval_id="obsolete"), dict(p.proof,contract_hash="0"*64)):
        assert p.client.post(p.url,json=body).status_code == 409
    assert not p.calls
    assert p.cc.get_mission(p.mid)["steps"][0]["step_approval"]["status"] == "approved"


def test_registration_error_is_atomic(pilot,monkeypatch):
    from services import cluster_journal as journal
    def fail(*a,**kw):
        raise ValueError("injected register failure")
    monkeypatch.setattr(journal, "register", fail)
    assert pilot.client.post(PLAN,json=BODY).status_code == 409
    assert not pilot.cc.list_missions()


def test_rejection_cannot_send_to_ordinary_planner(pilot):
    p = pilot
    plan(p)
    p.cc.reject(p.mid,decided_by="42",comment="不执行")
    assert p.cc.claim_planning_mission("planner") is None
    m = p.cc.get_mission(p.mid)
    assert m["status"] == "cancelled" and m["remote_executions"][0]["status"] == "not_started"


def test_no_credential_fingerprint_in_public_ledger_or_detail(pilot):
    p = pilot
    plan(p)
    from services.cluster_journal import history
    with p.cc.connect() as c:
        digest = history(c,p.mid)[0]["identity_digest"]
    for obj in [p.cc.get_mission(p.mid),p.cc.list_missions(),p.cc.get_mission_run_ledger(p.mid)]:
        assert digest not in json.dumps(obj)


def test_cancel_between_reservation_and_process_start(pilot,monkeypatch):
    from services.cluster_step_authority import ClusterStepAuthority
    p = pilot
    approve(p)
    claim = ClusterStepAuthority.claim
    def revoke(*a,**kw):
        result = claim(*a,**kw)
        p.cc.cancel(p.mid,actor="42")
        return result
    monkeypatch.setattr(ClusterStepAuthority,"claim",revoke)
    res = p.client.post(p.url,json=p.proof)
    assert not p.calls
    assert res.json()["status"] == "cancelled"


def test_recheck_admin_before_step_approval(pilot):
    p = pilot
    plan(p)
    p.cc.approve(p.mid,decided_by="admin")
    p.cc.activate_approved_missions()
    m = p.client.post(p.url,json={}).json()
    a = m["steps"][0]["step_approval"]
    p.login = False
    res = p.client.post(f"{BASE}/missions/{p.mid}/steps/{p.sid}/approve",
                        json={"approval_id":a["id"],"contract_hash":a["contract_hash"]})
    assert res.status_code == 403
    assert p.cc.get_mission(p.mid)["steps"][0]["step_approval"]["status"] == "pending"


def test_monitor_reports_pilot_and_never_executes(pilot,monkeypatch):
    from routers import cluster_inventory_router as monitoring
    p = pilot
    monkeypatch.setattr(monitoring,"is_login_enabled",lambda db:p.login)
    report = monitoring.get_cluster_inventory(db=None,_user=p.admin)["execution"]
    assert report["mode"] == "readonly_pilot"
    assert report["enabled"] and report["nodes"][0]["ready"]
    assert "approval_adapter_not_connected" not in report["blockers"]
    assert str(p.root) not in json.dumps(report)
    p.login = False
    disabled = monitoring.get_cluster_inventory(db=None,_user=p.admin)["execution"]
    assert not disabled["enabled"] and "production_login_required" in disabled["blockers"]
    assert not p.calls
