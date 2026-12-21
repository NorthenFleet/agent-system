"""Video notes stay separate from mission evidence until individually reviewed."""

import sqlite3
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone

import pytest

from services import zhixing_receipts as zx, zhixing_rules as rules, zhixing_sync
from tests.test_zhixing_impact import _complete, _sync
from tests.test_zhixing_inbox import _get as _inbox
from tests.test_zhixing_rules import (
    URL, _candidate, _decide, _guidance, _list, _login, _mission, _record, sandbox,
)


def _entries(project_name):
    examples = [
        ("followup", "planning", "跟进", "00:12–00:28"),
        ("weekly", "planning", "周报", "00:31–00:55"),
        ("review", "project", "复盘", "01:00–01:20"),
        ("milestone", "project", "里程碑", "01:30–01:54"),
    ]
    return [
        dict(project_id="project-1", mission_type="software", pattern="video/" + pattern,
             domain=domain, title=f"明确{label}要求", content=f"为{label}列出责任人和检查时间。",
             reason=f"减少{label}中的遗漏。",
             video=dict(title="隔离视频样例", sha256="ab" * 32, span=span,
                        quote=f"仅作出处的{label}摘录", basis="仅展示的原始依据",
                        check="仅展示的核对说明", project_name=project_name))
        for pattern, domain, label, span in examples
    ]


