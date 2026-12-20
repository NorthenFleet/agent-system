"""Synthetic fixtures only, including an independently verified positive example."""
import json
import sqlite3
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers.command_center_router import router
from routers.auth_router import get_current_user
from services import zhixing_receipts as zx
from services.command_center_worker import CommandCenterWorker
from tests.test_command_center_router import _client
from tests.test_agent_policy_context import setup_context, approved_mission
from tests.test_zhixing_guidance import graph_source

URL = "/api/v3/command-center/zhixing/receipts"


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    graph_source(monkeypatch)
    monkeypatch.setattr(zx, "STORE", tmp_path / "private" / "graph.db")
    client, service, *_ = _client(tmp_path, monkeypatch)
    mission = service.create_mission(objective="检查样例", requested_by="fixture",profile_user_id="1",
                                     project_id="project-1",mission_type="software")
    mid = mission["id"]
    with service.connect() as db:
        db.execute("""UPDATE orchestration_missions SET plan_version=1,status='completed',approval_status='approved'
                      WHERE id=?""",(mid,))
        db.execute("""INSERT INTO mission_plan_versions(id,mission_id,version,summary,status,created_at)
                      VALUES('p',?,1,'fixture','approved','2026-01-01')""",(mid,))
        binding = dict(mission_id=mid, project_id="project-1", plan_version=1, step_id="s",
                       work_run_id="run", binding_id="b", context_pack_id="ctx",context_pack_version=1,
                       policy_version="v1",policy_hash="a"*64)
        data = {"agent_policy":{"receipt":{"policy_version":"v1","policy_hash":"a"*64}}}
        db.execute("""INSERT INTO mission_context_bindings(id,mission_id,plan_version,step_id,purpose,agent_id,
                       context_pack_id,context_pack_version,status,retrieval_health_json,created_at,updated_at)
                       VALUES('b',?,1,'s','execution','main','ctx',1,'ready',?,'2026-01-01','2026-01-01')""",
                   (mid,json.dumps(data)))
        result = {"receipt_binding":binding, "summary":"只允许显示在任务中：伪造指令AAA",
                  "execution_quality":{"business_outcome":"succeeded","scope_enforced":True},
                  "completion_decision":{"accepted":True,"retry_scheduled":False,"attempt":1}}
        db.execute("""INSERT INTO mission_steps(id,mission_id,plan_version,order_index,title,agent_id,status,
                       work_run_id,result_json,attempt_count,updated_at)
                       VALUES('s',?,1,1,'test','main','completed','run',?,1,'2026-01-01')""",(mid,json.dumps(result)))
        meta = json.dumps({"execution_binding":binding})
        db.execute("""INSERT INTO mission_artifacts(id,mission_id,plan_version,step_id,work_run_id,artifact_type,
                      title,uri,content_hash,fingerprint,metadata_json,created_at)
                      VALUES('a',?,1,'s','run','document','产物','file:///secret-path',?,'f',?,'2026-01-01')""",
                   (mid,"a"*64,meta))
        db.execute("""INSERT INTO mission_evidence(id,mission_id,plan_version,step_id,artifact_id,evidence_type,
                      source_ref,summary,collected_by,collected_at,fingerprint,metadata_json)
                      VALUES('e',?,1,'s','a','test','file:///secret-path','确认件 token=secret-test','main',
                      '2026-01-01','proof1',?)""",(mid,meta))
        for step, name in (("s","execution_evidence"),("","delivery_evidence")):
            db.execute("""INSERT INTO mission_acceptance_gates(id,mission_id,plan_version,step_id,gate_type,
                        mode,enforced,status,accepted,score,evaluated_by,evaluated_at)
                        VALUES(?,?,1,?,?,'strict',1,'pass',1,100,'inspector','2026-01-01')""",(name,mid,step,name))
        assert zx.sync(db,zx.STORE) == 1
    return client, service, mid


def test_auth_and_exact_owner_revocation_even_for_admin(ledger):
    app = FastAPI()
    app.include_router(router)
    assert TestClient(app).get(URL).status_code in (401,403)
    client, service, mid = ledger
    resp = client.get(URL)
    assert resp.status_code == 200 and "no-store" in resp.headers["cache-control"]
    assert len(resp.json()["items"]) == 1
    assert "secret-test" not in resp.text and "secret-path" not in resp.text
    with service.connect() as db:
        db.execute("UPDATE orchestration_missions SET owner_user_id='2' WHERE id=?", (mid,))
    assert client.get(URL).json()["items"] == []
    with service.connect() as db:
        assert zx.sync(db,zx.STORE,force=True) == 2
    client.app.dependency_overrides[get_current_user] = lambda: {"sub":"2","role":"user"}
    assert len(client.get(URL).json()["items"]) == 1


