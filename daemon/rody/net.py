"""Localhost networking helpers that ignore system/VPN proxies.

Windows proxies configured by VPNs and corporate agents routinely intercept
`127.0.0.1`, producing HTTP 400 on the loopback bus. Every internal check and
test uses an explicit no-proxy opener instead of the ambient environment.
"""

from __future__ import annotations

import urllib.request


def no_proxy_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def is_loopback(host: str) -> bool:
    return host in {"127.0.0.1", "localhost", "::1", "0.0.0.0"}


__all__ = ["is_loopback", "no_proxy_opener"]
