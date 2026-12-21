"""Exercise owner-only playback using synthetic media and the isolated rule store."""

import hashlib
import io
import sqlite3
from contextlib import closing

import pytest

from services import zhixing_receipts as zx, zhixing_sync, zhixing_video_archive as va
from tests.test_zhixing_impact import _sync
from tests.test_zhixing_rules import URL, _candidate, _decide, _login, _record, sandbox
from tests.test_zhixing_video import _entries, _stage, _videos, staged


MEDIA = b"private-video-fixture" * 4096
DIGEST = hashlib.sha256(MEDIA).hexdigest()
REPORT = "# 隔离视频报告\n\n依据来自四个片段，提案需逐条确认。"
DURATION = 120_000
CLIP_LENGTHS = {"00:12–00:28": 16_000, "00:31–00:55": 24_000,
                "01:00–01:20": 20_000, "01:30–01:54": 24_000}


def _header(entries, media=True):
    source = entries[0]["video"]
    return dict(sha256=source["sha256"], title=source["title"], report=REPORT,
                spans=[e["video"]["span"] for e in entries],
                media_size=len(MEDIA) if media else 0, media_sha256=DIGEST if media else "")


def _clip(span):
    return b"fake-mp4:" + span.encode("utf-8")


def _make_clips(media, spans, dest):
    assert media.read_bytes() == MEDIA
    dest.mkdir(parents=True, exist_ok=True)
    clips = {}
    for index, span in enumerate(spans):
        path = dest / f"segment-{index}.mp4"
        path.write_bytes(_clip(span))
        path.chmod(0o600)
        clips[span] = path
    return DURATION, clips


def _url(rule_id):
    return f"{URL}/{rule_id}/video"


def _private(response):
    assert response.status_code == 200, response.text[:180]
    cache = response.headers["cache-control"].lower()
    assert "private" in cache and "no-store" in cache


def _missing(client, rid):
    for suffix in ("", "/clip"):
        response = client.get(_url(rid) + suffix)
        assert response.status_code == 404
        assert REPORT not in response.text and b"fake-mp4:" not in response.content


@pytest.fixture
def media_source(sandbox, monkeypatch):
    client, service = sandbox
    monkeypatch.setattr(zhixing_sync, "pending", lambda: False)
    monkeypatch.setattr(va, "make_clips", _make_clips)
    project = next(p for p in service._list_projects() if p["id"] == "project-1")
    entries = _entries(project["name"])
    for entry in entries:
        entry["video"]["sha256"] = DIGEST
    _sync(service)
    _stage(entries)
    return client, service, _header(entries)


@pytest.fixture
def archived(media_source):
    client, service, header = media_source
    va.archive(zx.STORE, header, io.BytesIO(MEDIA))
    return client, service, header


def test_shared_report_links_each_candidate_to_its_own_private_clip(archived):
    client, _, header = archived
    rules, _ = _videos(client)
    assert len(rules) == len(CLIP_LENGTHS)
    for rule in rules.values():
        span = rule["video"]["span"]
        url = _url(rule["id"])
        response = client.get(url)
        _private(response)
        info = response.json()
        assert info["sha256"] == DIGEST and info["title"] == header["title"]
        assert info["span"] == span and info["report"] == REPORT
        assert info["playable"] is True and info["archived_at"]
        assert info["duration_ms"] == DURATION and info["clip_duration_ms"] == CLIP_LENGTHS[span]
        assert str(zx.STORE.parent) not in response.text and rule["token"] not in response.text
        response = client.get(url + "/clip")
        _private(response)
        assert response.headers["content-type"].split(";")[0] == "video/mp4"
        assert response.content == _clip(span)


@pytest.mark.parametrize("claims", [
    {"uid": "2"}, {"role": "user"}, {"active": False}, {"type": "refresh"},
])
def test_other_accounts_cannot_read_reports_or_media(archived, claims):
    client, _, _ = archived
    rule = _videos(client)[0]["video/followup"]
    _login(client, **claims)
    for suffix in ("", "/clip"):
        response = client.get(_url(rule["id"]) + suffix)
        assert response.status_code == 403
        assert REPORT not in response.text and b"fake-mp4:" not in response.content


def test_rule_id_cannot_be_replaced_by_a_video_digest_or_ordinary_candidate(archived):
    client, service, _ = archived
    _record(service)
    _record(service)
    ordinary, _ = _candidate(client)
    for rid in (ordinary["id"], DIGEST, "0" * 64):
        _missing(client, rid)


@pytest.mark.parametrize("received", [MEDIA[:-1], b"!" + MEDIA[1:]], ids=["truncated", "wrong-digest"])
def test_incomplete_or_corrupted_upload_never_publishes_a_report(media_source, received):
    client, _, header = media_source
    before = _videos(client)
    with pytest.raises(ValueError):
        va.archive(zx.STORE, header, io.BytesIO(received))
    assert _videos(client) == before
    rule = before[0]["video/followup"]
    _missing(client, rule["id"])
    va.archive(zx.STORE, header, io.BytesIO(MEDIA))
    assert client.get(_url(rule["id"]) + "/clip").content == _clip(rule["video"]["span"])


def test_report_without_original_has_no_playback(staged, monkeypatch):
    client, _, entries = staged
    monkeypatch.setattr(va, "make_clips", lambda *args: pytest.fail("no original was supplied"))
    header = _header(entries, media=False)
    va.archive(zx.STORE, header, io.BytesIO())
    for rule in _videos(client)[0].values():
        url = _url(rule["id"])
        response = client.get(url)
        _private(response)
        info = response.json()
        assert info["report"] == REPORT and info["sha256"] == header["sha256"]
        assert info["span"] == rule["video"]["span"] and info["playable"] is False
        assert client.get(url + "/clip").status_code == 404


def test_archive_replay_never_changes_review_and_revoked_rule_retains_source(archived):
    client, service, header = archived
    rows, revision = _videos(client)
    target = rows["video/review"]
    assert all(r["state"] == "pending" for r in rows.values())
    assert _decide(client, target, revision).status_code == 200
    active, current = _videos(client)
    assert active["video/review"]["state"] == "active"
    va.archive(zx.STORE, header, io.BytesIO(MEDIA))
    assert _videos(client) == (active, current)
    assert _decide(client, active["video/review"], current, "revoke").status_code == 200
    va.archive(zx.STORE, header, io.BytesIO(MEDIA))
    _sync(service)
    assert _videos(client)[0]["video/review"]["state"] == "revoked"
    url = _url(target["id"])
    assert client.get(url).json()["report"] == REPORT
    assert client.get(url + "/clip").content == _clip(target["video"]["span"])
    with closing(sqlite3.connect(zx.STORE)) as db:
        decisions = db.execute("SELECT action FROM rule_decisions ORDER BY seq").fetchall()
        assert decisions == [("approve",), ("revoke",)]
        assert not db.execute("SELECT 1 FROM ontology_edges WHERE rule_id=?", (target["id"],)).fetchone()


def test_no_archive_does_not_block_normal_candidate_review(media_source):
    client, service, _ = media_source
    _record(service)
    _record(service)
    ordinary, revision = _candidate(client)
    video = _videos(client)[0]["video/milestone"]
    _missing(client, video["id"])
    _missing(client, ordinary["id"])
    assert _decide(client, ordinary, revision).status_code == 200
    assert _candidate(client)[0]["state"] == "active"
    assert _videos(client)[0]["video/milestone"]["state"] == "pending"
