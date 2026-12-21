"""The library is private, read-only, and can contain videos with no proposal."""
import io

import pytest

from services import zhixing_video_archive as va, zhixing_video_playback as media, zhixing_receipts as zx
from tests.test_zhixing_rules import _login, sandbox
from tests.test_zhixing_video_archive import media_source, archived, DIGEST, REPORT, MEDIA, _private

ROOT = "/api/v3/command-center/zhixing/videos"
ITEM = ROOT + "/" + DIGEST


def test_filters_detail_and_headers(archived):
    client, _, header = archived
    r = client.get(ROOT, params={"q":"隔离视频", "project":"project-1"})
    _private(r)
    card, = r.json()["items"]
    assert card["sha256"] == DIGEST and card["rule_count"]==4 and card["active_count"]==0
    r = client.get(ITEM)
    _private(r)
    detail = r.json()
    assert detail["reports"][0]["content"]==REPORT
    assert all("token" not in rule and rule["state"]=="pending" for rule in detail["rules"])
    for rule in detail["rules"]:
        assert client.get(ROOT,params={"rule":rule["id"],"domain":rule["domain"]}).json()["total"]==1
    assert client.get(ROOT, params={"limit":999}).status_code==422
    assert client.get(ROOT+"/bad").status_code==404
    assert client.get(ITEM+"/manifest.json").status_code==404


@pytest.mark.parametrize("claims", [{"uid":"2"},{"role":"staff"},{"active":False}])
def test_owner_only(archived, claims):
    client, _, _ = archived
    _login(client,**claims)
    for route in (ROOT, ITEM, ITEM+"/cover", ITEM+"/play", ITEM+"/original"):
        r = client.get(route)
        assert r.status_code==403 and REPORT not in r.text


def test_media_and_download(archived, monkeypatch):
    client, _, _ = archived
    monkeypatch.setattr(media,"prepare",media.original)
    monkeypatch.setattr(media,"cover",media.original)
    r = client.get(ITEM+"/original")
    _private(r)
    assert "attachment" in r.headers["content-disposition"] and r.content==MEDIA
    r = client.get(ITEM+"/play", headers={"Range":"bytes=1-8"})
    assert r.status_code==206 and r.content==MEDIA[1:9] and r.headers["content-type"]=="video/mp4"
    assert client.get(ITEM+"/cover").headers["content-type"]=="image/jpeg"


def test_classify_even_when_no_rule(archived):
    client, _, header = archived
    base = dict(header,sha256="f"*64,spans=[],media_size=0,media_sha256="",domains=["tactics"],
                projects=[dict(id="archived",name="已结项")])
    saved = va.archive(zx.STORE, base, io.BytesIO())
    assert saved["domains"]==["tactics"]
    va.archive(zx.STORE, dict(base,domains=["person"]), io.BytesIO())
    card, = client.get(ROOT,params={"project":"archived","domain":"tactics"}).json()["items"]
    assert set(card["domains"])=={"person","tactics"} and card["rule_count"]==0
    assert client.get(ROOT+"/"+"f"*64+"/play").status_code==404
    for extra in (dict(domains=["invented"]),dict(projects=[{"id":"x","name":"token=secret"}])):
        with pytest.raises(ValueError):
            va.archive(zx.STORE, dict(base,**extra), io.BytesIO())
