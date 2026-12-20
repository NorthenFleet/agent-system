"""Rule review with isolated Command Center and receipt databases. No worker or model runs."""

import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from routers.auth_router import get_current_user, get_user_service
from services import zhixing_receipts as zx
from tests.test_command_center_router import _client
from tests.test_zhixing_guidance import graph_source


URL = "/api/v3/command-center/zhixing/rules"
PRIVATE_NOTE = "私有回执文本不得充当规则"


def _login(client, *, uid="1", role="admin", active=True, **extra):
    account = SimpleNamespace(id=int(uid), username="admin", role=role, is_active=active)
    client.app.dependency_overrides[get_user_service] = lambda: SimpleNamespace(
        get_active_user_by_id=lambda key: account if active and str(key) == uid else None
    )
    client.app.dependency_overrides[get_current_user] = lambda: {
        "sub": uid, "username": "admin", "role": role, **extra
    }


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    graph_source(monkeypatch)
    monkeypatch.setattr(zx, "STORE", tmp_path / "private" / "graph.db")
    client, service, *_ = _client(tmp_path, monkeypatch)
    _login(client)
    return client, service


def _mission(service, *, owner="1", project="project-1", mode="software", key=""):
    return service.create_mission(
        objective="检查隔离样例", requested_by="fixture", profile_user_id=owner,
        project_id=project, mission_type=mode, idempotency_key=key,
    )


def _plan(db, mid, version):
    # A completed step without any gate, artifact or evidence cannot verify its own outcome.
    db.execute("""UPDATE orchestration_missions SET plan_version=?,status='completed',
                  approval_status='approved' WHERE id=?""", (version, mid))
    db.execute("""INSERT INTO mission_plan_versions(id,mission_id,version,summary,status,created_at)
                  VALUES(?,?,?,'fixture','approved','2026-01-01')""", (f"p-{mid}-{version}", mid, version))
    db.execute("""INSERT INTO mission_steps(id,mission_id,plan_version,order_index,title,agent_id,
                  status,result_json,attempt_count,updated_at)
                  VALUES(?,?,?,1,'test','main','completed',?,1,'2026-01-02')""",
               (f"s-{mid}-{version}", mid, version, json.dumps({"summary": PRIVATE_NOTE})))


def _record(service, **scope):
    mid = _mission(service, **scope)["id"]
    with service.connect() as db:
        _plan(db, mid, 1)
        zx.sync(db, zx.STORE)
    return mid


@pytest.fixture
def pair(sandbox):
    client, service = sandbox
    return client, service, {_record(service), _record(service)}


def _list(client):
    response = client.get(URL)
    assert response.status_code == 200, response.text
    assert "no-store" in response.headers["cache-control"]
    return response.json()


def _candidate(client):
    view = _list(client)
    assert view["status"] == "ready"
    rule, = (r for r in view["items"] if r["kind"] == "missing_proof")
    return rule, view["revision"]


def _decide(client, rule, revision, action="approve", **fields):
    body = {"action": action, "token": rule["token"], "revision": revision, **fields}
    return client.post(f"{URL}/{rule['id']}/decision", json=body)


def _guidance(mission):
    return mission["context"]["user_context"]["zhixing"]["content"]


def test_candidate_needs_two_distinct_current_missions_in_one_scope(sandbox):
    client, service = sandbox
    first = _record(service)
    with service.connect() as db:
        _plan(db, first, 2)
        zx.sync(db, zx.STORE)
    _record(service, owner="2")
    _record(service, project="project-2")
    _record(service, mode="document")
    assert not _list(client)["items"]
    second = _record(service)
    rule, _ = _candidate(client)
    assert rule["state"] == "pending" and rule["count"] == rule["total"] == 2
    assert {(s["mission_id"], s["plan_version"]) for s in rule["sources"]} == {(first, 2), (second, 1)}
    assert rule["content"] and PRIVATE_NOTE not in rule["content"]
    assert rule["content"] not in _guidance(_mission(service))


@pytest.mark.parametrize("identity", [{"uid": "2"}, {"role": "user"}, {"active": False}])
def test_only_designated_active_admin_can_read_or_decide(pair, identity):
    client, _, _ = pair
    rule, revision = _candidate(client)
    _login(client, **identity)
    assert client.get(URL).status_code in (401, 403)
    assert _decide(client, rule, revision).status_code in (401, 403)
    _login(client)
    assert _candidate(client) == (rule, revision)


@pytest.mark.parametrize("claims", [{"auth_mode": "development"}, {"type": "refresh"}])
def test_development_and_refresh_sessions_cannot_decide(pair, claims):
    client, _, _ = pair
    rule, revision = _candidate(client)
    _login(client, **claims)
    if claims.get("auth_mode") == "development":
        assert _candidate(client) == (rule, revision)
    assert _decide(client, rule, revision).status_code in (401, 403)
    _login(client)
    assert _candidate(client) == (rule, revision)


