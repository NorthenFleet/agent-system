"""Only real owner sessions may stream one designated asset via the native player."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from routers import command_center_router as router
from services import zhixing_video_playback as media, zhixing_video_stream as stream
from tests.test_zhixing_rules import _login, sandbox, URL
from tests.test_zhixing_video_archive import media_source, archived, DIGEST, MEDIA, _clip
from tests.test_zhixing_video import _videos

START=URL.rsplit("/",1)[0]+"/videos/"+DIGEST+"/stream"
AUTH={"Authorization":"Bearer opaque-test"}
ORIGIN={"Origin":"http://testserver","Sec-Fetch-Site":"same-origin"}


@pytest.fixture
def player(archived,monkeypatch):
    client,_,_=archived
    user=client.app.dependency_overrides[router.get_current_user]()
    svc=client.app.dependency_overrides[router.get_user_service]()
    client.app.dependency_overrides[router.get_db]=lambda:None
    fake_auth=Mock(return_value=user)
    monkeypatch.setattr(router,"get_current_user",fake_auth)
    monkeypatch.setattr(router,"get_user_service",lambda db:svc)
    monkeypatch.setattr(media,"prepare",media.original)
    monkeypatch.setattr(media,"smooth",media.original)
    monkeypatch.setattr(stream,"_players",{})
    yield client,fake_auth


def open_media(client,**payload):
    response=client.post(START,headers={**AUTH,**ORIGIN},json=payload)
    assert response.status_code==200,response.text
    assert "no-store" in response.headers["cache-control"]
    key=response.json()["stream_id"]
    cookie=response.headers["set-cookie"]
    url=stream.PREFIX+key
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Path="+url in cookie
    assert "opaque-test" not in response.text+cookie and response.cookies[stream.COOKIE] not in url
    return url


@pytest.mark.parametrize("quality",["smooth","full"])
def test_native_seeks_and_renew(player,quality):
    client,auth=player
    url=open_media(client,quality=quality)
    head=client.head(url)
    assert head.status_code==200 and not head.content and int(head.headers["content-length"])==len(MEDIA)
    for requested,start,end in (("0-1",0,2),("65536-",65536,len(MEDIA)),("-19",len(MEDIA)-19,len(MEDIA)),
                                ("103-4096",103,4097)):
        r=client.get(url,headers={"Range":"bytes="+requested})
        assert r.status_code==206 and r.content==MEDIA[start:end]
        assert r.headers["content-range"]==f"bytes {start}-{end-1}/{len(MEDIA)}"
        assert r.headers["accept-ranges"]=="bytes" and r.headers["content-type"]=="video/mp4"
        assert "no-store" in r.headers["cache-control"]
    assert auth.call_count==5
    assert client.get(url,headers={"Range":"bytes=99999999-"}).status_code==416
    assert client.post(url+"/renew",headers=AUTH).json()["stream_id"]==url.rsplit("/",1)[-1]
    assert client.get(url,headers={"Range":"bytes=2-3"}).content==MEDIA[2:4]
    assert client.delete(url).status_code==204
    assert client.get(url).status_code==401


def test_clip_bound_to_rule_and_video(archived,player):
    client,_=player
    rules,_=_videos(client)
    rule=next(iter(rules.values()))
    url=open_media(client,quality="clip",rule_id=rule["id"])
    expected=_clip(rule["video"]["span"])
    r=client.get(url,headers={"Range":"bytes=2-7"})
    assert r.status_code==206 and r.content==expected[2:8]
    assert client.get(url).content==expected
    assert client.post(START.replace(DIGEST,"a"*64),headers=AUTH,
                       json={"quality":"clip","rule_id":rule["id"]}).status_code==404
    assert client.post(START,headers=AUTH,json={"quality":"clip"}).status_code==422
    assert client.post(START,headers=AUTH,json={"quality":"full","rule_id":rule["id"]}).status_code==422
    assert client.post(START,headers=AUTH,json={"quality":"original"}).status_code==422


def test_owner_required_for_creation(archived):
    client,_,_=archived
    assert client.post(START,json={}).status_code==401
    for claims in ({"uid":"2"},{"role":"staff"},{"active":False}):
        _login(client,**claims)
        assert client.post(START,json={},headers=AUTH).status_code==403


def test_missing_cookie_foreign_cookie_cross_origin_and_expiry(player,monkeypatch):
    client,_=player
    assert client.post(START,json={},headers={**AUTH,"Origin":"https://other.invalid"}).status_code==403
    url=open_media(client)
    assert client.get(url,headers={"Sec-Fetch-Site":"same-site"}).status_code==403
    assert client.get(url,headers={"Authorization":"Bearer other"}).status_code==401
    second=open_media(client)
    old=stream._players[url.rsplit("/",1)[-1]]
    assert client.get(second,headers={"cookie":stream.COOKIE+"="+old.secret}).status_code==401
    assert client.get(second,headers={"cookie":""}).status_code==401
    assert client.get(url).status_code==200
    monkeypatch.setattr(stream,"time",SimpleNamespace(monotonic=lambda:old.expires+10))
    assert client.get(url).status_code==401
    assert client.post(url+"/renew",headers=AUTH).status_code==401
    assert not stream._players


def test_each_range_revalidates_account_and_original_login(player):
    client,auth=player
    url=open_media(client)
    auth.return_value={"role":"admin","username":"admin","sub":"2"}
    assert client.get(url).status_code==403
    auth.side_effect=HTTPException(401,"expired session")
    assert client.get(url,headers={"range":"bytes=0-22"}).status_code==401
    auth.assert_called_with(AUTH["Authorization"],None)
