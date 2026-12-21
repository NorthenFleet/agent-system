"""Only temporary synthetic stores. Check task/scope boundaries, not just UI counts."""
from tests.test_zhixing_rules import _login, _plan, pair, sandbox
from tests.test_zhixing_impact import _complete, _sync, live_rule


URL = "/api/v3/command-center/zhixing/guidance-evidence"


def test_candidates_remain_separate_from_execution(pair):
    client, service, mids = pair
    response = client.get(URL, params={"project_id": "project-1"})
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    view = response.json()
    assert view["guidance"] is None and view["execution"] is None
    rule, = view["items"]
    assert not rule["applied"] and rule["state"] == "pending"
    assert rule["impact"]["status"] == "preview"
    assert "token" not in rule and "token" not in rule["impact"]
    assert {s["mission_id"] for s in rule["sources"]} == mids
    assert not client.get(URL, params={"project_id": "project-2"}).json()["items"]
    assert client.get(URL, params={"project_id": "project-1", "plan_version": 1}).status_code == 422
    _login(client, uid="2")
    assert client.get(URL, params={"project_id": "project-1"}).status_code == 403


def test_bound_rules_need_owner_exact_plan_and_revision(live_rule):
    client, service, active = live_rule
    mid = _complete(service)
    _sync(service)
    params = {"mission_id": mid, "plan_version": 1}
    view = client.get(URL, params=params).json()
    item, = view["items"]
    assert item["applied"] and item["id"] == active["id"]
    assert item["impact"]["after"]["n"] == 1 and "复核" in item["check"]
    assert view["execution"]["verdict"] == "pending" and not view["execution"]["passed"]
    assert client.get(URL, params={**params, "plan_version": 2}).status_code == 404
    assert client.get(URL, params={**params, "project_id": "other"}).status_code == 404
    other = _complete(service, owner="2")
    assert client.get(URL, params={"mission_id": other}).status_code == 404
    for binding in ("absent", "wrong_receipt", "revision", "content", "id"):
        unmatched = _complete(service, binding=binding)
        result = client.get(URL, params={"mission_id": unmatched}).json()
        assert not result["items"][0]["applied"]
    with service.connect() as db:
        _plan(db, mid, 2)
    old = client.get(URL, params=params).json()
    assert not old["current"] and old["execution"]["verdict"] == "superseded"
    current = client.get(URL, params={"mission_id": mid}).json()
    assert current["current"] and current["plan_version"] == 2
    assert not current["items"][0]["applied"]