def _stage(entries):
    with closing(sqlite3.connect(zx.STORE)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        rules.stage_video(db, deepcopy(entries), datetime.now(timezone.utc).isoformat())


def _videos(client):
    view = _list(client)
    assert view["status"] == "ready"
    items = [r for r in view["items"] if r["kind"].startswith("video/")]
    by_kind = {r["kind"]: r for r in items}
    assert len(by_kind) == len(items)
    return by_kind, view["revision"]


@pytest.fixture
def staged(sandbox, monkeypatch):
    client, service = sandbox
    monkeypatch.setattr(zhixing_sync, "view", lambda: {"status": "ready"})
    monkeypatch.setattr(zhixing_sync, "pending", lambda: False)
    project = next(p for p in service._list_projects() if p["id"] == "project-1")
    entries = _entries(project["name"])
    _sync(service)
    _stage(entries)
    return client, service, entries


def test_video_notes_persist_without_manufacturing_receipts(staged):
    client, service, entries = staged
    items, revision = _videos(client)
    assert set(items) == {e["pattern"] for e in entries}
    inbox = _inbox(client)
    assert len(inbox["items"]) == len(entries) and not inbox["warnings"]
    reminders = {item["id"]: item for item in inbox["items"]}
    for entry in entries:
        rule = items[entry["pattern"]]
        assert rule["state"] == "pending" and rule["video"] == entry["video"]
        assert rule["sources"] == [] and rule["count"] == rule["total"] == 0
        assert rule["impact"]["status"] == "preview" and "参考" in rule["impact"]["focus"]
        reminder = reminders[rule["id"]]
        assert reminder["origin"] == "video"
        assert reminder["kind"] == "candidate" and reminder["token"] == rule["token"]
        assert "视频" in reminder["summary"] and entry["video"]["span"] in reminder["summary"]
        assert entry["content"] not in str(reminder) and entry["video"]["quote"] not in str(reminder)
    _stage(entries)
    _sync(service)
    _sync(service)
    assert _videos(client) == (items, revision)
    with closing(sqlite3.connect(zx.STORE)) as db:
        assert db.execute("SELECT count(*) FROM video_sources WHERE owner='1'").fetchone()[0] == len(entries)
        for table in ("receipts", "rule_decisions", "ontology_edges", "effect_samples"):
            assert not db.execute(f"SELECT 1 FROM {table}").fetchone()
    assert not rules.active_rules(zx.STORE, "1", "project-1", "software")


@pytest.mark.parametrize("claims", [
    {"uid": "2"}, {"role": "user"}, {"active": False}, {"type": "refresh"},
    {"auth_mode": "development"},
])
def test_only_authenticated_owner_can_review_video(staged, claims):
    client, _, _ = staged
    rows, revision = _videos(client)
    _login(client, **claims)
    if claims.get("auth_mode") == "development":
        assert _videos(client) == (rows, revision)
    else:
        assert client.get(URL).status_code == 403
    for action in ("approve", "reject"):
        assert _decide(client, rows["video/review"], revision, action).status_code == 403
    _login(client)
    assert _videos(client) == (rows, revision)


def test_individual_decisions_scope_new_missions_and_preserve_old_snapshots(staged):
    client, service, entries = staged
    rows, revision = _videos(client)
    selected, other = rows["video/followup"], rows["video/weekly"]
    old = _mission(service, key="before-video")
    assert all(e["content"] not in _guidance(old) for e in entries)
    assert _decide(client, selected, revision, content="改写内容").status_code == 422
    assert _decide(client, selected, revision, token=other["token"]).status_code == 409
    assert _decide(client, selected, revision).status_code == 200
    assert _decide(client, selected, revision).status_code == 409
    assert _decide(client, other, revision, "reject").status_code == 409
    rows, current = _videos(client)
    assert rows["video/followup"]["state"] == "active"
    assert all(r["state"] == "pending" for r in rows.values() if r["id"] != selected["id"])
    assert _decide(client, other, current, "reject").status_code == 200
    _stage(entries)
    _sync(service)
    rows, current = _videos(client)
    assert rows["video/weekly"]["state"] == "rejected"
    assert {i["id"] for i in _inbox(client)["items"]} == {
        rows["video/review"]["id"], rows["video/milestone"]["id"],
    }
    evidence = selected["video"]
    with closing(sqlite3.connect(zx.STORE)) as db:
        assert db.execute("SELECT rule_id,target FROM ontology_edges WHERE relation='derived_from'").fetchall() == [
            (selected["id"], f"video:sha256:{evidence['sha256']}#{evidence['span']}")
        ]
    assert _guidance(_mission(service, key="before-video")) == _guidance(old)
    saved = _mission(service, key="during-video")
    text = _guidance(saved)
    assert text.count(selected["content"]) == 1
    assert all(e["content"] not in text for e in entries[1:])
    assert all(evidence[k] not in text for k in ("quote", "basis", "check", "sha256"))
    for scope in ({"owner": "2"}, {"project": "project-2"}, {"mode": "document"}):
        assert selected["content"] not in _guidance(_mission(service, **scope))
    assert _decide(client, rows["video/followup"], current, "revoke").status_code == 200
    _stage(entries)
    _sync(service)
    rows, _ = _videos(client)
    assert rows["video/followup"]["state"] == "revoked" and rows["video/weekly"]["state"] == "rejected"
    assert selected["content"] not in _guidance(_mission(service))
    assert _guidance(_mission(service, key="during-video")) == text
    with closing(sqlite3.connect(zx.STORE)) as db:
        assert not db.execute("SELECT 1 FROM ontology_edges WHERE rule_id=?", (selected["id"],)).fetchone()


def test_missing_source_blocks_confirmation_before_next_sync(staged):
    client, service, _ = staged
    rows, revision = _videos(client)
    rule = rows["video/milestone"]
    with closing(sqlite3.connect(zx.STORE)) as db, db:
        db.execute("DELETE FROM video_sources WHERE id=?", (rule["id"],))
    assert _decide(client, rule, revision).status_code == 409
    assert rule["content"] not in _guidance(_mission(service))
    _sync(service)
    remaining, current = _videos(client)
    assert current == revision and set(remaining) == set(rows) - {"video/milestone"}


def test_reimport_cannot_silently_change_review_evidence(staged):
    client, _, entries = staged
    original = _videos(client)
    changed = deepcopy(entries)
    changed[0]["video"]["quote"] = "另一段摘录"
    with pytest.raises(rules.ReviewConflict):
        _stage(changed)
    assert _videos(client) == original


@pytest.mark.parametrize("change", ["receipt", "pattern", "digest", "blank"])
def test_invalid_notes_cannot_claim_mission_evidence_or_partial_import(sandbox, change):
    client, service = sandbox
    _sync(service)
    entries = _entries("隔离项目")
    if change == "receipt":
        entries[-1]["sources"] = [{"mission_id": "fabricated", "plan_version": 1}]
    elif change == "pattern":
        entries[-1]["pattern"] = "missing_proof"
    elif change == "digest":
        entries[-1]["video"]["sha256"] = "bad"
    else:
        entries[-1]["video"]["basis"] = " "
    with pytest.raises(ValueError):
        _stage(entries)
    assert not _list(client)["items"]


def test_normal_candidates_and_video_evidence_remain_independent(staged):
    client, service, entries = staged
    missions = {_record(service), _record(service)}
    ordinary, revision = _candidate(client)
    _stage(entries)
    assert _candidate(client) == (ordinary, revision)
    assert {s["mission_id"] for s in ordinary["sources"]} == missions
    assert ordinary["count"] == ordinary["total"] == 2
    assert _decide(client, ordinary, revision).status_code == 200
    rows, revision = _videos(client)
    video = rows["video/review"]
    assert all(r["state"] == "pending" and not r["sources"] for r in rows.values())
    assert _decide(client, video, revision).status_code == 200
    text = _guidance(_mission(service))
    assert ordinary["content"] in text and video["content"] in text
    with closing(sqlite3.connect(zx.STORE)) as db:
        origins = db.execute("SELECT target FROM ontology_edges WHERE rule_id=? AND relation='derived_from'",
                             (ordinary["id"],))
        assert {row[0] for row in origins} == {f"plan:{mid}:1" for mid in missions}


def test_video_proxy_metrics_count_only_bound_missions_and_stay_labelled(staged):
    client, service, _ = staged
    rows, revision = _videos(client)
    assert _decide(client, rows["video/weekly"], revision).status_code == 200
    adopted = _complete(service)
    _complete(service, binding="absent")
    _sync(service)
    rule = _videos(client)[0]["video/weekly"]
    assert rule["count"] == rule["total"] == 0 and rule["sources"] == []
    report = rule["impact"]
    assert "参考" in report["focus"]
    assert report["after"]["n"] == 1
    assert [s["mission_id"] for s in report["after"]["sources"]] == [adopted]


def test_video_optimization_preserves_provenance_and_needs_separate_decision(staged):
    client, service, entries = staged
    for _ in range(3):
        _complete(service)
    _sync(service)
    rows, revision = _videos(client)
    original = rows["video/milestone"]
    assert _decide(client, original, revision).status_code == 200
    for _ in range(5):
        _complete(service)
    _sync(service)
    view = _list(client)
    current, = (i for i in view["items"] if i["state"]=="active")
    report = current["impact"]
    assert report["recommendation"] == "optimize"
    assert report["proposed_content"] not in _guidance(_mission(service))
    assert _decide(client, current, view["revision"], "optimize", token=report["token"]).status_code == 200
    _sync(service)
    new, = (i for i in _list(client)["items"] if i["state"]=="active")
    assert new["video"] == original["video"] and not new["sources"]
    assert new["impact"]["before"]["n"] == 5 and new["impact"]["prior_id"] == original["id"]
    assert report["proposed_content"] in _guidance(_mission(service))
