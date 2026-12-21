"""Owner inbox over the two review stores. No scheduler or live graph access."""

import re

import pytest

from services import zhixing_rules, zhixing_sync
from tests.test_zhixing_rules import (
    PRIVATE_NOTE, _candidate, _decide, _login, _record, sandbox,
)
from tests.test_zhixing_sync import MARKER, _disconnect, _serve, pending, source


URL = "/api/v3/command-center/zhixing/inbox"
FIELDS = {"kind", "id", "key", "token", "title", "summary", "scope"}


def _get(client):
    response = client.get(URL)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    assert "Authorization" in response.headers["vary"]
    assert PRIVATE_NOTE not in response.text and MARKER not in response.text
    data = response.json()
    assert set(data) == {"items", "warnings"}
    for item in data["items"]:
        fields = FIELDS | {"origin"} if item["kind"] == "candidate" and item.get("origin") == "video" else FIELDS
        assert set(item) == fields and all(isinstance(v, str) and v for v in item.values())
        assert re.fullmatch("[0-9a-f]{64}", item["key"])
    return data


def _kinds(data):
    return [item["kind"] for item in data["items"]]


def test_stored_reviews_are_read_only_and_survive_token_rotation(pending, monkeypatch):
    client, service, catalog, review = pending
    _record(service)
    _record(service)
    rule, revision = _candidate(client)
    _disconnect(monkeypatch)
    first = _get(client)
    assert not first["warnings"] and _kinds(first) == ["sync", "candidate"]
    sync, candidate = first["items"]
    assert sync["id"] == "guidance" and sync["token"] == review["token"]
    assert review["active"]["version"] in sync["title"]
    assert candidate["id"] == rule["id"] and candidate["token"] == rule["token"]
    assert rule["content"] not in str(first) and "2" in candidate["summary"]
    assert _get(client) == first
    assert zhixing_sync.reconcile() == "unavailable"
    offline = _get(client)
    assert offline["items"] == [candidate] and offline["warnings"]
    _serve(monkeypatch, catalog)
    assert zhixing_sync.reconcile() == "pending"
    restored = _get(client)["items"][0]
    assert restored["token"] != sync["token"] and restored["key"] == sync["key"]
    assert _decide(client, rule, revision, "reject").status_code == 200
    assert _get(client)["items"] == [restored]


def _rule(identifier, state, recommendation="", status="sufficient"):
    return dict(id=f"{identifier:064x}", state=state, token="c" * 64, title="复核证据",
                project_id="project-1", mission_type="software", count=2, total=4,
                content=PRIVATE_NOTE, reason=PRIVATE_NOTE, sources=[PRIVATE_NOTE],
                impact=dict(status=status, recommendation=recommendation, token="d" * 64,
                            reason=PRIVATE_NOTE, proposed_content=PRIVATE_NOTE,
                            before=dict(n=3, sources=[PRIVATE_NOTE]), after=dict(n=5)))


@pytest.fixture
def reviews(sandbox, monkeypatch):
    client, service = sandbox
    sync = dict(status="pending", token="a" * 64, reason=PRIVATE_NOTE, history=[PRIVATE_NOTE],
                active=dict(version="2.6.1", sha256="1" * 64),
                latest=dict(version="2.7.0", sha256="2" * 64),
                changes=[dict(category="permission", path=PRIVATE_NOTE, before=PRIVATE_NOTE, after=MARKER)])
    rules = dict(status="ready", items=[_rule(1, "pending")])
    monkeypatch.setattr(zhixing_sync, "view", lambda: sync)
    monkeypatch.setattr(zhixing_rules, "list_rules", lambda path, owner: rules)
    monkeypatch.setattr(service, "_list_projects", lambda: [{"id": "project-1", "name": "示例项目"}])
    return client, sync, rules


def test_priority_filtering_and_stable_review_identity(reviews):
    client, sync, rules = reviews
    rules["items"].extend([
        _rule(2, "active", "optimize"), _rule(3, "active", "retire"),
        _rule(4, "active", "keep"), _rule(5, "active", "dismissed"),
        _rule(6, "active", "retire", "observing"), _rule(7, "rejected", "optimize"),
        _rule(8, "revoked", "retire"), _rule(9, "active", "observe"),
    ])
    data = _get(client)
    assert _kinds(data) == ["sync", "retire", "optimize", "candidate"] and not data["warnings"]
    change, retire, optimize, candidate = data["items"]
    assert change["title"] == "知行图谱 2.6.1 → 2.7.0" and "权限" in change["summary"]
    assert retire["token"] == optimize["token"] == "d" * 64 and candidate["token"] == "c" * 64
    assert "3" in optimize["summary"] and "5" in optimize["summary"]
    assert candidate["scope"] == "示例项目 · 代码开发"
    assert len({item["key"] for item in data["items"]}) == 4
    sync["latest"]["sha256"] = "f" * 64
    rules["items"][1]["impact"]["token"] = "e" * 64
    rules["items"][0]["token"] = "e" * 64
    changed = _get(client)["items"]
    assert changed[0]["key"] != change["key"] and changed[1] == retire
    assert changed[2]["key"] != optimize["key"] and changed[3]["key"] != candidate["key"]


@pytest.mark.parametrize("claims", [{"uid": "2"}, {"role": "user"}, {"active": False}, {"type": "refresh"}])
def test_other_accounts_and_refresh_tokens_cannot_read(sandbox, claims):
    client, _ = sandbox
    _login(client, **claims)
    assert client.get(URL).status_code == 403


@pytest.mark.parametrize("status", ["ready", "rejected"])
def test_no_decisions_and_development_read_access(reviews, status):
    client, sync, rules = reviews
    _login(client, auth_mode="development")
    sync["status"] = status
    rules["items"] = []
    assert _get(client) == {"items": [], "warnings": []}


def test_delayed_reviews_are_not_actionable(reviews):
    client, sync, rules = reviews
    sync.update(status="unavailable", reason="检查延迟" + PRIVATE_NOTE)
    rules["status"] = "stale"
    data = _get(client)
    assert data["items"] == [] and len(data["warnings"]) == 2
    assert all("延迟" in warning for warning in data["warnings"])


@pytest.mark.parametrize("unavailable", ["sync", "rules"])
def test_store_failure_is_isolated_and_redacted(reviews, monkeypatch, unavailable):
    client, _, _ = reviews

    def failed(*args):
        raise TimeoutError(PRIVATE_NOTE)

    if unavailable == "sync":
        monkeypatch.setattr(zhixing_sync, "view", failed)
    else:
        monkeypatch.setattr(zhixing_rules, "list_rules", failed)
    data = _get(client)
    assert _kinds(data) == (["candidate"] if unavailable == "sync" else ["sync"])
    assert len(data["warnings"]) == 1


def test_invalid_tokens_do_not_hide_other_reviews(reviews):
    client, sync, rules = reviews
    sync["token"] = ""
    rules["items"][0]["token"] = ""
    rules["items"].append(_rule(2, "active", "retire"))
    data = _get(client)
    assert _kinds(data) == ["retire"] and len(data["warnings"]) == 2