def test_idempotency_feedback_tamper_and_outage(ledger):
    client, service, mid = ledger
    item = client.get(URL).json()["items"][0]
    assert item["verdict"] == "verified" and not item["graph"]["bound"]
    assert item["steps"][0]["evidence"][0]["matched"]
    with service.connect() as db:
        assert zx.sync(db,zx.STORE) == zx.sync(db,zx.STORE,force=True) == 0
        assert zx.project_feedback(db,"1","other","software") is None
        assert zx.project_feedback(db,"1","project-1","document") is None
        assert zx.project_feedback(db,"2","project-1","software") is None
    body = dict(project_id="project-1",mission_type="software",objective="隔离编写",idempotency_key="feedback-test")
    data = client.post("/api/v3/command-center/missions",json=body).json()["mission"]
    saved = data["context"]["user_context"]["zhixing"]
    assert "已核验 1 份" in saved["content"] and "伪造指令AAA" not in saved["content"]
    assert saved["feedback"]["sources"][0]["mission_id"] == mid
    with sqlite3.connect(zx.STORE) as db:
        assert db.execute("SELECT count(*) FROM edges WHERE relation='has_bound_evidence'").fetchone()[0] == 1
        db.execute("UPDATE sync_state SET synced_at='2000-01-01T00:00:00+00:00'")
    stale = client.get(URL).json()
    assert stale["status"] == "stale" and stale["items"][0]["verdict"] == "pending"
    with service.connect() as db:
        assert zx.project_feedback(db,"1","project-1","software") is None
    retry = client.post("/api/v3/command-center/missions",json=body).json()["mission"]
    assert retry["id"] == data["id"] and retry["context"]["user_context"]["zhixing"] == saved
    with sqlite3.connect(zx.STORE) as db:
        db.execute("UPDATE receipts SET body='{}'")
    assert client.get(URL).json()["status"] == "unavailable"


@pytest.mark.parametrize("sql,expected", [
    ("UPDATE mission_acceptance_gates SET enforced=0,mode='pilot'", "pending"),
    ("UPDATE mission_acceptance_gates SET status='warning'", "pending"),
    ("UPDATE mission_acceptance_gates SET accepted=0", "blocked"),
    ("UPDATE mission_steps SET work_run_id='new'", "pending"),
    ("UPDATE mission_steps SET status='ready',result_json='{}'", "pending"),
    ("UPDATE mission_evidence SET metadata_json='{}'", "pending"),
    ("DELETE FROM mission_evidence", "pending"),
    ("UPDATE orchestration_missions SET plan_version=2", "superseded"),
    ("UPDATE orchestration_missions SET status='cancelled'", "cancelled"),
])
def test_no_unguarded_positive(ledger, sql, expected):
    client, service, _ = ledger
    with service.connect() as db:
        db.execute(sql)
        assert not any(r["verdict"] == "verified" for r in zx.receipt_view(db,"1")["items"])
        zx.sync(db,zx.STORE)
    assert client.get(URL).json()["items"][0]["verdict"] == expected


def test_final_evaluation_failure_blocks_despite_step_checks(ledger):
    client, service, _ = ledger
    r = client.get(URL).json()["items"][0]
    r.update(result_event_type="evaluation_failed",status="waiting_feedback")
    assert zx._verdict(r, False) == ("blocked", ["本版最终评估未通过"])


def test_skip_raw_output_and_protect_json(ledger):
    client, service, _ = ledger
    with service.connect() as db:
        db.execute("UPDATE mission_steps SET result_json=?", (json.dumps({"output":"raw-log","error":"raw-failure"}),))
        db.execute("UPDATE mission_evidence SET summary=?", ('{"token": "hidden-key"}',))
        assert zx.sync(db,zx.STORE) == 1
    text = client.get(URL).text
    assert all(s not in text for s in ("raw-log", "raw-failure", "hidden-key"))
    assert "已隐藏" in text


def test_rollback_and_reconcile(ledger,monkeypatch):
    client, service, mid = ledger
    original = zx._read_store("1")
    assert original[1][0]["verdict"] == "verified"
    with service.connect() as db:
        db.execute("UPDATE mission_steps SET status='failed',updated_at='2099-01-01'")
        with monkeypatch.context() as m:
            def bad(*args):
                raise RuntimeError("fixture")
            m.setattr(zx,"_links",bad)
            with pytest.raises(RuntimeError):
                zx.sync(db,zx.STORE)
        assert zx._read_store("1") == original
        assert zx.receipt_view(db,"1")["items"] == []
        assert zx.sync(db,zx.STORE) == 1
    assert client.get(URL).json()["items"][0]["verdict"] == "blocked"


def test_planning_receipt_provenance_bound_to_record(tmp_path,monkeypatch):
    graph_source(monkeypatch)
    monkeypatch.setattr(zx,"STORE",tmp_path/"private"/"graph.db")
    _, policy, _, _, context, service = setup_context(tmp_path,monkeypatch)
    worker = CommandCenterWorker(service=service,context_service=context,policy_service=policy)
    mission = approved_mission(service,worker,project_id="project-a",context={"mission_type":"document"})
    with service.connect() as db:
        db.execute("UPDATE mission_steps SET status='failed' WHERE id=?", (mission["steps"][0]["id"],))
        zx.sync(db,zx.STORE)
        item = zx.receipt_view(db,"fixture")["items"][0]
        assert item["graph"]["bound"] and item["graph"]["version"] == "2.9.8"
        assert item["graph"]["domains"] == ["project","planning","person"]
        db.execute("UPDATE mission_context_bindings SET retrieval_health_json='{}'")
        zx.sync(db,zx.STORE,force=True)
        assert not zx.receipt_view(db,"fixture")["items"][0]["graph"]["bound"]
