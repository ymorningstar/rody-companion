"""Engine A ↔ Engine B wire protocol.

The Python mirror of `engine/src/protocol.rs`. Both sides are tested against
`examples/protocol_fixtures.json`; if this file drifts from the Rust types, one
of the two suites fails.
"""

from __future__ import annotations

import hmac
import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

from .errors import AuthError, ProtocolError

PROTOCOL_VERSION = 1

ORB_STATES = frozenset({"dormant", "listening", "thinking", "speaking", "acting", "nudge"})
RISKS = frozenset({"green", "yellow", "red"})
STEP_STATUSES = frozenset({"pending", "running", "done", "skipped", "failed", "yielded"})
SPEECH_PHASES = frozenset({"start", "chunk", "end", "interrupted"})
TTS_TIERS = frozenset({"cloning", "streaming", "online"})
POWER_STATES = frozenset({"active", "hibernate", "full_pause"})
COUNCIL_PHASES = frozenset({"start", "turn", "interrupted", "end"})
SCRIPT_STATUSES = frozenset({"queued", "running", "done", "failed", "killed", "timeout"})
ANNOTATION_SHAPES = frozenset({"arrow", "circle", "underline", "box", "freehand", "callout"})

MESSAGE_TYPES = frozenset(
    {
        "hello",
        "hello.ack",
        "event.orb",
        "event.transcript",
        "event.speech",
        "event.step",
        "event.spotlight",
        "event.proactive",
        "event.observation",
        "event.yield",
        "event.power",
        "event.council",
        "event.script",
        "event.skill",
        "event.memory",
        "event.annotate",
        "event.shell_exec",
        "request",
        "result",
        "error",
        "ping",
    }
)

EVENT_TYPES = frozenset(t for t in MESSAGE_TYPES if t.startswith("event."))

#: Close codes agreed with the shell.
CLOSE_UNAUTHORIZED = 4401
CLOSE_MALFORMED = 4400


def now_ms() -> int:
    return int(time.time() * 1000)


