"""Mobile remote companion over LAN.

A phone scans the QR, opens a touch-first page and must enter the 6-digit PIN
before any command runs. Every HTTP path fails closed with 401 when the
high-entropy token or the PIN is missing or wrong; there is no unauthenticated
read of status, memory or the screen.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import secrets
import socket
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

try:
    import segno
except ImportError:  # surfaced with an actionable message, never silently
    segno = None  # type: ignore[assignment]

CommandHandler = Callable[[str, dict], object]


def lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("8.8.8.8", 80))
            return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def _mask(token: str) -> str:
    return token[:4] + "…" + token[-4:] if len(token) > 8 else "…"


class RemoteApp:
    def __init__(self, command_handler: CommandHandler | None = None, *, port: int = 0, host: str = "0.0.0.0") -> None:
        self.token = secrets.token_urlsafe(24)
        self.pin = f"{secrets.randbelow(1_000_000):06d}"
        self.command_handler = command_handler
        self.port = port
        self.host = host
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.loop: asyncio.AbstractEventLoop | None = None

    # ── auth ──────────────────────────────────────────────────────────────
    def token_ok(self, token: str | None) -> bool:
        return bool(token) and hmac.compare_digest(str(token), self.token)

    def authorize(self, token: str | None, pin: str | None) -> bool:
        return self.token_ok(token) and bool(pin) and hmac.compare_digest(str(pin), self.pin)

    # ── runtime ───────────────────────────────────────────────────────────
    def start(self, loop: asyncio.AbstractEventLoop | None = None) -> dict[str, object]:
        self.loop = loop
        if self._server is not None:
            return self.info()
        self._server = ThreadingHTTPServer((self.host, self.port), _handler_class(self))
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self.info()

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        self._thread = None

    def url(self) -> str:
        return f"http://{lan_ip()}:{self.port}/?t={self.token}"

    def qr_svg(self) -> str:
        if segno is None:
            raise RuntimeError("the QR dependency (segno) is not installed; uv pip install segno")
        return segno.make(self.url(), error="m").svg_inline(scale=4, dark="#38e1ff", light="#071019")

    def info(self) -> dict[str, object]:
        return {
            "url": self.url(),
            "pin": self.pin,
            "token_preview": _mask(self.token),
            "qr_svg": self.qr_svg() if segno is not None else "",
            "running": self._server is not None,
        }

    # ── command dispatch ──────────────────────────────────────────────────
    def dispatch(self, method: str, params: dict) -> dict[str, object]:
        if self.command_handler is None:
            return {"ok": False, "error": "remote commands are not wired"}
        result = self.command_handler(method, params)
        if asyncio.iscoroutine(result):
            if self.loop is not None and self.loop.is_running():
                future = asyncio.run_coroutine_threadsafe(result, self.loop)
                return {"ok": True, "result": future.result(timeout=30)}
            return {"ok": True, "result": asyncio.run(result)}
        return {"ok": True, "result": result}

    def mobile_html(self) -> str:
        return _MOBILE_HTML.replace("__TOKEN__", self.token)


_MOBILE_HTML = """<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>رودي من الموبايل</title>
<style>
:root{--bg:#04070f;--line:#16283d;--ink:#d8ecff;--muted:#7c94ad;--cyan:#38e1ff;--violet:#c084fc;--danger:#ff7a90}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(900px 600px at 80% -10%,#0e2236,#04070f 60%);color:var(--ink);font-family:system-ui,"Segoe UI",Tahoma,sans-serif;padding:18px;min-height:100vh}
h1{font-size:20px;letter-spacing:.18em;color:var(--cyan);margin:8px 0 2px}.sub{color:var(--muted);font-size:12px;margin-bottom:18px}
.card{background:#0a1524ee;border:1px solid var(--line);border-radius:16px;padding:14px;margin-bottom:12px}
.card h2{font-size:12px;color:var(--muted);margin:0 0 10px;letter-spacing:.1em}
.pin{display:flex;gap:8px}.pin input{flex:1;font-size:20px;letter-spacing:.4em;text-align:center;background:#08111d;border:1px solid var(--line);border-radius:10px;color:var(--ink);padding:10px}
button{font:inherit;background:#0d1a2b;border:1px solid var(--line);border-radius:10px;color:var(--ink);padding:10px 12px}
button.primary{border-color:var(--cyan);color:var(--cyan)}button.danger{border-color:#ff7a9055;color:var(--danger)}
.row{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
textarea,input[type=text]{width:100%;background:#08111d;border:1px solid var(--line);border-radius:10px;color:var(--ink);padding:10px;font:inherit}
pre{white-space:pre-wrap;font-size:12px;color:var(--muted);background:#060d17;border-radius:10px;padding:10px;min-height:40px}
</style></head><body>
<h1>RODY · من الموبايل</h1><div class="sub">جهازك على نفس الشبكة. محتاج رقم الـ PIN من رودي على الكمبيوتر.</div>
<div class="card" id="gate"><h2>الدخول</h2><div class="pin"><input id="pin" inputmode="numeric" maxlength="6" placeholder="000000" aria-label="PIN"><button class="primary" onclick="unlock()">فتح</button></div><div class="sub" id="gateMsg"></div></div>
<div id="app" style="display:none">
<div class="card"><h2>اسأل رودي</h2><textarea id="text" rows="3" placeholder="اكتب أو قول أي حاجة…"></textarea><div class="row"><button class="primary" onclick="sendChat()">ابعت</button><button onclick="quick('اشرح الشاشة')">اشرح الشاشة</button><button onclick="quick('وضع السبات')">سبات</button><button class="danger" onclick="quick('إيقاف كامل')">إيقاف فوري</button></div></div>
<div class="card"><h2>الحالة</h2><div class="row"><button onclick="cmd('power.wake',{by:'tray'})">صحوة</button><button onclick="cmd('listening.set',{mode:'ambient'})">يسمعني دايماً</button><button onclick="cmd('listening.set',{mode:'wake_word'})">بالاسم بس</button></div></div>
<div class="card"><h2>الرد</h2><pre id="out">…</pre></div>
</div>
<script>
const TOKEN="__TOKEN__"; let PIN="";
function hdr(){return {'Content-Type':'application/json','X-Rody-Pin':PIN,'X-Rody-Token':TOKEN}}
async function call(method,params){
  const res=await fetch('/api/command?t='+encodeURIComponent(TOKEN),{method:'POST',headers:hdr(),body:JSON.stringify({method,params,pin:PIN})});
  if(res.status===401){document.getElementById('out').textContent='الرقم غلط أو الاتصال مش مصرح.';return null}
  return res.json();
}
function unlock(){PIN=document.getElementById('pin').value.trim(); if(PIN.length!==6){document.getElementById('gateMsg').textContent='6 أرقام بالظبط';return}
  call('status',{}).then(()=>{document.getElementById('gate').style.display='none';document.getElementById('app').style.display='block'})}
function quick(text){call('reflex.run',{text}).then(r=>show(r))}
function cmd(method,params){call(method,params).then(r=>show(r))}
function sendChat(){const text=document.getElementById('text').value.trim(); if(!text)return; call('chat.send',{text,role:'fast_voice'}).then(r=>show(r))}
function show(r){document.getElementById('out').textContent=JSON.stringify(r,null,1)}
</script></body></html>"""


def _handler_class(app: RemoteApp):
    class Handler(BaseHTTPRequestHandler):
        server_version = "RodyRemote/0.1"

        def log_message(self, *args) -> None:  # keep the console clean
            return

        def _send(self, status: int, body: bytes, content_type: str = "text/html; charset=utf-8") -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _unauthorized(self) -> None:
            self._send(401, b'{"ok":false,"error":"unauthorized"}', "application/json")

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)
            token = (query.get("t") or [None])[0] or self.headers.get("X-Rody-Token")  # type: ignore[list-item]
            if parsed.path == "/":
                if not app.token_ok(token):
                    self._unauthorized()
                    return
                self._send(200, app.mobile_html().encode("utf-8"))
                return
            if parsed.path == "/api/info":
                pin = self.headers.get("X-Rody-Pin")
                if not app.authorize(token, pin):
                    self._unauthorized()
                    return
                self._send(200, json.dumps({"ok": True, "running": app._server is not None}).encode(), "application/json")
                return
            self._send(404, b"not found")

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/api/command":
                self._send(404, b"not found")
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length > 64_000:
                self._send(413, b"too large")
                return
            try:
                payload = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                self._send(400, b"bad json")
                return
            token = self.headers.get("X-Rody-Token") or parse_qs(parsed.query).get("t", [None])[0]
            pin = self.headers.get("X-Rody-Pin") or payload.get("pin")
            if not app.authorize(token, pin):
                self._unauthorized()
                return
            method = str(payload.get("method", ""))
            if not method or method not in {
                "status", "reflex.run", "chat.send", "power.set", "power.wake",
                "listening.set", "listening.snooze", "agent.abort", "agent.steer",
                "memory.search", "cron.list",
            }:
                self._send(403, b'{"ok":false,"error":"method not allowed"}', "application/json")
                return
            result = app.dispatch(method, dict(payload.get("params") or {}))
            self._send(200, json.dumps(result, ensure_ascii=False, default=str).encode("utf-8"), "application/json")

    return Handler


__all__ = ["RemoteApp", "lan_ip"]
