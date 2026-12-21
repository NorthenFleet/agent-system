"""Short-lived per-player access for native byte-range reads, never a login cookie."""
from __future__ import annotations

from dataclasses import dataclass, field
import secrets
import threading
import time

from fastapi import HTTPException, Request, Response

PREFIX = "/api/v3/command-center/zhixing/streams/"
COOKIE = "zhixing_play"
TTL = 600
MAX_OPEN = 64
HEADERS = {"Cache-Control":"private, no-store, no-transform", "Vary":"Cookie, Authorization",
           "X-Content-Type-Options":"nosniff", "Cross-Origin-Resource-Policy":"same-origin",
           "Referrer-Policy":"no-referrer"}


@dataclass(frozen=True)
class Play:
    sha256: str
    quality: str
    rule_id: str
    authorization: str = field(repr=False)
    secret: str = field(repr=False)
    expires: float


_players: dict[str, Play] = {}
_lock = threading.Lock()
_housekeeping: threading.Timer | None = None


def _expire():
    global _housekeeping
    with _lock:
        _housekeeping = None
        _prune()


def _prune():
    global _housekeeping
    now = time.monotonic()
    for key in tuple(_players):
        if _players[key].expires <= now:
            _players.pop(key)
    if _players and _housekeeping is None:
        _housekeeping = threading.Timer(60, _expire)
        _housekeeping.daemon = True
        _housekeeping.start()


def same_origin(request):
    origin = request.headers.get("origin")
    site = request.headers.get("sec-fetch-site")
    if (origin and origin != str(request.base_url).rstrip("/")) or (site and site!="same-origin"):
        raise HTTPException(403,"仅限本系统内播放",headers=HEADERS)


def _denied():
    raise HTTPException(401,"播放会话已失效，请重新打开视频",headers=HEADERS)


def issue(request: Request, response: Response, sha256, quality, rule_id, *, renew=""):
    """Called only after the existing owner dependency authenticated the bearer."""
    same_origin(request)
    authorization = request.headers.get("authorization","")
    if not authorization.startswith("Bearer ") or len(authorization)<=7:
        _denied()
    key = renew or secrets.token_hex(16)
    secret = secrets.token_urlsafe(32)
    with _lock:
        if renew:
            old = _players.get(key)
            if (not old or old.expires <= time.monotonic() or old.authorization != authorization
                    or (old.sha256,old.quality,old.rule_id)!=(sha256,quality,rule_id)
                    or not _matches(old,request)):
                _denied()
            secret = old.secret
        _prune()
        if not renew and len(_players)>=MAX_OPEN:
            raise HTTPException(429,"请关闭其他播放器再试",headers=HEADERS)
        _players[key] = Play(sha256,quality,rule_id,authorization,secret,time.monotonic()+TTL)
        _prune()
    response.headers.update(HEADERS)
    response.set_cookie(COOKIE, secret, path=PREFIX+key, max_age=TTL, httponly=True,
                        samesite="strict", secure=request.url.scheme=="https")
    return {"stream_id":key,"expires_in":TTL,"quality":quality}


def _matches(item,request):
    value = request.cookies.get(COOKIE,"")
    return value.isascii() and secrets.compare_digest(value,item.secret)


def resolve(key, request):
    same_origin(request)
    with _lock:
        _prune()
        item = _players.get(key)
        if (not item or not _matches(item,request)
                or request.headers.get("authorization",item.authorization)!=item.authorization):
            _denied()
        return item


def close(key, request):
    same_origin(request)
    with _lock:
        item = _players.get(key)
        if item and _matches(item,request):
            _players.pop(key,None)
    response = Response(status_code=204,headers=HEADERS)
    response.delete_cookie(COOKIE,path=PREFIX+key,httponly=True,samesite="strict",
                           secure=request.url.scheme=="https")
    return response
