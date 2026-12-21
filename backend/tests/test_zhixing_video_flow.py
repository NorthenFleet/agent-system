"""Offline video intake into an isolated owner store. No media reader or scheduler."""

import sqlite3
from contextlib import closing
from copy import deepcopy

import pytest

from scripts import stage_zhixing_video as mod
from services import zhixing_receipts as zx, zhixing_sync
from tests.test_zhixing_impact import _complete, _sync
from tests.test_zhixing_rules import (
    _decide, _guidance, _list, _login, _mission, sandbox,
)


@pytest.fixture
def flow(sandbox, monkeypatch):
    client, service = sandbox
    monkeypatch.setattr(zhixing_sync, "pending", lambda: False)
    projects = {p["id"]: p["name"] for p in service._list_projects()}
    _sync(service)
    return client, service, projects


def _entry(projects, n=1, *, digest="ab" * 32, domain="software", mode="software"):
    return dict(
        project_id="project-1", mission_type=mode, domain=domain, pattern="video/general",
        title=f"核对样例 {n}", content=f"交付前复查样例 {n} 的输入和预期结果。",
        reason="减少遗漏的边界条件。",
        video=dict(title="隔离教学片段", sha256=digest, span=f"00:{n:02d}–00:{n + 1:02d}",
                   quote="只供审阅的视频摘录", basis="待核对的片段依据", check="对照实际结果复查",
                   project_name=projects["project-1"]),
    )


def _stored():
    with closing(sqlite3.connect(zx.STORE.as_uri() + "?mode=ro", uri=True)) as db:
        return tuple(db.iterdump())


def _counts(result, *, planned=0, skipped=0, inserted=0):
    assert (result["planned"], result["skipped"], result["inserted"]) == (planned, skipped, inserted)
    assert isinstance(result["items"], list)
    assert all({"id", "state", "title"} <= set(item) for item in result["items"])


def _rows(client):
    view = _list(client)
    assert view["status"] == "ready"
    return {r["id"]: r for r in view["items"] if r["kind"] == "video/general"}, view["revision"]


@pytest.mark.parametrize("commit", [False, True])
def test_no_actionable_lesson_is_a_successful_empty_batch(flow, commit):
    _, _, projects = flow
    before = _stored()
    result = mod.ingest(zx.STORE, [], projects, commit=commit)
    _counts(result)
    assert result["items"] == [] and _stored() == before


def test_preview_does_not_consume_video_and_all_domains_survive_timer(flow):
    client, service, projects = flow
    domains = ["software", "person", "project", "planning", "tactics"]
    entries = [_entry(projects, n, domain=domain, mode="document" if domain == "person" else "software")
               for n, domain in enumerate(domains, 1)]
    before = _stored()
    preview = mod.ingest(zx.STORE, deepcopy(entries), projects)
    _counts(preview, planned=len(entries))
    assert _stored() == before and not _rows(client)[0]
    result = mod.ingest(zx.STORE, deepcopy(entries), projects, commit=True)
    _counts(result, planned=len(entries), inserted=len(entries))
    assert {i["title"] for i in result["items"]} == {e["title"] for e in entries}
    assert set(result["inserted_ids"]) == {i["id"] for i in result["items"]}
    assert all(i["state"] == "pending" for i in result["items"])
    _sync(service)
    _sync(service)
    rows, _ = _rows(client)
    assert set(rows) == {i["id"] for i in result["items"]}
    assert {r["domain"] for r in rows.values()} == set(domains)
    assert all(r["state"] == "pending" and r["sources"] == [] and r["count"] == r["total"] == 0
               for r in rows.values())
    before = _stored()
    replay = mod.ingest(zx.STORE, list(reversed(entries)), projects, commit=True)
    _counts(replay, skipped=len(entries))
    assert _stored() == before


def test_second_video_keeps_only_new_lessons_and_preserves_original_provenance(flow):
    client, service, projects = flow
    first = _entry(projects)
    _counts(mod.ingest(zx.STORE, [first], projects, commit=True), planned=1, inserted=1)
    original, = _rows(client)[0].values()
    duplicate = _entry(projects, digest="cd" * 32, domain="planning")
    duplicate.update(title="从另一个角度讲同一件事", pattern="video/weekly")
    fresh = _entry(projects, 2, digest="cd" * 32)
    batch = [duplicate, fresh]
    _counts(mod.ingest(zx.STORE, deepcopy(batch), projects), planned=1, skipped=1)
    _counts(mod.ingest(zx.STORE, deepcopy(batch), projects, commit=True), planned=1, skipped=1, inserted=1)
    _sync(service)
    rows, _ = _rows(client)
    assert len(_list(client)["items"]) == len(rows) == 2
    assert rows[original["id"]]["video"] == first["video"]
    assert rows[original["id"]]["token"] == original["token"]
    assert {r["content"] for r in rows.values()} == {first["content"], fresh["content"]}
    _counts(mod.ingest(zx.STORE, batch, projects, commit=True), skipped=2)


def test_deduplication_respects_mode_and_repeated_content_inside_a_batch(flow):
    client, _, projects = flow
    first = _entry(projects)
    document = _entry(projects, domain="person", mode="document")
    result = mod.ingest(zx.STORE, [first, deepcopy(first), document], projects, commit=True)
    _counts(result, planned=2, skipped=1, inserted=2)
    rows, _ = _rows(client)
    assert len(rows) == 2 and {r["mission_type"] for r in rows.values()} == {"software", "document"}


