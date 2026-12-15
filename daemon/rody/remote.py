"""Mobile remote companion and authenticated webhooks over LAN.

A phone scans the QR, opens a touch-first page and must enter the 6-digit PIN
before any command runs. Every HTTP path fails closed with 401 when the
high-entropy token or the PIN is missing or wrong; there is no unauthenticated
read of status, memory or the screen. The page ships English by default with a
full Arabic translation and switches with `ui_language`.

`/api/webhook/<name>` is a separate, HMAC-token-protected trigger for external
tools (GitHub Actions, shortcuts) to wake a named Rody workflow. It never
reuses the PIN path and never accepts unregistered workflow names.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import secrets
import socket
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from .i18n import normalize_ui_language, translate

try:
    import segno
except ImportError:  # surfaced with an actionable message, never silently
    segno = None  # type: ignore[assignment]

log = logging.getLogger(__name__)

CommandHandler = Callable[[str, dict], object]
WebhookHandler = Callable[[dict[str, Any]], Any]

ALLOWED_METHODS = frozenset(
    {
        "status", "reflex.run", "chat.send", "power.set", "power.wake",
        "listening.set", "listening.snooze", "agent.start", "agent.confirm",
        "agent.steer", "agent.abort", "agent.resume", "agent.hand_back",
        "memory.search", "cron.list", "cron.add", "cron.remove", "cron.run",
    }
)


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
    def __init__(
        self,
        command_handler: CommandHandler | None = None,
        *,
        port: int = 0,
        host: str = "0.0.0.0",
        language: str = "en",
    ) -> None:
        self.token = secrets.token_urlsafe(24)
        self.webhook_token = secrets.token_urlsafe(24)
        self.pin = f"{secrets.randbelow(1_000_000):06d}"
        self.command_handler = command_handler
        self.language = normalize_ui_language(language)
        self.port = port
        self.host = host
        self.webhooks: dict[str, WebhookHandler] = {}
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.loop: asyncio.AbstractEventLoop | None = None

    # ── auth ──────────────────────────────────────────────────────────────
    def token_ok(self, token: str | None) -> bool:
        return bool(token) and hmac.compare_digest(str(token), self.token)

    def authorize(self, token: str | None, pin: str | None) -> bool:
        return self.token_ok(token) and bool(pin) and hmac.compare_digest(str(pin), self.pin)

    def webhook_ok(self, token: str | None) -> bool:
        return bool(token) and hmac.compare_digest(str(token), self.webhook_token)

    def webhook_signature(self, body: bytes) -> str:
        return hmac.new(self.webhook_token.encode(), body, hashlib.sha256).hexdigest()

    def webhook_signature_ok(self, body: bytes, signature: str | None) -> bool:
        return bool(signature) and hmac.compare_digest(str(signature), self.webhook_signature(body))

    def register_webhook(self, name: str, handler: WebhookHandler) -> None:
        if not name or not name.replace("-", "").replace("_", "").isalnum():
            raise ValueError("webhook names are slugs: letters, digits, - and _")
        self.webhooks[name] = handler

    def set_language(self, language: str) -> str:
        self.language = normalize_ui_language(language)
        return self.language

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
            "language": self.language,
            "webhooks": sorted(self.webhooks),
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

    def run_webhook(self, name: str, payload: dict[str, Any]) -> dict[str, object]:
        handler = self.webhooks.get(name)
        if handler is None:
            return {"ok": False, "error": "unknown workflow"}
        result = handler(payload)
        if asyncio.iscoroutine(result):
            if self.loop is not None and self.loop.is_running():
                future = asyncio.run_coroutine_threadsafe(result, self.loop)
                return {"ok": True, "result": future.result(timeout=30)}
            return {"ok": True, "result": asyncio.run(result)}
        return {"ok": True, "result": result}

    def mobile_html(self, language: str | None = None) -> str:
        return _mobile_html(self, normalize_ui_language(language or self.language))


def _mobile_html(app: RemoteApp, language: str) -> str:
    t = lambda key, **params: translate(language, key, **params)  # noqa: E731
    rtl = language == "ar"
    labels = {
        "TITLE": t("remote.title"),
        "SUBTITLE": t("remote.subtitle"),
        "GATE": t("remote.gate"),
        "OPEN": t("remote.open"),
        "INVALID_PIN": t("remote.invalid_pin"),
        "WRONG_PIN": t("remote.wrong_pin"),
        "ASK": t("remote.ask"),
        "PLACEHOLDER": t("remote.placeholder"),
        "SEND": t("remote.send"),
        "EXPLAIN": t("remote.explain_screen"),
        "SLEEP": t("remote.sleep"),
        "STOP": t("remote.stop"),
        "STATUS": t("remote.status"),
        "WAKE": t("remote.wake"),
        "AMBIENT": t("remote.always_listen"),
        "NAME_ONLY": t("remote.name_only"),
        "REPLY": t("remote.reply"),
        "TASKS": t("remote.tasks"),
        "GOAL": t("remote.goal_placeholder"),
        "START_TASK": t("remote.start_task"),
        "APPROVE": t("remote.approve"),
        "STEER": t("remote.steer"),
        "ABORT": t("remote.abort"),
        "SCHEDULES": t("remote.schedules"),
        "RUN": t("remote.run"),
        "REMOVE": t("remote.remove"),
        "NO_SCHEDULES": t("remote.no_schedules"),
        "DONE": t("remote.done"),
        "ERROR": t("remote.error", error=""),
    }
    html = _MOBILE_TEMPLATE
    for key, value in labels.items():
        html = html.replace(f"__{key}__", _escape_js(value))
    html = html.replace("__TOKEN__", app.token)
    html = html.replace("__DIR__", "rtl" if rtl else "ltr")
    html = html.replace("__LANG__", language)
    return html


def _escape_js(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)[1:-1]


_MOBILE_TEMPLATE = """<!doctype html>
<html lang="__LANG__" dir="__DIR__"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>__TITLE__</title>
<style>
:root{--bg:#04070f;--line:#16283d;--ink:#d8ecff;--muted:#7c94ad;--cyan:#38e1ff;--violet:#c084fc;--danger:#ff7a90;--mint:#7ef2a8}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(900px 600px at 80% -10%,#0e2236,#04070f 60%);color:var(--ink);font-family:system-ui,"Segoe UI",Tahoma,sans-serif;padding:18px;min-height:100vh}
h1{font-size:20px;letter-spacing:.18em;color:var(--cyan);margin:8px 0 2px}.sub{color:var(--muted);font-size:12px;margin-bottom:18px}
.card{background:#0a1524ee;border:1px solid var(--line);border-radius:16px;padding:14px;margin-bottom:12px}
.card h2{font-size:12px;color:var(--muted);margin:0 0 10px;letter-spacing:.1em}
.pin{display:flex;gap:8px}.pin input{flex:1;font-size:20px;letter-spacing:.4em;text-align:center;background:#08111d;border:1px solid var(--line);border-radius:10px;color:var(--ink);padding:10px}
button{font:inherit;background:#0d1a2b;border:1px solid var(--line);border-radius:10px;color:var(--ink);padding:10px 12px;margin:2px}
button.primary{border-color:var(--cyan);color:var(--cyan)}button.danger{border-color:#ff7a9055;color:var(--danger)}button.mint{border-color:var(--mint);color:var(--mint)}
.row{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
textarea,input[type=text]{width:100%;background:#08111d;border:1px solid var(--line);border-radius:10px;color:var(--ink);padding:10px;font:inherit}
pre{white-space:pre-wrap;font-size:13px;color:var(--ink);background:#060d17;border-radius:10px;padding:10px;min-height:40px}
.schedule{display:flex;justify-content:space-between;gap:8px;align-items:center;font-size:12px;border-top:1px solid var(--line);padding:8px 0}
.err{color:var(--danger);font-size:12px;min-height:16px}
</style></head><body>
<h1>RODY · __TITLE__</h1><div class="sub">__SUBTITLE__</div>
<div class="card" id="gate"><h2>__GATE__</h2>
<div class="pin"><input id="pin" inputmode="numeric" maxlength="6" placeholder="000000" aria-label="PIN"><button class="primary" id="unlockBtn">__OPEN__</button></div>
<div class="err" id="gateMsg"></div></div>
<div id="app" style="display:none">
<div class="card"><h2>__ASK__</h2><textarea id="text" rows="3" placeholder="__PLACEHOLDER__"></textarea>
<div class="row"><button class="primary" id="sendBtn">__SEND__</button><button data-quick="__EXPLAIN__">__EXPLAIN__</button><button data-quick="__SLEEP__">__SLEEP__</button><button class="danger" data-quick="__STOP__">__STOP__</button></div></div>
<div class="card"><h2>__TASKS__</h2><input type="text" id="goal" placeholder="__GOAL__">
<div class="row"><button class="primary" id="startTask">__START_TASK__</button><button class="mint" id="approve">__APPROVE__</button><button id="steer">__STEER__</button><button class="danger" id="abort">__ABORT__</button></div></div>
<div class="card"><h2>__STATUS__</h2><div class="row"><button id="wake">__WAKE__</button><button id="ambient">__AMBIENT__</button><button id="nameOnly">__NAME_ONLY__</button></div></div>
<div class="card"><h2>__SCHEDULES__</h2><div id="schedules" class="sub">__NO_SCHEDULES__</div></div>
<div class="card"><h2>__REPLY__</h2><pre id="out">…</pre></div>
</div>
<script>
const TOKEN="__TOKEN__"; let PIN="";
const L={invalid:"__INVALID_PIN__",wrong:"__WRONG_PIN__",done:"__DONE__",error:"__ERROR__"};
function hdr(){return {'Content-Type':'application/json','X-Rody-Pin':PIN,'X-Rody-Token':TOKEN}}
async function call(method,params){
  try{
    const res=await fetch('/api/command?t='+encodeURIComponent(TOKEN),{method:'POST',headers:hdr(),body:JSON.stringify({method,params:params||{},pin:PIN})});
    if(res.status===401){PIN="";return {ok:false,status:401,error:L.wrong}}
    return await res.json();
  }catch(e){return {ok:false,error:String(e)}}
}
function show(r){
  const el=document.getElementById('out');
  if(!r){el.textContent=L.wrong;return}
  if(r.ok===false){el.textContent=r.error?String(r.error):L.wrong;return}
  const v=r.result;
  if(v&&typeof v==='object'){el.textContent=String(v.text||v.speak||v.message||v.summary||JSON.stringify(v,null,1))}
  else{el.textContent=String(v==null?L.done:v)}
}
async function unlock(){
  const pin=document.getElementById('pin').value.trim();
  if(pin.length!==6){document.getElementById('gateMsg').textContent=L.invalid;return}
  PIN=pin;
  const r=await call('status',{});
  if(r&&r.ok===true){
    document.getElementById('gate').style.display='none';
    document.getElementById('app').style.display='block';
    show(r); void loadSchedules();
  }else{
    PIN="";document.getElementById('gateMsg').textContent=L.wrong;
  }
}
async function quick(text){show(await call('reflex.run',{text}))}
async function loadSchedules(){
  const r=await call('cron.list',{});
  const box=document.getElementById('schedules');
  const rows=(r&&r.ok&&r.result&&r.result.schedules)||[];
  if(!rows.length){box.textContent="__NO_SCHEDULES__";return}
  box.textContent="";
  for(const e of rows){
    const row=document.createElement('div');row.className='schedule';
    const label=document.createElement('span');label.textContent=e.name||e.id;
    const run=document.createElement('button');run.textContent="__RUN__";run.onclick=async()=>{show(await call('cron.run',{id:e.id}));loadSchedules()};
    const del=document.createElement('button');del.className='danger';del.textContent="__REMOVE__";del.onclick=async()=>{show(await call('cron.remove',{id:e.id}));loadSchedules()};
    row.append(label,run,del);box.append(row);
  }
}
document.getElementById('unlockBtn').onclick=unlock;
document.getElementById('pin').addEventListener('keydown',e=>{if(e.key==='Enter')unlock()});
document.getElementById('sendBtn').onclick=async()=>{const text=document.getElementById('text').value.trim();if(text){show(await call('chat.send',{text,role:'fast_voice'}))}};
document.querySelectorAll('[data-quick]').forEach(b=>b.onclick=()=>quick(b.dataset.quick));
document.getElementById('startTask').onclick=async()=>{const goal=document.getElementById('goal').value.trim();if(goal){show(await call('agent.start',{goal}))}};
document.getElementById('approve').onclick=async()=>show(await call('agent.confirm',{}));
document.getElementById('steer').onclick=async()=>{const text=prompt('')||'';if(text){show(await call('agent.steer',{text}))}};
document.getElementById('abort').onclick=async()=>show(await call('agent.abort',{reason:'remote'}));
document.getElementById('wake').onclick=async()=>show(await call('power.wake',{by:'tray'}));
document.getElementById('ambient').onclick=async()=>show(await call('listening.set',{mode:'ambient'}));
document.getElementById('nameOnly').onclick=async()=>show(await call('listening.set',{mode:'wake_word'}));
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
            if parsed.path.startswith("/api/webhook/"):
                self._webhook(parsed)
                return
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
            if not method or method not in ALLOWED_METHODS:
                self._send(403, b'{"ok":false,"error":"method not allowed"}', "application/json")
                return
            result = app.dispatch(method, dict(payload.get("params") or {}))
            self._send(200, json.dumps(result, ensure_ascii=False, default=str).encode("utf-8"), "application/json")

        def _webhook(self, parsed) -> None:
            name = parsed.path[len("/api/webhook/"):].strip("/")
            token = self.headers.get("X-Rody-Webhook") or parse_qs(parsed.query).get("token", [None])[0]
            length = int(self.headers.get("Content-Length") or 0)
            if length > 64_000:
                self._send(413, b"too large")
                return
            raw = self.rfile.read(length) if length else b""
            signature = self.headers.get("X-Rody-Signature")
            if not (app.webhook_ok(token) or app.webhook_signature_ok(raw, signature)):
                self._unauthorized()
                return
            try:
                payload = json.loads(raw or b"{}")
            except ValueError:
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            result = app.run_webhook(name, payload)
            status = 200 if result.get("ok") else 404
            self._send(status, json.dumps(result, ensure_ascii=False, default=str).encode("utf-8"), "application/json")

    return Handler


__all__ = ["RemoteApp", "lan_ip"]
