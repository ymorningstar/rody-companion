# Rody — Architecture Specification

> **رودي** · a spaceship-HUD desktop companion for Windows that listens, sees, speaks Egyptian Arabic + English, and drives the desktop under your finger.
>
> This document is the contract the code is held to. Every subsystem named here maps to a module in this repository; every invariant marked **MUST** is asserted by a test.

---

## 1. Product thesis

A desktop assistant is useful only when it is *always there* and *never in the way*. Rody is built around three product rules:

1. **Ambient, not modal.** Rody lives as a transparent click-through overlay. The desktop stays fully usable; the prototype reactor orb (60 px) is the only interactive pixel on the overlay until a HUD card sprouts.
2. **Offline-first, cloud-optional.** Wake-word, VAD, STT, TTS, memory and screenshot capture run locally. Cloud LLMs are a *bring-your-own-key* upgrade, never a hard dependency.
3. **Interruptible by design.** Any automation can be paused, steered, or aborted mid-step from the keyboard (`Esc`), the orb, or voice (`"استنى"`). Voice playback cuts at < 30 ms.

## 2. Two-process topology

```
┌──────────────────────────────┐        ┌────────────────────────────────────┐
│  Engine A — Rody Shell       │        │  Engine B — Rody Daemon            │
│  Tauri v2 · Rust · React 19  │        │  Python 3.14 (asyncio)             │
│                              │        │                                    │
│  transparent Win32 overlay   │  WS    │  wake-word + VAD ── STT ── TTS     │
│  orb FSM (6 states)          │◄──────►│  AI gateway (64 providers)        │
│  spotlight brackets          │ 127.0.0.1:7431                       │
│  HUD cards + step strip      │        │  computer-use FSM · risk gate      │
│  hotkey router (low-level)   │        │  memory · twin · proactive · cron  │
│  SendInput unicode typer     │        │  MCP client · secret firewall      │
│  frame ring / audio ring     │        │  AES-256-GCM credential vault      │
└──────────────────────────────┘        └────────────────────────────────────┘
```

**Why two processes.** Rust owns everything the OS treats as *latency*: hotkey delivery, overlay compositing, input injection, DXGI capture. Python owns everything the OS treats as *model*: Whisper, ONNX models, HTTP providers, SQLite. The seam is a localhost WebSocket with a per-launch bearer token — Engine B authenticates every frame; a browser page that discovers the port cannot join.

### 2.1 Wire protocol

JSON envelopes over one WebSocket. Both directions use the same shape:

```json
{ "v": 1, "id": "…", "type": "event.orb", "ts": 1765900000000, "payload": { } }
```

- `id` — monotonic-ish request id for `request`/`result` pairing; events omit it.
- Every connection starts with `hello` → `hello.ack` carrying `{"token_ok": true, "protocol": 1}`. The server closes with code `4401` on a bad token, `4400` on a malformed handshake.
- Binary frames are reserved for the audio ring (PCM16LE, 16 kHz, mono) and the frame ring (JPEG).

The canonical message table lives in `engine/src/protocol.rs` (serde-tagged enums) and `daemon/rody/bus.py` (dataclass mirrors). A Python test serialises every variant and a Rust test deserialises the same fixture, so the two sides cannot drift silently.

### 2.2 Orb state machine

Six states exactly:

| state | trigger | visual |
|---|---|---|
| `dormant` | boot, mute, idle > 90 s | slow breathing cyan arc |
| `listening` | push-to-talk held, or wake-word hit | live FFT waveform ring |
| `thinking` | request sent, first token pending | orbital telemetry rings |
| `speaking` | TTS chunk playing | harmonic voice-pulse aura |
| `acting` | automation step executing | amber trajectory reticle + step pill |
| `nudge` | proactive engine fires | comet ripple, 8 s decay |

Transitions are a closed graph validated in Rust: `dormant→listening`, `listening→thinking`, `thinking→speaking|acting|dormant`, `speaking→listening|dormant`, `acting→speaking|listening|dormant`, `nudge→listening|dormant`, plus self-loops. Anything else is rejected and logged — the HUD can never display an invented state.

## 3. Engine A — Rust / Tauri shell

### 3.1 Overlay window

- Frameless, always-on-top, transparent, per-monitor fullscreen; `WS_EX_TRANSPARENT` is applied and *lifted only* over live hit-test regions.
- Hit regions are computed in Rust from orb geometry + open card rects (physical pixels, DPI-aware) and applied with `WM_NCHITTEST → HTCLIENT` vs `HTTRANSPARENT`. The browser never decides click-through: a compromised renderer must not be able to capture clicks.
- Hotkeys use `RegisterHotKey` for the four global chords; `Esc` is additionally monitored by a low-level keyboard hook while automation is active so it aborts in < 20 ms without stealing focus.

### 3.2 Input injection

`SendInput` with `KEYEVENTF_UNICODE` for text (so Arabic and English type into *any* layout without corrupting modifiers), plus named virtual keys for chords. Typing is chunked at 64 UTF-16 code units; surrogate pairs are never split. Speed is configurable (`typing_cps`, default 40).

### 3.3 Capture

A `FrameSource` trait with a DXGI desktop-duplication implementation for the release build and an `EnumWindows`/`PrintWindow` fallback for single windows. Captures are JPEG-q70, downscaled so the long edge ≤ 1568 px (vision-model friendly), and stamped with monitor geometry so spotlight coordinates remain valid after a resolution change.

## 4. Engine B — Python daemon

### 4.1 Voice

