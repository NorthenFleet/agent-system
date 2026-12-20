"""Review portable definitions through the API using a temporary snapshot and in-memory 9116."""

import copy
import hashlib
import json

import pytest

from services import zhixing_guidance as guidance
from services import zhixing_sync as sync
from tests.test_zhixing_rules import _guidance, _login, _mission, sandbox


URL = "/api/v3/command-center/zhixing/sync"
PRIVATE_EXAMPLE = "演练和实例不能进入正式规则"
MARKER = "隔离样例新增要求"


def _project(catalog):
    return next(f for f in catalog["families"] if f["id"] == "project")


def _serve(monkeypatch, catalog, *, skin="", bad_hash=False, readonly=True):
    families = copy.deepcopy(catalog["families"])
    rows = {
        family["id"]: [
            [obj["name"], "", "", "", "", obj["constraint"], obj["permission"], PRIVATE_EXAMPLE]
            for obj in family.pop("objects")
        ] for family in families
    }
    model = {
        "name": "知行图谱", "version": catalog["version"],
        "approval_policy": "No new execution authority; portable view excludes private data.",
        "families": families, "governance": catalog["governance"],
    }
    blocks = {"model": model, "domain-data": rows, "trace-fixture": [PRIVATE_EXAMPLE]}
    page = (skin + "".join(
        f'<script id="{name}" type="application/json">{json.dumps(data, ensure_ascii=False)}</script>'
        for name, data in blocks.items()
    )).encode()
    digest = hashlib.sha256(page).hexdigest()
    health = json.dumps({"site": "zhixing-graph", "readonly": readonly,
                         "sha256": "0" * 64 if bad_hash else digest, "version": catalog["version"]}).encode()

    def read(path, limit):
        raw = {"/health": health, "/": page}[path]
        assert len(raw) <= limit
        return raw

    monkeypatch.setattr(guidance, "_read", read)
    return digest


def _disconnect(monkeypatch):
    def offline(path, limit):
        raise TimeoutError("synthetic outage")

    monkeypatch.setattr(guidance, "_read", offline)


def _view(client):
    response = client.get(URL)
    assert response.status_code == 200, response.text
    assert PRIVATE_EXAMPLE not in response.text
    data = response.json()
    assert data["checked_at"]
    return data


def _decide(client, view, action="approve", **extra):
    return client.post(URL + "/decision", json={"action": action, "token": view["token"], **extra})


def _bound(mission):
    return mission["context"]["user_context"]["zhixing"]


@pytest.fixture
def source(sandbox, tmp_path, monkeypatch):
    client, service = sandbox
    # The synthetic page carries only the task projection. Pair it with its own matching seed.
    raw = json.dumps({k:v for k,v in json.loads(guidance.SNAPSHOT.read_bytes()).items()
                      if k in ("catalog","checksum")}).encode()
    folder = tmp_path / "config"
    folder.mkdir(mode=0o700)
    path = folder / "zhixing_reviewed.json"
    path.write_bytes(raw)
    path.chmod(0o600)
    monkeypatch.setattr(guidance, "SNAPSHOT", path)
    catalog = json.loads(raw)["catalog"]
    digest = _serve(monkeypatch, catalog)
    sync.reconcile()
    current = _view(client)
    assert current["status"] == "ready" and current["active"]["sha256"] == digest
    return client, service, catalog, current


@pytest.fixture
def pending(source, monkeypatch):
    client, service, catalog, current = source
    _project(catalog)["objects"][0]["constraint"] += MARKER
    digest = _serve(monkeypatch, catalog)
    sync.reconcile()
    view = _view(client)
    assert view["status"] == "pending" and view["token"]
    assert view["active"] == current["active"] and view["latest"]["sha256"] == digest
    assert view["latest"]["version"] == view["active"]["version"]
    return client, service, catalog, view