@pytest.mark.parametrize("action", ["approve", "reject", "revoke"])
def test_replay_cannot_reopen_or_overwrite_owner_decisions(flow, action):
    client, service, projects = flow
    entry = _entry(projects)
    mod.ingest(zx.STORE, [entry], projects, commit=True)
    rows, revision = _rows(client)
    rule, = rows.values()
    first_action = "reject" if action == "reject" else "approve"
    assert _decide(client, rule, revision, first_action).status_code == 200
    if action == "revoke":
        rows, revision = _rows(client)
        assert _decide(client, rows[rule["id"]], revision, "revoke").status_code == 200
    before = _stored()
    _counts(mod.ingest(zx.STORE, [entry], projects, commit=True), skipped=1)
    # A second extraction of the exact same file can use completely different words.
    _counts(mod.ingest(zx.STORE, [_entry(projects, 8)], projects, commit=True), skipped=1)
    _counts(mod.ingest(zx.STORE, [_entry(projects, digest="ef" * 32)], projects, commit=True), skipped=1)
    assert _stored() == before
    _sync(service)
    current, = _rows(client)[0].values()
    assert current["state"] == {"approve": "active", "reject": "rejected", "revoke": "revoked"}[action]
    assert current["id"] == rule["id"] and current["token"] == rule["token"]
    assert (entry["content"] in _guidance(_mission(service))) == (action == "approve")


def test_general_advice_requires_authenticated_owner_and_a_current_preview(flow):
    client, service, projects = flow
    entry = _entry(projects)
    mod.ingest(zx.STORE, [entry], projects, commit=True)
    rows, revision = _rows(client)
    rule, = rows.values()
    old = _mission(service, key="before-general")
    assert entry["content"] not in _guidance(old)
    for claims in ({"uid": "2"}, {"auth_mode": "development"}, {"type": "refresh"}):
        _login(client, **claims)
        assert _decide(client, rule, revision).status_code == 403
    _login(client)
    wrong = ("0" if rule["token"][0] != "0" else "1") + rule["token"][1:]
    assert _decide(client, rule, revision, token=wrong).status_code == 409
    assert _decide(client, rule, revision + 1).status_code == 409
    assert _decide(client, rule, revision, content="替换规则").status_code == 422
    assert _decide(client, rule, revision).status_code == 200
    assert _decide(client, rule, revision).status_code == 409
    assert _guidance(_mission(service, key="before-general")) == _guidance(old)
    text = _guidance(_mission(service))
    assert text.count(entry["content"]) == 1 and entry["video"]["quote"] not in text
    assert entry["content"] not in _guidance(_mission(service, mode="document"))
    adopted = _complete(service)
    _complete(service, binding="absent")
    _sync(service)
    report = _rows(client)[0][rule["id"]]["impact"]
    assert "参考" in report["focus"]
    assert [s["mission_id"] for s in report["after"]["sources"]] == [adopted]


def test_general_confirmation_rechecks_stored_source(flow):
    client, service, projects = flow
    mod.ingest(zx.STORE, [_entry(projects)], projects, commit=True)
    rows, revision = _rows(client)
    rule, = rows.values()
    with closing(sqlite3.connect(zx.STORE)) as db, db:
        db.execute("DELETE FROM video_sources WHERE id=?", (rule["id"],))
    assert _decide(client, rule, revision).status_code == 409
    assert rule["content"] not in _guidance(_mission(service))


def test_local_command_checks_mode_and_reports_only_review_metadata(flow, monkeypatch):
    client, _, projects = flow
    entry = _entry(projects)
    monkeypatch.setattr(mod, "_projects", lambda: [
        {"id": "project-1", "name": projects["project-1"], "mode": "software"},
    ])
    with pytest.raises(ValueError):
        mod.run("submit", [dict(entry, mission_type="document")])
    digest = entry["video"]["sha256"]
    _counts(mod.run("preview", [entry]), planned=1)
    assert mod.run("status", digest)["items"] == []
    _counts(mod.run("submit", [entry]), planned=1, inserted=1)
    rows, revision = _rows(client)
    rule, = rows.values()
    assert _decide(client, rule, revision, "reject").status_code == 200
    status = mod.run("status", digest)
    item, = status["items"]
    assert item["id"] == rule["id"] and item["state"] == "rejected"
    assert entry["content"] not in str(status) and entry["video"]["quote"] not in str(status)
    assert rule["token"] not in str(status)


def test_replay_still_validates_sensitive_or_unauthorized_fields(flow):
    _, _, projects = flow
    entry = _entry(projects)
    mod.ingest(zx.STORE, [entry], projects, commit=True)
    before = _stored()
    for unsafe in (dict(entry, state="active"), dict(entry, reason="access_token=synthetic")):
        with pytest.raises(ValueError):
            mod.ingest(zx.STORE, [unsafe], projects, commit=True)
    assert _stored() == before


@pytest.mark.parametrize("field,value", [
    ("state", "active"), ("owner", "2"), ("sources", [{"mission_id": "fake"}]),
    ("project_id", "unknown-project"), ("video.project_name", "不匹配的项目名称"),
    ("video.sha256", "fe" * 32), ("video.sha256", "not-a-digest"),
    ("video.check", " "), ("video.url", "https://example.invalid"),
    ("pattern", "missing_proof"), ("domain", "unknown"), ("mission_type", "unknown"),
    ("content", "长" * 121),
])
def test_invalid_tail_rejects_entire_batch_before_any_write(flow, field, value):
    _, _, projects = flow
    bad = _entry(projects, 2)
    if field.startswith("video."):
        bad["video"][field.split(".")[1]] = value
    else:
        bad[field] = value
    before = _stored()
    with pytest.raises(ValueError):
        mod.ingest(zx.STORE, [_entry(projects), bad], projects, commit=True)
    assert _stored() == before
