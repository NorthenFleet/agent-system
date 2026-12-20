"""IP 白名单中间件（纯 ASGI）。

为什么不用 BaseHTTPMiddleware：本服务有 SSE 长连接（`/api/v1/workspace/runs/*/events`）
和 WebSocket，`BaseHTTPMiddleware` 会把下游响应再包一层，历史上容易造成流式响应缓冲
或断流。这里只在调用下游**之前**检查 `scope`，完全不碰响应体，因此对 SSE / WS 零影响。

安全背景（2026-12-05 实测）：后端监听 0.0.0.0，且处于开发模式（`login_enabled=false`），
`POST /api/v2/auth/development-session` 无需任何凭证即可签发 admin 令牌，信任网段包含
整个 tailnet（100.64.0.0/10）。因此必须在**最外层**先做来源 IP 限制。

配置：
- ``API_IP_ALLOWLIST``  逗号分隔的 CIDR 或单 IP；``off`` 关闭；留空使用默认网络。
- ``API_IP_ALLOWLIST_TRUST_PROXY``  是否信任 ``X-Forwarded-For`` 首段（默认 false）。
  默认不信任：否则任何人都能用伪造的转发头绕过白名单。只有确实挂在可信反代后面才打开。

失败语义（fail closed）：配置里出现无法解析的条目时跳过并记 ERROR；若**全部**无法解析，
按"拒绝所有"处理，而不是悄悄放行——把配置写错变成可察觉的故障，而不是静默的洞。
"""

from __future__ import annotations

import ipaddress
import logging
import os
from typing import Iterable, Sequence

logger = logging.getLogger(__name__)

ENV_ALLOWLIST = "API_IP_ALLOWLIST"
ENV_TRUST_PROXY = "API_IP_ALLOWLIST_TRUST_PROXY"

_DISABLED_TOKENS = {"off", "none", "disabled", "0", "false"}

# 与 `routers.auth_router.TRUSTED_DEVELOPMENT_NETWORKS` 保持一致（tests 里有防漂移断言）。
# 含义：能免凭证拿到开发态 admin 令牌的网段，就是允许访问 API 的全部网段。
# 注意 100.64.0.0/10 与 fd7a:115c:a1e0::/48 覆盖**整个 tailnet**，若不需要请用
# API_IP_ALLOWLIST 显式收窄。
DEFAULT_NETWORKS: tuple[ipaddress._BaseNetwork, ...] = tuple(
    ipaddress.ip_network(cidr)
    for cidr in (
        "127.0.0.0/8",
        "::1/128",
        "192.168.31.0/24",
        "192.168.3.0/24",
        "100.64.0.0/10",
        "fd7a:115c:a1e0::/48",
    )
)

# Starlette TestClient 用 "testclient" 作为 client host；本仓大量既有测试依赖它，
# 与 auth_router 的既有约定保持一致，视为本机。
_LOOPBACK_ALIASES = {"localhost", "testclient"}

_DENY_BODY = b'{"detail":"ip_not_allowed"}'


def parse_allowlist(raw: str | None) -> tuple[tuple[ipaddress._BaseNetwork, ...], tuple[str, ...]]:
    """把逗号分隔的配置解析成网络元组，并返回无法解析的原始条目。"""
    networks: list[ipaddress._BaseNetwork] = []
    invalid: list[str] = []
    for token in (raw or "").replace(";", ",").split(","):
        token = token.strip()
        if not token:
            continue
        try:
            networks.append(ipaddress.ip_network(token, strict=False))
        except ValueError:
            invalid.append(token)
    return tuple(networks), tuple(invalid)


def resolve_networks(raw: str | None = None) -> tuple[ipaddress._BaseNetwork, ...] | None:
    """解析生效的网络集合。

    返回 ``None`` 表示白名单**关闭**（放行一切）；返回空元组表示**拒绝所有**
    （配置存在但全部无法解析，fail closed）。
    """
    if raw is None:
        raw = os.getenv(ENV_ALLOWLIST, "")
    text = (raw or "").strip()
    if text.lower() in _DISABLED_TOKENS:
        logger.warning("%s=%s，IP 白名单已关闭", ENV_ALLOWLIST, text)
        return None
    if not text:
        return DEFAULT_NETWORKS

    networks, invalid = parse_allowlist(text)
    if invalid:
        logger.error("%s 中有无法解析的条目并被忽略: %s", ENV_ALLOWLIST, ", ".join(invalid))
    if not networks:
        logger.error("%s 没有任何可用条目，按拒绝所有处理（fail closed）", ENV_ALLOWLIST)
        return ()
    return networks


def client_host(scope: dict, trust_proxy: bool = False) -> str | None:
    """取来源地址。只有显式信任反代时才读 X-Forwarded-For 首段。"""
    if trust_proxy:
        for name, value in scope.get("headers") or ():
            if name == b"x-forwarded-for":
                first = value.decode("latin-1").split(",")[0].strip()
                if first:
                    return first
    client = scope.get("client")
    if not client:
        return None
    return client[0]


def is_allowed(host: str | None, networks: Iterable[ipaddress._BaseNetwork]) -> bool:
    if host in _LOOPBACK_ALIASES:
        return True
    if not host:
        # 拿不到来源地址时必须拒绝：宁可挡住异常链路，也不要默认放行。
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return any(
        network.version == address.version and address in network for network in networks
    )


# 哨兵：区分"没传参数（按环境变量解析）"和"显式传 None（关闭白名单）"。
# 早先用 None 兼表两者，导致调用方无法表达"关闭"。
AUTO = object()


class IPAllowlistMiddleware:
    """最外层来源 IP 闸门。

    ``networks`` 省略或传 :data:`AUTO` 时按环境变量解析；显式传 ``None`` 表示关闭；
    传空序列表示拒绝所有。
    """

    def __init__(
        self,
        app,
        networks: Sequence[ipaddress._BaseNetwork] | None | object = AUTO,
        trust_proxy: bool | None = None,
    ) -> None:
        self.app = app
        if networks is AUTO:
            self.networks = resolve_networks()
        elif networks is None:
            self.networks = None
        else:
            self.networks = tuple(networks)
        if trust_proxy is None:
            trust_proxy = os.getenv(ENV_TRUST_PROXY, "false").strip().lower() in {"1", "true", "yes", "on"}
        self.trust_proxy = trust_proxy
        if self.networks is not None:
            logger.info(
                "IP 白名单已启用（%d 个网段，trust_proxy=%s）",
                len(self.networks),
                self.trust_proxy,
            )

    async def __call__(self, scope, receive, send):
        if scope.get("type") not in ("http", "websocket") or self.networks is None:
            await self.app(scope, receive, send)
            return

        host = client_host(scope, self.trust_proxy)
        if is_allowed(host, self.networks):
            await self.app(scope, receive, send)
            return

        logger.warning(
            "拒绝非白名单来源: host=%s path=%s", host, scope.get("path", "")
        )
        if scope.get("type") == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await send(
            {
                "type": "http.response.start",
                "status": 403,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(_DENY_BODY)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": _DENY_BODY})