- **VAD**: energy + zero-crossing gate in front of Silero VAD when `onnxruntime` is present; both expose the same `VoiceActivity` interface.
- **Wake-word**: `openWakeWord` when installed; otherwise an ONNX-free acoustic matcher over Whisper-decoded short windows (documented as the fallback path, with its latency measured in the benchmark section).
- **STT**: `faster-whisper` (`small` → `large-v3-turbo` auto-select by VRAM), CUDA FP16 with CPU INT8 fallback; a real call, never simulated.
- **TTS**: three tiers with deterministic selection — `cloning` (Chatterbox Multilingual / XTTS-v2 with a 5 s reference clip), `streaming` (Piper / Kokoro-82M via sherpa-onnx, < 60 ms first audio), `online` (edge-tts `ar-EG-ShakirNeural`). Each tier is a real adapter; availability is probed at boot. The Arabic/English segmenter normalises digits, dates, and code identifiers before synthesis and emits sentence chunks ≤ 140 chars for streaming.
- **Barge-in**: playback is an asyncio queue of PCM chunks; an interrupt event drains the queue and stops the sink within one 20 ms frame.

### 4.2 AI gateway

- Catalog of **64** providers as declarative records (endpoint, auth kind, credential env, locality, message dialect). `GET /providers` exposes it.
- Per-role routing (`chat`, `vision`, `planner`, `summariser`) with fallback chains; each attempt is wrapped in a circuit breaker (5 failures / 60 s → open 120 s, half-open probe).
- `429`/`5xx`/timeout classified into retryable vs terminal; retryable hops to the next model in the chain with jittered backoff.
- Budget guard: daily token + request ceilings, persisted; exceeding raises `BudgetExhausted` instead of silently spending.
- Keys live in an AES-256-GCM vault keyed by a master secret derived from the Windows Credential Manager entry `rody/master` (PBKDF2-SHA256, 600k iterations, per-record nonce). Plaintext keys never touch disk or logs; the redaction firewall scrubs `sk-…`, `ghp_…`, AWS keys, and the vault's own values from every outbound payload and log line.

### 4.3 Computer-use

- Perception = UIAutomation tree (via `uiautomation` / `comtypes`, Windows-only) **plus** a Set-of-Mark annotated screenshot: numbered badges drawn over candidate rects, capped at 60 marks, filtered to interactive control types, deduplicated by IoU.
- Action space: `click(mark)`, `type(text)`, `key(chord)`, `scroll`, `focus(window)`, `open(app)`, `wait`, `finish`. Every action carries a rationale string that is shown in the step strip.
- FSM: `IDLE → PLANNING → STEP → PAUSED_STEER → RESUME → … → DONE|ABORTED`. Steering injects a user message into the planner context without losing step history.
- Risk gate: `Green` (read-only, navigation), `Yellow` (typing, form submission — HUD confirmation card required unless "trust yellow" is set), `Red` (deletion, payment, credential fields, registry, shell). Red always confirms; the gate can never be disabled for Red.
- Privacy blindfold: a title/URL/process guard halts capture instantly when a banking, password-manager, incognito, or `.env` window is focused; the orb switches to `dormant` + a mute glyph. Screen-capture privacy is enforced in Engine B *and* re-checked in Engine A before a frame leaves the process.

### 4.4 Memory & twin

SQLite with FTS5 for episodic notes and a 384-dim vector column (cosine over ONNX MiniLM when available, deterministic hashed-trigram embedding as the offline fallback — both real vector spaces, no random scores). `USER_TWIN.json` is a plain, human-editable file (name, locale, tone, stack, goals, humour dial) mirrored from memory; the Memory Inspector can view, edit, pin, and delete every row.

### 4.5 Proactive engine & cron

Local heuristics — focus-shift duration, idle breaks, repeated identical error signatures, end-of-day summary window — evaluated *before* any LLM call; a nudge is emitted only when the heuristic threshold is crossed, the budget allows, Do-Not-Disturb is off, and a cooldown (≥ 10 min) has elapsed. Natural-language schedules ("كل يوم الساعة 9 الصبح…") are parsed by a real Arabic/English time parser into cron entries persisted with APScheduler semantics.

### 4.6 MCP

A stdio JSON-RPC MCP client (initialize → tools/list → tools/call) with servers declared in `mcp_servers.json`. Connectors ship for filesystem (root-scoped), web search/crawl, GitHub via `gh`, email via IMAP/SMTP, and calendar via ICS. Every connector routes results through the redaction firewall before they reach an LLM.

## 5. Non-goals (explicit)

- No CAPTCHA solving, anti-bot evasion, or hidden capture of authentication/UAC surfaces. On such screens Rody pauses and hands control back.
- No cloud audio streaming while idle.
- No telemetry. Nothing leaves the machine except the LLM request you configured.

## 6. Testing contract

| layer | runner | what is proven |
|---|---|---|
| Rust engine | `cargo test` | orb FSM graph, hit-test geometry, hotkey parsing, unicode typing plan, protocol codec |
| Python | `pytest` | gateway routing/breaker/budget, vault round-trip + tamper detection, redaction, segmenter, state machine, risk gate, blindfold, memory, cron parser, proactive thresholds, MCP client against a scripted stdio server, WS bus auth + e2e |
| React | `vitest` | orb state rendering, card layout, step strip controls, command bar focus, theme tokens |
| Types | `tsc --noEmit` | wire types match `protocol.ts` |

Integration paths that need a GPU/browser (Whisper, TTS cloning, Playwright audit) are marked `@pytest.mark.hardware` and skipped unless `RODY_HARDWARE=1`.
