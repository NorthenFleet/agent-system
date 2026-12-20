"""Private, synthetic mission histories. Exercise HTTP review and persisted guidance together."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

from services import zhixing_receipts as zx
from tests.test_zhixing_rules import (
    PRIVATE_NOTE, _candidate, _decide, _guidance, _list, _login, _mission, _plan, sandbox,
)


def _now():
    return datetime.now(timezone.utc)


def _sync(service):
    with service.connect() as db:
        zx.sync(db, zx.STORE)


def _complete(service, *, binding="valid", created=None, **scope):
    """Use a real creation snapshot and the planning receipt format used by the policy compiler."""
    mission = _mission(service, **scope)
    mid = mission["id"]
    context = mission["context"]
    user = context["user_context"]
    snapshot = user["zhixing"]
    ref = user["project_rules_refs"][-1]
    receipt_ref = {
        "project_id": mission["project_id"],
        "content_hash": ref["content_hash"],
        "provenance": {
            "kind": "user_task_constraint", "mission_id": mid,
            "submitted_revision": ref["revision"], "submitted_source_ref": ref["source_ref"],
        },
    }
    if binding == "wrong_receipt":
        receipt_ref["provenance"]["mission_id"] = "unrelated"
    if binding in {"id", "revision", "content"}:
        item, = snapshot["project_rules"]["items"]
        item[binding] = {"id": "f" * 64, "revision": item["revision"] + 1, "content": PRIVATE_NOTE}[binding]
    health = {"agent_policy": {"receipt": {"project_rules_refs": [receipt_ref]}}}
    finished = _now().isoformat()
    with service.connect() as db:
        _plan(db, mid, 1)
        db.execute("""UPDATE orchestration_missions SET updated_at=?, completed_at=?, context_json=?,
                      created_at=COALESCE(?,created_at) WHERE id=?""",
                   (finished, finished, json.dumps(context), created, mid))
        db.execute("UPDATE mission_plan_versions SET created_at=? WHERE mission_id=?", (finished, mid))
        db.execute("UPDATE mission_steps SET completed_at=?,updated_at=? WHERE mission_id=?",
                   (finished, finished, mid))
        if binding != "absent":
            db.execute("""INSERT INTO mission_context_bindings
                          (id,mission_id,plan_version,step_id,purpose,agent_id,status,context_pack_id,
                           context_pack_version,retrieval_health_json,created_at,updated_at)
                          VALUES(?,?,1,'','planning','optimus','ready',?,1,?,?,?)""",
                       (f"binding-{mid}", mid, f"pack-{mid}", json.dumps(health), finished, finished))
    return mid


@pytest.fixture
def live_rule(sandbox):
    client, service = sandbox
    for _ in range(3):
        _complete(service)
    _sync(service)
    rule, revision = _candidate(client)
    preview = rule["impact"]
    assert preview["status"] == "preview"
    assert preview["before"]["n"] == 3 and preview["after"]["n"] == 0
    start = _now()
    assert _decide(client, rule, revision).status_code == 200
    active, _ = _candidate(client)
    impact = active["impact"]
    assert active["state"] == "active" and impact["status"] == "observing"
    assert start <= datetime.fromisoformat(impact["started_at"]) <= _now()
    assert impact["before"]["n"] == 3 and impact["after"]["n"] == 0
    return client, service, active


@pytest.fixture
def suggestion(live_rule):
    client, service, active = live_rule
    mids = [_complete(service, key=f"after-{i}") for i in range(5)]
    _sync(service)
    rule, revision = _candidate(client)
    impact = rule["impact"]
    assert rule["id"] == active["id"] and rule["state"] == "active"
    assert impact["before"]["n"] == 3 and impact["after"]["n"] == 5
    assert impact["recommendation"] == "optimize"
    assert impact["proposed_content"] and impact["proposed_content"] != rule["content"]
    assert PRIVATE_NOTE not in impact["proposed_content"]
    return client, service, mids, rule, revision


def _review(client, rule, revision, action, **kwargs):
    return _decide(client, rule, revision, action, token=rule["impact"]["token"], **kwargs)


def test_only_related_tasks_with_exact_applied_version_count_after_activation(live_rule):
    client, service, active = live_rule
    _complete(service)
    for scope in ({"owner": "2"}, {"project": "project-2"}, {"mode": "document"}):
        _complete(service, **scope)
    for binding in ("absent", "wrong_receipt", "id", "revision", "content"):
        _complete(service, binding=binding)
    # A mission that crossed the activation boundary belongs to neither cohort.
    earlier = datetime.fromisoformat(active["impact"]["started_at"]) - timedelta(minutes=1)
    _complete(service, created=earlier.isoformat())
    _complete(service, created=(_now()+timedelta(days=1)).isoformat())
    _sync(service)
    current, _ = _candidate(client)
    assert current["impact"]["before"]["n"] == 3
    assert current["impact"]["after"]["n"] == 1
    assert current["impact"]["status"] == "observing"


def test_recommendation_is_advisory_until_confirmed_and_preserves_frozen_tasks(suggestion):
    client, service, mids, rule, revision = suggestion
    proposed = rule["impact"]["proposed_content"]
    original = _mission(service, key="after-0")
    assert original["id"] == mids[0]
    pending = _mission(service)
    assert rule["content"] in _guidance(pending) and proposed not in _guidance(pending)
    assert _decide(client, rule, revision, "optimize").status_code == 409
    assert _review(client, rule, revision, "optimize", content="客户端替换提案").status_code == 422
    assert _review(client, rule, revision, "optimize").status_code == 200
    assert _review(client, rule, revision, "optimize").status_code == 409
    _sync(service)
    view = _list(client)
    old, = (r for r in view["items"] if r["id"] == rule["id"])
    new, = (r for r in view["items"] if r["state"] == "active")
    assert old["state"] == "revoked" and new["id"] != old["id"]
    assert old["impact"]["started_revision"]==revision
    assert new["impact"]["started_revision"]==revision+1
    assert new["impact"]["before"]["n"]==len(mids)
    assert new["content"] == proposed and view["revision"] > revision
    assert new["impact"]["after"]["n"] == 0
    fresh = _mission(service)
    layer = fresh["context"]["user_context"]["zhixing"]["project_rules"]
    assert [(r["id"], r["revision"]) for r in layer["items"]] == [(new["id"], new["revision"])]
    assert proposed in _guidance(fresh)
    assert proposed not in _guidance(_mission(service, project="project-2"))
    replay = _mission(service, key="after-0")
    assert replay["id"] == mids[0] and _guidance(replay) == _guidance(original)
    assert proposed not in _guidance(replay)
    with closing(sqlite3.connect(zx.STORE)) as db:
        assert not db.execute("SELECT 1 FROM ontology_edges WHERE rule_id=?", (old["id"],)).fetchone()
        assert db.execute("SELECT 1 FROM ontology_edges WHERE rule_id=? AND relation='applies_to_project'",
                          (new["id"],)).fetchone()


def test_impact_actions_require_owner_session_and_current_proposal(suggestion):
    client, service, _, rule, revision = suggestion
    for claims in ({"auth_mode": "development"}, {"type": "refresh"}, {"uid": "2"},
                   {"role": "user"}, {"active": False}):
        _login(client, **claims)
        for action in ("optimize", "retire", "dismiss"):
            assert _review(client, rule, revision, action).status_code in (401, 403)
    _login(client, type="access")
    assert _review(client, rule, revision - 1, "optimize").status_code == 409
    assert _review(client, rule, revision, "retire").status_code == 409
    assert _candidate(client)[0]["state"] == "active"
    with closing(sqlite3.connect(zx.STORE)) as db, db:
        db.execute("UPDATE sync_state SET synced_at='2000-01-01T00:00:00+00:00'")
    assert _review(client, rule, revision, "optimize").status_code == 503
    _sync(service)
    assert _candidate(client)[1] == revision


def test_impact_decision_revalidates_sources_between_syncs(suggestion):
    client, service, mids, rule, revision = suggestion
    with service.connect() as db:
        db.execute("UPDATE orchestration_missions SET owner_user_id='2' WHERE id=?", (mids[-1],))
    assert _review(client, rule, revision, "optimize").status_code == 409
    _sync(service)
    current, same = _candidate(client)
    assert current["state"] == "active" and same == revision
    assert current["impact"]["after"]["n"] == 4
    assert rule["impact"]["proposed_content"] not in _guidance(_mission(service))


def test_dismiss_suppresses_the_same_observations_without_changing_guidance(suggestion):
    client, service, _, rule, revision = suggestion
    _complete(service,binding="absent")
    assert _review(client, rule, revision, "dismiss").status_code == 200
    assert _review(client, rule, revision, "dismiss").status_code == 409
    _complete(service,binding="wrong_receipt")
    _sync(service)
    same, _ = _candidate(client)
    assert same["state"] == "active" and same["revision"] == rule["revision"]
    assert same["impact"]["status"] == "sufficient"
    assert same["impact"]["recommendation"] == "dismissed"
    text = _guidance(_mission(service))
    assert rule["content"] in text and rule["impact"]["proposed_content"] not in text
