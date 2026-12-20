"""IP 白名单中间件测试。

重点覆盖三类容易写错的地方：
1. 配置解析的失败语义（off / 部分非法 / 全部非法）。
2. 伪造 X-Forwarded-For 不能绕过白名单。
3. lifespan / SSE 等非 http scope 必须原样放行，否则服务起不来或流被切断。
"""

from __future__ import annotations

import asyncio
import ipaddress

import pytest

from middleware import ip_allowlist as mod


class _Recorder:
    """记录下游是否被调用，并回一个最小 200。"""

    def __init__(self) -> None:
        self.called = False
        self.scope = None

    async def __call__(self, scope, receive, send):
        self.called = True
        self.scope = scope
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})


async def _drive(middleware, scope):
    sent = []

    async def send(message):
        sent.append(message)

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    await middleware(scope, receive, send)
    return sent


def _http_scope(host, path="/api/v1/workspace/runtime", headers=()):
    return {
        "type": "http",
        "path": path,
        "headers": list(headers),
        "client": (host, 54321) if host else None,
    }


def _status(sent):
    return next(m["status"] for m in sent if m["type"] == "http.response.start")


# ── 配置解析 ──


def test_parse_accepts_cidr_and_single_ip():
    networks, invalid = mod.parse_allowlist("192.168.31.0/24, 10.0.0.5 ,::1")
    assert invalid == ()
    assert ipaddress.ip_network("192.168.31.0/24") in networks
    # 单 IP 必须按 /32（或 /128）收下，否则写单个地址就等于没写
    assert ipaddress.ip_network("10.0.0.5/32") in networks
    assert ipaddress.ip_network("::1/128") in networks


def test_parse_reports_invalid_entries():
    networks, invalid = mod.parse_allowlist("192.168.31.0/24, not-an-ip, 999.1.1.1")
    assert networks == (ipaddress.ip_network("192.168.31.0/24"),)
    assert invalid == ("not-an-ip", "999.1.1.1")


def test_resolve_uses_defaults_when_unset(monkeypatch):
    monkeypatch.delenv(mod.ENV_ALLOWLIST, raising=False)
    assert mod.resolve_networks() == mod.DEFAULT_NETWORKS


@pytest.mark.parametrize("token", ["off", "OFF", "none", "disabled", "0", "false"])
def test_resolve_off_disables(monkeypatch, token):
    monkeypatch.setenv(mod.ENV_ALLOWLIST, token)
    assert mod.resolve_networks() is None


def test_resolve_all_invalid_fails_closed(monkeypatch, caplog):
    monkeypatch.setenv(mod.ENV_ALLOWLIST, "garbage,also-garbage")
    with caplog.at_level("ERROR"):
        assert mod.resolve_networks() == ()
    assert "fail closed" in caplog.text


def test_resolve_partial_invalid_keeps_valid(monkeypatch):
    monkeypatch.setenv(mod.ENV_ALLOWLIST, "192.168.31.0/24,garbage")
    assert mod.resolve_networks() == (ipaddress.ip_network("192.168.31.0/24"),)


# ── 地址判定 ──


@pytest.mark.parametrize(
    "host,expected",
    [
        ("127.0.0.1", True),
        ("192.168.31.144", True),
        ("192.168.31.41", True),
        ("100.81.208.50", True),
        ("::1", True),
        ("192.168.32.10", False),
        ("203.0.113.20", False),
        ("8.8.8.8", False),
        ("not-an-ip", False),
        ("", False),
        (None, False),
    ],
)
def test_is_allowed_against_defaults(host, expected):
    assert mod.is_allowed(host, mod.DEFAULT_NETWORKS) is expected


def test_ipv4_mapped_ipv6_is_matched():
    networks = (ipaddress.ip_network("192.168.31.0/24"),)
    assert mod.is_allowed("::ffff:192.168.31.144", networks) is True
    assert mod.is_allowed("::ffff:203.0.113.1", networks) is False


def test_loopback_aliases_stay_allowed_for_testclient():
    # 本仓大量既有测试用 Starlette TestClient（client host = "testclient"）
    assert mod.is_allowed("testclient", ()) is True
    assert mod.is_allowed("localhost", ()) is True
    # 但真实地址在空集合下必须被拒（fail closed 不能被别名绕过）
    assert mod.is_allowed("127.0.0.1", ()) is False


# ── ASGI 行为 ──


