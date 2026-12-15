"""Optional isolated Playwright browser profile for long web tasks.

Rody never drives the user's everyday Chrome profile. A long research or form
task gets its own persistent profile under
`%LOCALAPPDATA%\\Rody\\browser_profiles\\<name>`: separate cookies, separate
tabs, no interference with the human's mouse or session. The module imports
Playwright lazily so the daemon still boots on machines without it.

The shadow browser refuses to solve login gates: when it sees a password,
2FA or CAPTCHA challenge it reports a `HandoffSignal` so the agent loop pauses
into `PAUSED_HANDOFF` instead of trying to bypass it.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_HUMAN_GATES = re.compile(
    r"(captcha|recaptcha|hcaptcha|two[- ]factor|2fa|verification code|passkey|"
    r"security key|sign in to continue|log in to continue|enter your password)",
    re.IGNORECASE,
)


def default_profiles_root() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    base = Path(local) / "Rody" if local else Path.home() / ".local" / "share" / "rody"
    return base / "browser_profiles"


def looks_like_human_gate(text: str) -> bool:
    """True when the page is asking for something only a human may complete."""
    return bool(_HUMAN_GATES.search(text or ""))


@dataclass(frozen=True, slots=True)
class HandoffSignal:
    reason: str
    detail: str = ""
    url: str = ""

    def as_event(self) -> dict[str, object]:
        return {"reason": self.reason, "detail": self.detail, "url": self.url}


class ShadowBrowser:
    """Persistent, isolated Chromium context owned by Rody.

    Usage:
        async with ShadowBrowser("research") as browser:
            page = await browser.page()
            signal = await browser.goto(page, "https://example.com")
    """

    def __init__(
        self,
        profile: str = "default",
        *,
        root: Path | str | None = None,
        headless: bool = True,
        viewport: tuple[int, int] = (1280, 800),
    ) -> None:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "-", profile).strip("-.") or "default"
        self.root = Path(root) if root is not None else default_profiles_root()
        self.profile_dir = self.root / safe
        self.headless = headless
        self.viewport = viewport
        self._playwright: Any = None
        self._context: Any = None
        self._browser: Any = None

    @property
    def available(self) -> bool:
        try:
            import importlib.util

            return importlib.util.find_spec("playwright") is not None
        except (ImportError, ValueError):
            return False

    async def __aenter__(self) -> ShadowBrowser:
        await self.start()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    async def start(self) -> None:
        if self._context is not None:
            return
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise RuntimeError(
                "Playwright is not installed; `pip install playwright` and run `playwright install chromium`"
            ) from exc
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self._playwright = await async_playwright().start()
        # `launch_persistent_context` keeps cookies between runs, while the
        # profile directory keeps them away from the user's real browser.
        self._context = await self._playwright.chromium.launch_persistent_context(
            user_data_dir=str(self.profile_dir),
            headless=self.headless,
            viewport={"width": self.viewport[0], "height": self.viewport[1]},
            args=["--disable-blink-features=AutomationControlled"],
        )
        self._browser = None

    async def page(self):
        if self._context is None:
            await self.start()
        pages = self._context.pages  # type: ignore[union-attr]
        return pages[0] if pages else await self._context.new_page()  # type: ignore[union-attr]

    async def goto(self, page: Any, url: str) -> HandoffSignal | None:
        """Navigate and detect a human-only gate on the resulting page."""
        await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
        try:
            text = await page.inner_text("body")
        except Exception as exc:  # pragma: no cover - DOM race
            log.debug("shadow browser body read failed: %s", exc)
            text = ""
        if looks_like_human_gate(text):
            return HandoffSignal("login_required", text[:200], url)
        return None

    async def close(self) -> None:
        if self._context is not None:
            with contextlib.suppress(Exception):
                await self._context.close()
            self._context = None
        if self._playwright is not None:
            with contextlib.suppress(Exception):
                await self._playwright.stop()
            self._playwright = None


__all__ = ["HandoffSignal", "ShadowBrowser", "default_profiles_root", "looks_like_human_gate"]
