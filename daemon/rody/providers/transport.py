"""HTTP transport for the provider gateway.

The real implementation uses only the standard library, so the daemon has no
network dependency beyond Python itself. Tests substitute a fake transport.
"""

from __future__ import annotations

import asyncio
import json
import threading
import urllib.error
import urllib.request
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from ..errors import ProviderError


@dataclass(slots=True)
class HttpResponse:
    status: int
    data: dict[str, Any] | None
    text: str
    headers: dict[str, str] = field(default_factory=dict)


class Transport(Protocol):
    async def post_json(
        self,
        url: str,
        headers: Mapping[str, str],
        body: Any,
        timeout: float = 30.0,
    ) -> HttpResponse: ...

    def stream_lines(
        self,
        url: str,
        headers: Mapping[str, str],
        body: Any,
        timeout: float = 60.0,
    ) -> AsyncIterator[str]: ...


class UrllibTransport:
    def __init__(self, user_agent: str = "rody-daemon/0.1") -> None:
        self.user_agent = user_agent

    async def post_json(
        self,
        url: str,
        headers: Mapping[str, str],
        body: Any,
        timeout: float = 30.0,
    ) -> HttpResponse:
        return await asyncio.to_thread(self._post, url, dict(headers), body, timeout)

    def _post(
        self,
        url: str,
        headers: dict[str, str],
        body: Any,
        timeout: float,
    ) -> HttpResponse:
        request_headers = {"User-Agent": self.user_agent, "Content-Type": "application/json"}
        request_headers.update(headers)
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=request_headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                raw = response.read()
                text = raw.decode("utf-8", errors="replace")
                parsed = json.loads(text) if text.strip() else None
                return HttpResponse(response.status, parsed, text, dict(response.headers))
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            text = raw.decode("utf-8", errors="replace")
            try:
                parsed = json.loads(text) if text.strip() else None
            except json.JSONDecodeError:
                parsed = None
            return HttpResponse(exc.code, parsed, text, dict(exc.headers))
        except urllib.error.URLError as exc:
            raise ProviderError(f"network error: {exc.reason}") from exc
        except (TimeoutError, OSError) as exc:
            raise ProviderError(f"network error: {exc}") from exc

    async def get_json(
        self,
        url: str,
        headers: Mapping[str, str] | None = None,
        timeout: float = 8.0,
    ) -> HttpResponse:
        """GET a JSON document (model discovery). Never raises on HTTP errors."""
        return await asyncio.to_thread(self._get, url, dict(headers or {}), timeout)

    def _get(self, url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
        request_headers = {"User-Agent": self.user_agent, "Accept": "application/json"}
        request_headers.update(headers)
        req = urllib.request.Request(url, headers=request_headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                raw = response.read()
                text = raw.decode("utf-8", errors="replace")
                parsed = json.loads(text) if text.strip() else None
                return HttpResponse(response.status, parsed, text, dict(response.headers))
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            text = raw.decode("utf-8", errors="replace")
            try:
                parsed = json.loads(text) if text.strip() else None
            except json.JSONDecodeError:
                parsed = None
            return HttpResponse(exc.code, parsed, text, dict(exc.headers))
        except urllib.error.URLError as exc:
            raise ProviderError(f"network error: {exc.reason}") from exc
        except (TimeoutError, OSError) as exc:
            raise ProviderError(f"network error: {exc}") from exc

    async def stream_lines(
        self,
        url: str,
        headers: Mapping[str, str],
        body: Any,
        timeout: float = 60.0,
    ) -> AsyncIterator[str]:
        loop = asyncio.get_event_loop()
        queue: asyncio.Queue[str | BaseException | None] = asyncio.Queue()
        request_headers = {"User-Agent": self.user_agent, "Content-Type": "application/json"}
        request_headers.update(headers)
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")

        def worker() -> None:
            try:
                req = urllib.request.Request(url, data=data, headers=request_headers, method="POST")
                with urllib.request.urlopen(req, timeout=timeout) as response:
                    for raw in response:
                        loop.call_soon_threadsafe(queue.put_nowait, raw.decode("utf-8", "replace").rstrip("\n"))
            except urllib.error.HTTPError as exc:
                loop.call_soon_threadsafe(queue.put_nowait, ProviderError(f"http {exc.code}", status=exc.code))
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                loop.call_soon_threadsafe(queue.put_nowait, ProviderError(f"network error: {exc}"))
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, None)

        threading.Thread(target=worker, daemon=True).start()
        while True:
            item = await queue.get()
            if item is None:
                break
            if isinstance(item, BaseException):
                raise item
            yield item