def test_denied_http_returns_403_and_skips_downstream():
    downstream = _Recorder()
    middleware = mod.IPAllowlistMiddleware(downstream, networks=(ipaddress.ip_network("192.168.31.0/24"),))
    sent = asyncio.run(_drive(middleware, _http_scope("203.0.113.20")))
    assert downstream.called is False
    assert _status(sent) == 403
    body = next(m["body"] for m in sent if m["type"] == "http.response.body")
    assert b"ip_not_allowed" in body


def test_allowed_http_passes_through():
    downstream = _Recorder()
    middleware = mod.IPAllowlistMiddleware(downstream, networks=(ipaddress.ip_network("192.168.31.0/24"),))
    sent = asyncio.run(_drive(middleware, _http_scope("192.168.31.144")))
    assert downstream.called is True
    assert _status(sent) == 200


def test_missing_client_is_denied():
    downstream = _Recorder()
    middleware = mod.IPAllowlistMiddleware(downstream, networks=mod.DEFAULT_NETWORKS)
    sent = asyncio.run(_drive(middleware, _http_scope(None)))
    assert downstream.called is False
    assert _status(sent) == 403


def test_websocket_denied_closes_with_policy_violation():
    downstream = _Recorder()
    middleware = mod.IPAllowlistMiddleware(downstream, networks=mod.DEFAULT_NETWORKS)
    scope = {"type": "websocket", "path": "/ws", "headers": [], "client": ("203.0.113.20", 1234)}
    sent = asyncio.run(_drive(middleware, scope))
    assert downstream.called is False
    assert sent == [{"type": "websocket.close", "code": 1008}]


def test_lifespan_scope_is_never_blocked():
    """启动/关闭事件没有 client 字段，拦下它服务根本起不来。"""
    downstream = _Recorder()
    middleware = mod.IPAllowlistMiddleware(downstream, networks=())
    asyncio.run(_drive(middleware, {"type": "lifespan"}))
    assert downstream.called is True
    assert downstream.scope["type"] == "lifespan"


def test_disabled_middleware_passes_everything():
    downstream = _Recorder()
    middleware = mod.IPAllowlistMiddleware(downstream, networks=None)
    sent = asyncio.run(_drive(middleware, _http_scope("203.0.113.20")))
    assert downstream.called is True
    assert _status(sent) == 200


def test_omitted_networks_resolves_from_env(monkeypatch):
    """不传 networks 时必须读环境变量，而不是被当成关闭。"""
    monkeypatch.setenv(mod.ENV_ALLOWLIST, "192.168.31.0/24")
    downstream = _Recorder()
    middleware = mod.IPAllowlistMiddleware(downstream)
    sent = asyncio.run(_drive(middleware, _http_scope("203.0.113.20")))
    assert downstream.called is False
    assert _status(sent) == 403


def test_spoofed_forwarded_header_is_ignored_by_default():
    downstream = _Recorder()
    middleware = mod.IPAllowlistMiddleware(
        downstream,
        networks=(ipaddress.ip_network("192.168.31.0/24"),),
        trust_proxy=False,
    )
    scope = _http_scope("203.0.113.20", headers=[(b"x-forwarded-for", b"192.168.31.144")])
    sent = asyncio.run(_drive(middleware, scope))
    assert downstream.called is False
    assert _status(sent) == 403


def test_forwarded_header_honored_when_trust_proxy_enabled():
    downstream = _Recorder()
    middleware = mod.IPAllowlistMiddleware(
        downstream,
        networks=(ipaddress.ip_network("192.168.31.0/24"),),
        trust_proxy=True,
    )
    scope = _http_scope("203.0.113.20", headers=[(b"x-forwarded-for", b"192.168.31.144, 10.0.0.1")])
    sent = asyncio.run(_drive(middleware, scope))
    assert downstream.called is True
    assert _status(sent) == 200


def test_trust_proxy_reads_env(monkeypatch):
    monkeypatch.setenv(mod.ENV_TRUST_PROXY, "true")
    assert mod.IPAllowlistMiddleware(_Recorder(), networks=()).trust_proxy is True
    monkeypatch.setenv(mod.ENV_TRUST_PROXY, "false")
    assert mod.IPAllowlistMiddleware(_Recorder(), networks=()).trust_proxy is False


# ── 与既有信任边界保持一致 ──


def test_default_networks_match_auth_trusted_networks():
    """默认白名单必须与免凭证开发会话的信任网段一致，否则会出现
    "能拿到 admin 令牌但访问被拒" 或 "能访问但拿不到令牌" 的错配。"""
    from routers.auth_router import TRUSTED_DEVELOPMENT_NETWORKS

    assert set(mod.DEFAULT_NETWORKS) == set(TRUSTED_DEVELOPMENT_NETWORKS)