def test_cosmetic_hash_version_and_focus_updates_survive_outage(source, monkeypatch):
    client, service, catalog, current = source
    skin = _serve(monkeypatch, catalog, skin="<style>main{margin:0}</style>")
    sync.reconcile()
    assert _view(client)["active"]["sha256"] == skin != current["active"]["sha256"]
    major, minor, _ = map(int, catalog["version"].split("."))
    catalog["version"] = f"{major}.{minor + 10}.0"
    _project(catalog)["focus"] += "（展示说明）"
    digest = _serve(monkeypatch, catalog)
    sync.reconcile()
    view = _view(client)
    assert view["status"] == "ready" and view["active"]["sha256"] == digest
    assert view["active"]["version"] == catalog["version"]
    assert any(h["action"] == "auto" and h["to_version"] == catalog["version"]
               and any(c["category"] == "info" and "展示说明" in c["after"] for c in h["changes"])
               for h in view["history"])
    _disconnect(monkeypatch)
    sync.reconcile()
    offline = _view(client)
    assert offline["status"] == "unavailable" and offline["active"] == view["active"]
    task = _mission(service)
    assert _bound(task)["sha256"] == digest
    assert "展示说明" not in _guidance(task) and PRIVATE_EXAMPLE not in _guidance(task)


@pytest.mark.parametrize("field", ["governance", "boundary", "constraint", "permission", "question", "title", "name"])
def test_semantic_changes_never_auto_publish(source, monkeypatch, field):
    client, service, catalog, current = source
    project = _project(catalog)
    if field == "governance":
        catalog["governance"][0] += MARKER
    elif field in ("boundary", "title", "question"):
        project[field] += MARKER
    else:
        project["objects"][0][field] += MARKER
    digest = _serve(monkeypatch, catalog)
    sync.reconcile()
    view = _view(client)
    assert view["status"] == "pending"
    assert view["active"] == current["active"] and view["latest"]["sha256"] == digest
    changed = [c for c in view["changes"] if MARKER in c["after"]]
    assert changed and all(c["path"] and c["before"] != c["after"] for c in changed)
    if field in ("permission", "constraint"):
        assert changed[0]["category"] == ("permission" if field == "permission" else "rule")
    assert MARKER not in _guidance(_mission(service))


def test_downgrade_requires_review_even_if_definition_text_is_unchanged(source, monkeypatch):
    client, service, catalog, current = source
    catalog["version"] = "2.0.0"
    digest = _serve(monkeypatch, catalog)
    sync.reconcile()
    view = _view(client)
    assert view["status"] == "pending" and view["latest"]["sha256"] == digest
    assert view["active"] == current["active"]
    assert _bound(_mission(service))["version"] == current["active"]["version"]


def test_same_version_approval_changes_only_new_tasks_and_freezes_rule_digest(pending, monkeypatch):
    client, service, _, view = pending
    original = _mission(service, key="sync-frozen")
    assert MARKER not in _guidance(original)
    assert _decide(client, view, content="替换审核内容").status_code == 422
    assert _decide(client, view).status_code == 200
    assert _decide(client, view).status_code == 409
    sync.reconcile()
    approved = _view(client)
    assert approved["status"] == "ready" and approved["active"]["sha256"] == view["latest"]["sha256"]
    assert any(h["action"] == "approve" and h["changes"] == view["changes"] for h in approved["history"])
    _disconnect(monkeypatch)
    sync.reconcile()
    task = _mission(service)
    assert MARKER in _guidance(task) and PRIVATE_EXAMPLE not in _guidance(task)
    ref = task["context"]["user_context"]["project_rules_refs"][-1]
    assert ref["content"] == _guidance(task)
    assert ref["content_hash"] == hashlib.sha256(_guidance(task).encode()).hexdigest()
    assert approved["active"]["sha256"] in ref["source_ref"]
    replay = _mission(service, key="sync-frozen")
    assert replay["id"] == original["id"] and _bound(replay) == _bound(original)


def test_rejection_is_stable_across_ticks_and_scoped_to_reviewed_change(pending, monkeypatch):
    client, service, catalog, view = pending
    assert _decide(client, view, "reject").status_code == 200
    for _ in range(2):
        sync.reconcile()
        rejected = _view(client)
        assert rejected["status"] == "rejected" and rejected["active"] == view["active"]
    assert any(h["action"] == "reject" and h["changes"] == view["changes"] for h in rejected["history"])
    assert _decide(client, view).status_code == 409
    assert MARKER not in _guidance(_mission(service))
    _project(catalog)["objects"][0]["constraint"] += "修订"
    _serve(monkeypatch, catalog)
    sync.reconcile()
    replacement = _view(client)
    assert replacement["status"] == "pending" and replacement["token"] != view["token"]