@dataclass(slots=True)
class Envelope:
    """One bus message. `type` and `payload` are the stable contract."""

    msg_type: str
    payload: dict[str, Any]
    v: int = PROTOCOL_VERSION
    id: str | None = None
    ts: int = field(default_factory=now_ms)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"v": self.v}
        if self.id is not None:
            data["id"] = self.id
        data["ts"] = self.ts
        data["type"] = self.msg_type
        data["payload"] = self.payload
        return data

    def encode(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def from_dict(cls, data: Any) -> Envelope:
        if not isinstance(data, dict):
            raise ProtocolError("envelope must be a JSON object")
        version = data.get("v")
        if version != PROTOCOL_VERSION:
            raise ProtocolError(f"unsupported protocol version {version!r}")
        msg_type = data.get("type")
        if msg_type not in MESSAGE_TYPES:
            raise ProtocolError(f"unknown message type {msg_type!r}")
        payload = data.get("payload", {})
        if not isinstance(payload, dict):
            raise ProtocolError("payload must be an object")
        ts = data.get("ts")
        if not isinstance(ts, int):
            raise ProtocolError("ts must be an integer (ms since epoch)")
        msg_id = data.get("id")
        if msg_id is not None and not isinstance(msg_id, str):
            raise ProtocolError("id must be a string when present")
        env = cls(msg_type=msg_type, payload=payload, v=version, id=msg_id, ts=ts)
        env.validate()
        return env

    @classmethod
    def from_json(cls, raw: str | bytes) -> Envelope:
        try:
            data = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise ProtocolError(f"invalid JSON: {exc}") from exc
        return cls.from_dict(data)

    def validate(self) -> None:
        """Reject a message whose payload contradicts the contract."""
        p = self.payload
        t = self.msg_type
        if t == "event.orb":
            if p.get("state") not in ORB_STATES:
                raise ProtocolError(f"bad orb state {p.get('state')!r}")
        elif t == "event.step":
            if p.get("risk") not in RISKS:
                raise ProtocolError(f"bad step risk {p.get('risk')!r}")
            if p.get("status") not in STEP_STATUSES:
                raise ProtocolError(f"bad step status {p.get('status')!r}")
        elif t == "event.speech":
            if p.get("phase") not in SPEECH_PHASES:
                raise ProtocolError(f"bad speech phase {p.get('phase')!r}")
            tier = p.get("tier")
            if tier is not None and tier not in TTS_TIERS:
                raise ProtocolError(f"bad tts tier {tier!r}")
        elif t == "event.power":
            if p.get("state") not in POWER_STATES:
                raise ProtocolError(f"bad power state {p.get('state')!r}")
        elif t == "event.council":
            if p.get("phase") not in COUNCIL_PHASES:
                raise ProtocolError(f"bad council phase {p.get('phase')!r}")
            if not isinstance(p.get("personas"), list):
                raise ProtocolError("council personas must be a list")
        elif t == "event.yield":
            if p.get("reason") not in {"mouse_movement", "key_stroke"}:
                raise ProtocolError(f"bad yield reason {p.get('reason')!r}")
        elif t == "event.script":
            if p.get("status") not in SCRIPT_STATUSES:
                raise ProtocolError(f"bad script status {p.get('status')!r}")
        elif t == "event.annotate" or t == "event.annotate":
            annotations = p.get("annotations")
            if not isinstance(annotations, list):
                raise ProtocolError("annotations must be a list")
            for item in annotations:
                if not isinstance(item, dict) or item.get("shape") not in ANNOTATION_SHAPES:
                    raise ProtocolError(f"bad annotation {item!r}")
        elif t == "hello":
            if p.get("protocol") != PROTOCOL_VERSION:
                raise ProtocolError("hello protocol mismatch")
        elif t == "request":
            if not isinstance(p.get("method"), str) or not p["method"]:
                raise ProtocolError("request needs a method")
        elif t == "result" and "ok" not in p:
            raise ProtocolError("result needs ok")

    @property
    def kind(self) -> str:
        return self.msg_type


# ── builders ─────────────────────────────────────────────────────────────────


def orb(state: str, note: str | None = None) -> Envelope:
    payload: dict[str, Any] = {"state": state}
    if note:
        payload["note"] = note
    return Envelope("event.orb", payload)


def transcript(text: str, lang: str = "", final: bool = False, confidence: float = 0.0) -> Envelope:
    return Envelope(
        "event.transcript",
        {"text": text, "lang": lang, "final": final, "confidence": confidence},
    )


def speech(
    phase: str,
    text: str = "",
    lang: str = "",
    tier: str | None = None,
    chunk_index: int = 0,
    persona: str | None = None,
) -> Envelope:
    payload: dict[str, Any] = {
        "phase": phase,
        "text": text,
        "lang": lang,
        "chunk_index": chunk_index,
    }
    if tier:
        payload["tier"] = tier
    if persona:
        payload["persona"] = persona
    return Envelope("event.speech", payload)


def step(
    run_id: str,
    index: int,
    total: int,
    action: str,
    risk: str,
    status: str,
    rationale: str = "",
    mark: int | None = None,
    error: str | None = None,
    extra: dict[str, Any] | None = None,
) -> Envelope:
    payload: dict[str, Any] = {
        "run_id": run_id,
        "index": index,
        "total": total,
        "action": action,
        "rationale": rationale,
        "risk": risk,
        "status": status,
    }
    if mark is not None:
        payload["mark"] = mark
    if error is not None:
        payload["error"] = error
    if extra:
        payload.update(extra)
    return Envelope("event.step", payload)


def spotlight(
    marks: list[dict[str, Any]],
    ttl_ms: int = 4000,
    frame_seq: int = 0,
    origin: tuple[float, float] | None = None,
) -> Envelope:
    payload: dict[str, Any] = {"marks": marks, "ttl_ms": ttl_ms, "frame_seq": frame_seq}
    if origin is not None:
        payload["origin"] = [origin[0], origin[1]]
    return Envelope("event.spotlight", payload)


def proactive(
    nudge_id: str, title: str, body: str = "", source: str = "", confidence: float = 0.0
) -> Envelope:
    return Envelope(
        "event.proactive",
        {
            "nudge_id": nudge_id,
            "title": title,
            "body": body,
            "source": source,
            "confidence": confidence,
        },
    )


def card(
    kind: str,
    title: str,
    body: str = "",
    *,
    risk: str | None = None,
    actions: list[dict[str, str]] | None = None,
    card_id: str | None = None,
) -> Envelope:
    """A HUD card of any kind (handoff, ghost, voice, observation, error)."""
    payload: dict[str, Any] = {
        "nudge_id": card_id or f"card-{secrets.token_hex(4)}",
        "kind": kind,
        "title": title,
        "body": body,
        "source": kind,
        "confidence": 1.0,
    }
    if risk:
        payload["risk"] = risk
    if actions:
        payload["actions"] = actions
    return Envelope("event.proactive", payload)


def observation(
    summary: str,
    changed: bool,
    distance: int,
    error_fingerprint: str | None = None,
    captured: bool = False,
) -> Envelope:
    payload: dict[str, Any] = {
        "summary": summary,
        "changed": changed,
        "distance": distance,
        "captured": captured,
    }
    if error_fingerprint:
        payload["error_fingerprint"] = error_fingerprint
    return Envelope("event.observation", payload)


def yield_event(run_id: str, reason: str, displacement_px: float, at_ms: int | None = None) -> Envelope:
    return Envelope(
        "event.yield",
        {
            "run_id": run_id,
            "reason": reason,
            "displacement_px": displacement_px,
            "at_ms": now_ms() if at_ms is None else at_ms,
        },
    )


def power(state: str, by: str = "") -> Envelope:
    return Envelope("event.power", {"state": state, "by": by})


def council(
    council_id: str,
    topic: str,
    personas: list[str],
    phase: str,
    speaker: str | None = None,
    text: str | None = None,
) -> Envelope:
    payload: dict[str, Any] = {
        "council_id": council_id,
        "topic": topic,
        "personas": personas,
        "phase": phase,
    }
    if speaker:
        payload["speaker"] = speaker
    if text:
        payload["text"] = text
    return Envelope("event.council", payload)


def script(
    run_id: str,
    name: str,
    lang: str,
    status: str,
    exit_code: int | None = None,
    lines: list[str] | None = None,
) -> Envelope:
    payload: dict[str, Any] = {
        "run_id": run_id,
        "name": name,
        "lang": lang,
        "status": status,
        "lines": lines or [],
    }
    if exit_code is not None:
        payload["exit_code"] = exit_code
    return Envelope("event.script", payload)


def skill(slug: str, name: str, status: str, path: str = "", steps: int = 0) -> Envelope:
    return Envelope(
        "event.skill",
        {"slug": slug, "name": name, "status": status, "path": path, "steps": steps},
    )


def memory(op: str, count: int = 0, text: str = "") -> Envelope:
    return Envelope("event.memory", {"op": op, "count": count, "text": text})


def annotate(annotations: list[dict[str, Any]], *, clear: bool = False, sticky: bool = False, ttl_ms: int | None = 6000, color: str = "#38e1ff") -> Envelope:
    """Screen whiteboard batch. Every primitive is normalized/physical pixels."""
    prepared = []
    for item in annotations:
        if not isinstance(item, dict):
            continue
        shape = item.get("shape", "")
        if shape not in ANNOTATION_SHAPES:
            raise ProtocolError(f"unknown annotation shape {shape!r}")
        entry = {"shape": shape, "color": item.get("color", color),
                 "animate_draw_ms": int(item.get("animate_draw_ms", 450))}
        ttl = item.get("ttl_ms", ttl_ms)
        if ttl is not None:
            entry["ttl_ms"] = int(ttl)
        for key in ("from", "to", "center", "rect", "pos", "points"):
            if key in item:
                entry[key] = item[key]
        if "r" in item:
            entry["r"] = float(item["r"])
        if "text" in item:
            entry["text"] = str(item["text"])
        if "step_num" in item:
            entry["step_num"] = int(item["step_num"])
        prepared.append(entry)
    if not prepared and not clear:
        raise ProtocolError("annotate needs at least one shape or clear=true")
    return Envelope("event.annotate", {"annotations": prepared, "clear": clear, "sticky": sticky})


def shell_exec(command: str, args: dict[str, Any] | None = None) -> Envelope:
    """Ask the native shell to perform a tagged Win32 action."""
    if not command:
        raise ProtocolError("shell_exec needs a command")
    return Envelope("event.shell_exec", {"command": command, "args": args or {}})


def request(method: str, params: dict[str, Any] | None = None, id: str | None = None) -> Envelope:
    return Envelope("request", {"method": method, "params": params or {}}, id=id)


def result(payload: dict[str, Any] | None = None, id: str | None = None, ok: bool = True) -> Envelope:
    return Envelope("result", {"ok": ok, "payload": payload or {}}, id=id)


def error(code: int, message: str, id: str | None = None) -> Envelope:
    return Envelope("error", {"code": code, "message": message}, id=id)


class BusAuth:
    """Bearer check for the localhost bus.

    The token is per-launch and compared in constant time. An empty configured
    token means "generate one at boot" — never "accept everyone".
    """

    def __init__(self, token: str | None = None) -> None:
        self.token = token or secrets.token_urlsafe(32)

    def verify(self, presented: str | None) -> bool:
        if not isinstance(presented, str) or not presented:
            return False
        return hmac.compare_digest(presented, self.token)

    def require(self, presented: str | None) -> None:
        if not self.verify(presented):
            raise AuthError("bad bus token")