def test_decision_requires_original_review_content_and_token(pair):
    client, _, _ = pair
    rule, revision = _candidate(client)
    assert _decide(client, rule, revision, content="替换规则正文").status_code == 422
    token = rule["token"]
    invalid = ("1" if token[0] == "0" else "0") + token[1:]
    assert _decide(client, rule, revision, token=invalid).status_code == 409
    assert _candidate(client) == (rule, revision)


def test_stale_receipts_cannot_authorize_approval(pair):
    client, _, _ = pair
    rule, revision = _candidate(client)
    with closing(sqlite3.connect(zx.STORE)) as db, db:
        db.execute("UPDATE sync_state SET synced_at='2000-01-01T00:00:00+00:00'")
    assert _decide(client, rule, revision).status_code == 503


def test_changed_sources_invalidate_a_review_in_progress(pair):
    client, service, _ = pair
    old, revision = _candidate(client)
    _record(service)
    assert _decide(client, old, revision).status_code == 409
    current, _ = _candidate(client)
    assert current["state"] == "pending" and current["count"] == 3


def test_approval_rechecks_source_ownership_before_the_next_sync(pair):
    client, service, mids = pair
    rule, revision = _candidate(client)
    with service.connect() as db:
        db.execute("UPDATE orchestration_missions SET owner_user_id='2' WHERE id=?", (min(mids),))
    assert _decide(client, rule, revision).status_code == 409
    with service.connect() as db:
        zx.sync(db, zx.STORE)
    assert not _list(client)["items"]
    assert rule["content"] not in _guidance(_mission(service))


def test_rejection_survives_reconciliation_and_new_examples(pair):
    client, service, _ = pair
    rule, revision = _candidate(client)
    assert _decide(client, rule, revision, "reject").status_code == 200
    assert _decide(client, rule, revision, "reject").status_code == 409
    _record(service)
    assert _candidate(client)[0]["state"] == "rejected"
    assert rule["content"] not in _guidance(_mission(service))


def test_approved_rule_is_scoped_and_revocation_preserves_existing_snapshot(pair):
    client, service, mids = pair
    _login(client, type="access")
    rule, revision = _candidate(client)
    text = rule["content"]
    assert _decide(client, rule, revision).status_code == 200
    assert _decide(client, rule, revision).status_code == 409
    _record(service)
    active, current = _candidate(client)
    assert active["state"] == "active" and current != revision
    assert active["sources"] == rule["sources"]
    with closing(sqlite3.connect(zx.STORE)) as db:
        related = db.execute("SELECT target FROM ontology_edges WHERE rule_id=? AND relation='derived_from'",
                             (rule["id"],))
        assert {row[0] for row in related} == {f"plan:{mid}:1" for mid in mids}
    saved = _mission(service, key="approved-rules-fixture")
    assert _guidance(saved).count(text) == 1
    assert PRIVATE_NOTE not in _guidance(saved)
    for scope in ({"owner": "2"}, {"project": "project-2"}, {"mode": "document"}):
        assert text not in _guidance(_mission(service, **scope))
    assert _decide(client, active, revision, "revoke").status_code == 409
    assert _decide(client, active, current, "revoke").status_code == 200
    _record(service)
    assert _candidate(client)[0]["state"] == "revoked"
    with closing(sqlite3.connect(zx.STORE)) as db:
        assert not db.execute("SELECT 1 FROM ontology_edges WHERE rule_id=?", (rule["id"],)).fetchone()
        decisions = db.execute("SELECT action FROM rule_decisions WHERE rule_id=? ORDER BY seq", (rule["id"],))
        assert [row[0] for row in decisions] == ["approve", "revoke"]
    assert text not in _guidance(_mission(service))
    copied = service.create_mission(objective="重复使用旧任务上下文", requested_by="fixture",
                                    profile_user_id="1", project_id="project-1", mission_type="software",
                                    context=saved["context"]["user_context"])
    assert all(text not in ref["content"] for ref in copied["context"]["user_context"]["project_rules_refs"])
    replay = _mission(service, key="approved-rules-fixture")
    assert replay["id"] == saved["id"] and _guidance(replay) == _guidance(saved)


def test_learned_pair_requires_two_verified_tasks_and_direct_matching_evidence(pair):
    _, _, _ = pair
    items=zx._read_store("1")[1]
    for r in items:
        r["verdict"]="verified"
        step=r["steps"][0]
        step["artifacts"]=[dict(id="a",artifact_type="source_code",matched=True)]
        proof=dict(artifact_id="a",evidence_type="test_output",matched=True)
        step["evidence"]=[proof,proof,dict(proof,evidence_type=PRIVATE_NOTE)]
    def pairs():
        return [c for c in zx.zhixing_rules.proposals(("1",r) for r in items).values()
                if c["pattern"].startswith("pair/")]
    learned,=pairs()
    assert learned["count"]==2 and "测试输出" in learned["content"] and "源代码" in learned["content"]
    items[1]["verdict"]="pending"
    assert not pairs()
    items[1]["verdict"]="verified"
    items[1]["steps"][0]["evidence"][0]["artifact_id"]="other"
    assert not pairs()