def test_decision_rechecks_live_bytes_before_next_tick(pending, monkeypatch):
    client, service, catalog, view = pending
    _project(catalog)["objects"][0]["permission"] += "按项目复核"
    _serve(monkeypatch, catalog)
    assert _decide(client, view).status_code == 409
    sync.reconcile()
    assert _view(client)["active"] == view["active"]
    assert MARKER not in _guidance(_mission(service))


@pytest.mark.parametrize("failure", ["offline", "bad_hash", "writable"])
def test_untrusted_or_unreachable_source_preserves_last_review(pending, monkeypatch, failure):
    client, service, catalog, view = pending
    if failure == "offline":
        _disconnect(monkeypatch)
    else:
        _serve(monkeypatch, catalog, bad_hash=failure == "bad_hash", readonly=failure != "writable")
    assert _decide(client, view).status_code == 503
    sync.reconcile()
    unavailable = _view(client)
    assert unavailable["status"] == "unavailable" and unavailable["active"] == view["active"]
    assert MARKER not in _guidance(_mission(service))


def test_review_requires_authenticated_owner_and_active_account(pending):
    client, _, _, view = pending
    assert not view["requires_login"]
    for claims in ({"uid": "2"}, {"role": "user"}, {"active": False}, {"type": "refresh"},
                   {"auth_mode": "development"}):
        _login(client, **claims)
        if claims.get("auth_mode") == "development":
            assert _view(client)["requires_login"]
        else:
            assert client.get(URL).status_code == 403
        for action in ("approve", "reject"):
            assert _decide(client, view, action).status_code == 403
    _login(client, type="access")
    assert _view(client)["token"] == view["token"]
    assert _decide(client, view).status_code == 200


def test_supplemental_governance_requires_review_even_without_prompt_changes(source, monkeypatch):
    client,service,catalog,current=source
    live,guards=sync._source()
    changed={**live,"sha256":"d"*64}
    monkeypatch.setattr(sync,"_source",lambda:(changed,{**guards,"本体 · Policy · definition":"单独核对授权"}))
    assert sync.reconcile()=="pending"
    view=_view(client)
    assert view["changes"][0]["category"]=="permission"
    assert "单独核对授权" not in _guidance(_mission(service))
    assert _decide(client,view).status_code==200
    assert "单独核对授权" not in _guidance(_mission(service))
    monkeypatch.setattr(sync,"_source",lambda:(live,guards))
    assert sync.reconcile()=="pending"


def test_pending_survives_same_source_tick_but_not_intervening_revision(pending,monkeypatch):
    client,service,catalog,view=pending
    sync.reconcile()
    assert _view(client)["token"]==view["token"]
    _serve(monkeypatch,catalog,skin="<style>article {margin:8px}</style>")
    sync.reconcile()
    assert _view(client)["token"]!=view["token"]
    assert _decide(client,view).status_code==409
    assert MARKER not in _guidance(_mission(service))


def test_timer_delay_blocks_review_and_still_binds_active(pending,monkeypatch):
    client,service,_,view=pending
    monkeypatch.setattr(sync,"_fresh",lambda state:False)
    current=_view(client)
    assert current["status"]=="unavailable" and not current["token"]
    assert _decide(client,view).status_code==503
    assert _bound(_mission(service))["sha256"]==view["active"]["sha256"]


def test_approved_person_boundary_is_delivered_only_to_relevant_tasks(source):
    client,service,_,_=source
    doc=_guidance(_mission(service,mode="document"))
    assert "审批与执行需另行授权" in doc and "本人决定是否确认、纠正或删除" in doc
    assert "仅本人或明确获准的主体可以确认" not in doc
    assert "本人决定是否确认、纠正或删除" not in _guidance(_mission(service,mode="software"))

