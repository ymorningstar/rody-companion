# Rody — Architecture Specification (v2)

> **رودي** · a spaceship-HUD desktop companion for Windows that listens, sees, speaks Egyptian Arabic + English, and drives the desktop under your finger — at conversation latency, under your hand, and with a hard privacy floor.
>
> This document is the contract the code is held to. Every subsystem named here maps to a module in this repository; every invariant marked **MUST** is asserted by a test.

---

## 1. Product thesis

A desktop assistant is useful only when it is *always there*, *never in the way*, and *fast enough to feel like a call, not a form*. Rody is built around five rules:

1. **Ambient, not modal.** Rody lives as a transparent click-through overlay. The 60 px reactor orb is the only interactive pixel until a HUD card sprouts. A full Command Center window exists, but is optional and hides cleanly.
2. **Call-like latency.** First audio must arrive in **< 800 ms** end-to-end, and reflexive OS commands must execute in **< 50 ms** without touching any model.
3. **Offline-first, cloud-optional.** Wake-word, VAD, STT, TTS, memory, screen awareness and capture run locally. Cloud LLMs are a *bring-your-own-key* upgrade.
4. **The human always wins.** Any physical mouse movement or untagged keystroke freezes automation in **< 15 ms**. Any step can be paused, steered, or aborted from keyboard, orb, or voice.
5. **Privacy is a floor, not a setting.** Banking, password managers, private browsing, and secrets files are blindfolded instantly in both processes. "Forget" hard-deletes everywhere. Incognito turns are never written.

## 2. Two-process topology

```
┌──────────────────────────────┐        ┌────────────────────────────────────┐
│  Engine A — Rody Shell       │        │  Engine B — Rody Daemon            │
│  Tauri v2 · Rust · React 19  │        │  Python 3.14 (asyncio)             │
│                              │        │                                    │
│  transparent overlay + orb   │  WS    │  reflex router ── VAD ── STT       │
│  6-state FSM + spotlight     │◄──────►│  dual brain (fast/deep)            │
│  HUD cards + Command Center  │ 127.0.0.1:7431│  streaming TTS queue          │
│  hotkey router · hibernate   │        │  AI gateway (64 providers)         │
│  SendInput (tagged)          │        │  computer-use FSM · risk · yield   │
│  human-presence detector     │        │  observer · memory · personas      │
│  DXGI + pHash change gate    │        │  council · sandbox · skills        │
│  frame/audio rings           │        │  MCP · cron · Telegram bridge      │
└──────────────────────────────┘        └────────────────────────────────────┘
```

**Why two processes.** Rust owns latency (hotkeys, compositing, input injection, capture). Python owns models (Whisper, ONNX, HTTP providers, SQLite). The seam is a localhost WebSocket with a per-launch bearer token. A page that discovers the port cannot join.

### 2.1 Wire protocol

JSON envelopes. Both directions use the same shape:

```json
{ "v": 1, "id": "…", "ts": 1765900000000, "type": "event.orb", "payload": { } }
```

- `id` pairs `request`/`result`; events omit it.
- Connections begin `hello` → `hello.ack` (`{"token_ok": true, "protocol": 1}`). Bad token closes with `4401`, malformed handshake `4400`.
- Binary frames carry the audio ring (PCM16LE 16 kHz mono) and the frame ring (JPEG).
- Contract fixtures live in `examples/protocol_fixtures.json`; **Rust and Python tests parse the same file**, so the sides cannot drift.
- v1 is frozen at first public release; additions before that are documented in the changelog at the bottom of this file.

Message types: `hello`, `hello.ack`, `event.orb`, `event.transcript`, `event.speech`, `event.step`, `event.spotlight`, `event.proactive`, `event.observation`, `event.yield`, `event.power`, `event.council`, `event.script`, `event.skill`, `event.memory`, `request`, `result`, `error`, `ping`.

### 2.2 Orb state machine

Six states exactly:

| state | trigger | visual |
|---|---|---|
| `dormant` | boot, hibernate, mute, idle > 90 s | slow breathing cyan arc |
| `listening` | push-to-talk, wake-word, auto-yield handoff | live FFT waveform ring |
| `thinking` | request sent, first token pending | orbital telemetry rings |
| `speaking` | TTS chunk playing | harmonic voice-pulse aura |
| `acting` | automation step executing | amber reticle + step pill |
| `nudge` | proactive engine fires | comet ripple, 8 s decay |

Edges: `dormant→listening|nudge`, `listening→thinking`, `thinking→speaking|acting|dormant`, `speaking→listening|dormant`, `acting→speaking|listening|dormant`, `nudge→listening|dormant`, plus self-loops. Illegal transitions are rejected in Rust and logged. Hibernate is a *power state* (§4.7), not an orb state; the HUD renders the dormant orb as a small sleeping dot while hibernating.

## 3. Engine A — Rust / Tauri shell

### 3.1 Overlay window

- Frameless, always-on-top, transparent, per-monitor fullscreen. `WS_EX_TRANSPARENT` is applied and lifted only over live hit regions.
- Hit regions are computed in Rust from orb geometry + open card rects (physical px, DPI-aware) and applied via `WM_NCHITTEST` → `HTCLIENT`/`HTTRANSPARENT`. The renderer never decides click-through.
- Hotkeys via `RegisterHotKey`: `Ctrl+Shift+Space` (push-to-talk), `Ctrl+Shift+X` (abort), `Ctrl+Shift+M` (mute/full pause), `Ctrl+Shift+K` (command bar), **`Ctrl+Alt+R` (hardware wake from hibernate — the only way out)**. `Esc` is observed by a low-level keyboard hook only while automation runs.

### 3.2 Synthetic input tagging & physical auto-yield

- **All** synthetic mouse and keyboard events are sent through `SendInput` with `dwExtraInfo = RODY_SYNTHETIC_TAG` (a fixed 64-bit value). A keystroke or click without that tag is, by definition, human.
- The shell runs a `WH_MOUSE_LL` hook and compares each event against the tag. While `automation == running`, the `HumanPresenceDetector` requires **either** ≥ 24 px of consecutive physical mouse displacement **or** any untagged key-down (modifier keys ignored). Detection **MUST** freeze the executor in < 15 ms: the executor loop checks `yield_requested` between every event batch and before each step; the orb moves `acting → listening`, the run state is `PAUSED_YIELD`, and a compact HUD card sprouts offering *Resume*, *Steer*, *Abort*.
- Voice line on yield: *"لاحظت إنك حركت الماوس — في مشكلة ولا تحب تعدّل خطوة؟"* The detector is reset after 750 ms of human silence.

### 3.3 Input injection

`SendInput` with `KEYEVENTF_UNICODE` (Arabic and English into any layout), 64-unit batches that never split a surrogate pair (§`typing`), named VKs for chords. Synthetic events carry the tag from §3.2.

### 3.4 Capture & continuous awareness

- `FrameSource` trait: DXGI desktop duplication for release, `PrintWindow` fallback per window.
- Frames are JPEG-q45-80 (adaptive), long edge ≤ 1568 px, stamped with monitor origin so spotlight coordinates survive resolution changes.
- **pHash change gate:** every 1–3 s (configurable) the shell computes a 64-bit difference hash of the downscaled monitor image. Frames are uploaded to the daemon **only** when the Hamming distance from the last uploaded hash exceeds `threshold` (default 6), when the daemon explicitly requests a frame (user question / planned step / error watch), or never while hibernating/blindfolded. The gate is pure integer math and lives in `engine/src/capture.rs`.

## 4. Engine B — Python daemon

### 4.1 Voice — the call-like cascade

Latency budget, measured at each seam (the daemon records spans and exposes them via `rody doctor` and the Command Center telemetry feed):

| stage | budget | implementation |
|---|---|---|
| reflex router | **< 50 ms** | deterministic intent matcher, no model call |
| VAD end-of-turn | 300–450 ms | Silero VAD when available, energy gate otherwise |
| STT final | ~200–350 ms | `faster-whisper` small/large-v3-turbo, CUDA INT8 on RTX 4050 |
| first LLM token | ~150–400 ms | `fast_voice` role (Groq / Cerebras / Gemini Flash / small Ollama) |
| first sentence | immediate | token stream → sentence chunker (≤ 100 chars at `. ! ? ؟ ،`) |
| first audio | ~60 ms after first sentence | streaming TTS tier |
| **total to first audio** | **< 800 ms** | asserted by the pipeline's `LatencyLedger` on recorded spans |

- **Reflex router (zero-LLM).** Arabic/English patterns for immediate OS commands: open/launch apps (*"افتح..."*, *"open …"*), volume (*"وطي الصوت"*, *"على الآخر"*), stop (*"استنى"*, *"stop"*), screenshot (*"اعمل سكرين شوت"*), hibernate (*"وضع السبات"*), full pause, mute, wake status. A match executes through the action bus without any network call and returns a spoken confirmation.
- **Concurrent cascade.** The pipeline is an `asyncio` graph: audio frames flow into VAD continuously; on end-of-turn the STT task starts; the LLM request streams tokens; a sentence chunker pushes each finished sentence into the TTS queue while the next sentence is still generating. Sentence 1 speaks while sentence 2 is composed.
- **Dual-speed brain.** `fast_voice` handles spoken conversation; `deep_worker` (a stronger model, background task) handles planning, code, and long research without blocking speech. The gateway supports both as first-class roles (§4.2).
- **Barge-in.** Any interrupt event (voice word, orb click, hotkey) drains the TTS queue and stops the sink within one 20 ms frame; the LLM stream is cancelled.

### 4.2 AI gateway

- Catalog of **64** providers as declarative records (endpoint, auth style, credential env, locality, dialect). `rody providers` and the Command Center list it.
- Per-role routing (`fast_voice`, `deep_worker`, `chat`, `vision`, `planner`, `summariser`, `council`) with fallback chains; each attempt wrapped in a circuit breaker (5 failures / 60 s → open 120 s, half-open probe).
- `429`/`5xx`/timeout classified retryable vs terminal; retryable hops to the next model with jittered backoff.
- Budget guard: daily token + request ceilings persisted per day; exceeding raises `BudgetExhausted` instead of silently spending.
- Keys live in an AES-256-GCM vault keyed by a master secret from Windows Credential Manager (`rody/master`; PBKDF2-SHA256, 600k iterations, per-record nonce). Plaintext keys never touch disk or logs; the redaction firewall scrubs `sk-…`, `ghp_…`, `AKIA…`, bearer tokens, private-key blocks and every registered vault value from outbound payloads and log lines.

### 4.3 Computer-use with physical auto-yield

- Perception = UIAutomation tree + Set-of-Mark annotated screenshot: numbered badges over interactive control rects, ≤ 60 marks, IoU ≥ 0.6 dedupe.
- Actions: `click(mark)`, `type(text)`, `key(chord)`, `scroll`, `focus(window)`, `open(app)`, `wait`, `finish`. Every action carries a rationale shown in the step strip.
- FSM: `IDLE → PLANNING → STEP → PAUSED_STEER | PAUSED_YIELD → … → DONE|ABORTED`. Steering injects a user message into the planner context without losing step history. Yield preserves the run and offers resume.
- Risk gate: `Green` (read-only/navigation), `Yellow` (typing, submission — HUD confirmation unless "trust yellow"), `Red` (deletion, payment, credentials, registry, shell). Red always confirms; it cannot be disabled. Red actions remain impossible under hibernation.
- Privacy blindfold halts capture when a banking/password/incognito/`.env` window is focused; the window title/process classifier is shared with Rust via `examples/privacy_cases.json`.

### 4.4 Memory, twin and forgetting

- SQLite + FTS5 for episodic notes, 384-dim vectors for semantic recall (ONNX MiniLM when available, deterministic hashed-trigram embedding otherwise — both real vector spaces).
- **Continuous extractor.** An async pass after each turn (and after each automation run) extracts durable facts — preferences, stack, goals, habits, phrasing — via cheap rules plus an optional `deep_worker` call, then writes them to SQLite, `USER_TWIN.json` and a human-readable `USER_MEMORY.md`. Secret-bearing lines are skipped by the redactor before any write.
- **Instant forget.** Voice (*"انسى الكلام ده"*, *"احذف آخر حاجة"*, *"بلاش تفتكر الحاجة دي"*) and HUD buttons (`Forget Last`, `Delete Entry`, `Incognito Turn`) hard-delete rows from SQLite, the vector index and the Markdown mirror. `Incognito Turn` suppresses writes for the rest of the conversation until toggled off.

### 4.5 Proactive engine, observer and cron

- **Continuous observer** (§3.4) feeds a local `ScreenObserver` that computes change, error-signature persistence (same normalised error ≥ 90 s), and focus-shift/idle signals. **No LLM call happens until a local threshold is crossed**, then a `vision` or `chat` role evaluates a single compact prompt.
- A nudge fires only when: heuristic threshold crossed, budget allows, Do-Not-Disturb off, not hibernating, and cooldown (≥ 10 min) elapsed. Nudges log to the history ledger even if dismissed.
- Natural-language schedules (*"كل يوم الساعة 9 الصبح…"*, *"every monday at 10 pm"*) parse into cron entries with APScheduler semantics, persisted locally, and continue during hibernation.

### 4.6 MCP

A stdio JSON-RPC MCP client (initialize → tools/list → tools/call) with servers declared in `mcp_servers.json`. Connectors: filesystem (root-scoped), web search/crawl, GitHub via `gh`, email (IMAP/SMTP), calendar (ICS). Every result passes the redaction firewall before reaching an LLM.

### 4.7 Power states — hibernate vs full pause

| capability | ACTIVE | HIBERNATE | FULL_PAUSE |
|---|---|---|---|
| microphone / wake-word | on | **off** | **off** |
| screen capture / observer | on | **off** | **off** |
| proactive popups & speech | on | **off** | **off** |
| automation | on | **off** (new runs refused) | **off** |
| cron schedules | on | **on** (silent) | **off** |
| MCP tasks | on | **on** (silent) | **off** |
| background sandbox scripts | on | **on** (silent) | **off** |

- `HIBERNATE` ("وضع السبات") is entered by voice, hotkey (`Ctrl+Shift+M`), orb menu, or tray. The orb shrinks to a sleeping dot. It can be exited **only** by the hardware hotkey `Ctrl+Alt+R` or the tray toggle — never by room speech, since the microphone is off.
- `FULL_PAUSE` ("إيقاف مؤقت كامل") halts everything including schedules and sandboxes; it is exited by the same hotkey or the orb.
- Forbidden transitions raise `PowerStateError`; the state is persisted so a crash restores it.

### 4.8 Command Center & sandboxed background scripts

- The Tauri app opens two windows: the transparent overlay and a **Command Center** (main window) that shows the live mind stream, telemetry spans, active plan and step strip, screen observations, memory writes, script runs, history, personas, and schedules. Hiding it never disturbs the orb.
- **History ledger** (SQLite): every task, nudge, script run, cron output, and council session, searchable.
- **Sandbox runner** (`daemon/rody/sandbox.py`): Rody may author, lint (syntax check) and execute Python / PowerShell / Node scripts **inside a workspace jail** with timeout, output caps, stripped environment, no network by default (Windows Firewall rule optional; the runner refuses `shell=True` escapes), live stdout/stderr streaming, `[Kill]` and `[Promote to Skill]`. Scripts run silently during hibernation.

### 4.9 Personas & the audible council

- `PERSONAS.json` defines unlimited personas: `id`, `name`, `gender`, `voice` (tier config: cloning reference clip / sherpa voice / edge speaker+pitch), `dialect_style`, `personality_prompt`, `role_specialty`, `color`.
- Shipped personas: **Rody** (witty Egyptian co-pilot), **Ahmed** (calm security/architecture reviewer), **Nour** (creative strategist). Users create more in the Persona Studio.
- **Council mode:** selected personas answer in parallel (one `council`-role call each, isolated contexts), then speak **sequentially** through the TTS queue — each with its own voice — while colour-coded bubbles accumulate in the HUD. A `council.topic` steers the debate; voice barge-in interrupts the current speaker and routes the user's remark into the next round. The orchestrator enforces turn order, per-persona token budget, and a hard stop.

### 4.10 Skill forge (self-improving distillation)

- When a multi-step run succeeds and is novel, the forge distils it into a `Skill`: `SKILL.md` (goal, preconditions, steps, risks, examples), `workflow.yaml` (typed steps), and a generated deterministic Python script for supported action types (click-by-name, type, key, wait). The script is syntax-checked and dry-run against the recorded UIA snapshot before being saved; failures demote the skill to "draft".
- Future matching requests execute the deterministic workflow in one step, falling back to the planner on mismatch. Skills live in `<data>/skills/<slug>/`, are exportable, and can be imported from OpenClaw/Hermes-style `SKILL.md`.
- `MEMORY.md` import/export maps to the memory store with provenance flags.

### 4.11 Remote bridge (optional)

An optional Telegram bridge long-polls with an AES-256-GCM-encrypted payload envelope and a per-device shared key. Allowed commands: `status`, `scripts`, `kill <id>`, `cron list`, `cron run <id>`, `logs <id>`, `hibernate`, `wake` (refused), `approve <id>`. Inbound messages are redacted before logging and rate-limited; unknown chats are rejected. The bridge ships disabled.

## 5. Non-goals (explicit)

- No CAPTCHA solving, anti-bot evasion, or hidden capture of authentication/UAC surfaces. On such screens Rody pauses and hands control back.
- No cloud audio streaming while idle.
- No telemetry. Nothing leaves the machine except the LLM request you configured and the bridge you enabled.

## 6. Testing contract

| layer | runner | what is proven |
|---|---|---|
| Rust engine | `cargo test` | orb FSM, hit geometry, hotkeys incl. wake, tagged input, presence detector, typing, pHash gate, protocol codec |
| Python | `pytest` | gateway routing/breaker/budget, vault tamper, redaction, segmenter, latency ledger, reflex router, state machine + yield, risk gate, blindfold parity, power matrix, memory + forget + extractor, cron parser, observer thresholds, MCP stdio, sandbox jail, personas/council, skill forge, bridge, bus auth + e2e |
| React | `vitest` | orb states, cards, step strip, power menu, council bubbles, command center views, persona studio |
| Types | `tsc --noEmit` | wire types match `protocol.ts` |

GPU/browser/microphone paths are marked `@pytest.mark.hardware` and skipped unless `RODY_HARDWARE=1`.

## 8. Windows 11 / RTX 4050 reliability hardening

### 8.1 Acoustic echo guard (self-hearing)
Rody must never interrupt itself. `daemon/rody/audio_aec.py` tracks the TTS playback window (start/end timestamps and an output RMS envelope; WASAPI loopback energy is used as a reference when `sounddevice` can open it) and exposes `may_barge_in(now, input_rms, input_kind)`:

- **headphones mode:** barge-in threshold is the normal energy gate.
- **speakers mode:** during playback plus 250 ms of tail, the threshold rises to `playback_rms * echo_margin + floor` (margin default 1.6) and plain ambient barge-in is disabled — an explicit wake-word or a strong near-field spike is required.
- The guard never blocks the hardware abort hotkey. Timestamps and RMS are injected in tests, so the echo logic is deterministic.

### 8.2 VRAM governor (6 GB RTX 4050 / 16 GB RAM)
Profiles: `rtx-6gb-balanced` (default: faster-whisper `small` INT8, lazy TTS, GPU idle unload after 60 s), `cpu-gaming-lite` (CPU-only sherpa-onnx, smallest Whisper), `high-vram` (large-v3 turbo + cloning TTS warm). The governor publishes live VRAM/RAM samples, forces CPU/Tier-2 fallback instead of crashing on `CUDA out of memory`, and the HUD shows the active profile. Decisions are pure functions of sampled state; the sampler is an adapter.

### 8.3 Multi-monitor DPI v2 and focus-safe overlay
`engine/src/geometry.rs` gains the full transform chain (unit-tested):

- virtual-desktop physical pixels **↔** per-monitor DPI CSS logical pixels (125 % and 150 %), including **negative coordinates** for monitors left/above the primary;
- physical pixels **↔** Win32 `SendInput` absolute `0..65535` space across the virtual desktop.

The overlay window is `PerMonitorV2` DPI-aware and carries `WS_EX_NOACTIVATE`; clicking the orb or a HUD card does not steal focus. Only an explicit HUD text box may take focus, and the shell restores `last_target_hwnd` before typing.

### 8.4 Ghost rehearsal & privacy-gated clipboard
- **Ghost mode** (default on for Yellow/Red steps): the spotlight draws the bracket, pointer trajectory and the exact text that would be typed; nothing is dispatched until the user confirms with `Enter`, a click on the card, or *"نفّذ"*. The FSM state is `GHOST_REVIEW`.
- **Clipboard / active-selection reader** is a daemon tool that returns the selection **only** when the blindfold is clear; content passes the redaction firewall before it can reach an LLM or a log.

### 8.5 Diagnostics and micro-cues
`rody doctor --json` reports CUDA/VRAM headroom, audio devices, DPI scale, Whisper/TTS/UIA runtimes and configured BYOK keys with actionable fixes. Short (< 40 ms) synthesized telemetry cues fire for state changes; the cue scheduler mutes them under HIBERNATE, DND and Snooze.

## 9. Listening modes

The microphone has three explicit modes, switchable by voice, HUD and tray:

| mode | mic | transcription | proactive |
|---|---|---|---|
| `ambient` | on | every complete utterance | relevance-gated |
| `wake_word` | on | only after "Rody"/"رودي" or hotkey | direct answers only |
| `hibernate` | off | none | off (crons keep running) |

In `ambient`, a **Relevance & Tact Gate** runs locally (fast rules, optionally one cheap `fast_voice` call) over the utterance and screen state. It intervenes only for a question, frustration, a brainstorm or an actionable goal, and only when confidence is high; it suppresses itself during active calls (Zoom/Teams/Meet/Discord audio sessions), media playback, DND and **Snooze** (`"اسكت لمدة ساعة"` → persisted `proactive_muted_until`; direct wake-word answers still work).

## 10. Resourceful generalist solver & long-horizon orchestrator

`daemon/rody/orchestrator.py` is a first-principles planner, not a recipe book. Given any goal it evaluates, in order: existing vetted tools/extensions/CLIs (searchable, recommendable), UIA + browser collaboration, or autonomous multi-file composition inside the sandbox — asking clarifying questions when the goal is under-specified. Long tasks checkpoint to `STATE.json` after every step so a crash resumes exactly; each checkpoint records goal, plan, completed steps, artifacts and open questions.

## 11. Adaptive co-evolution

`USER_TWIN.json` and SQLite carry `likes[]`, `dislikes[]`, `pet_peeves[]`, `communication_style`, `shared_milestones[]`, `goals[]`. A tactfulness loop slowly mirrors vocabulary and the Arabic/English mix, a **Zero-Annoyance Backoff** raises the nudge threshold whenever nudges are dismissed or snoozed, and `"بلاش تفتكر ده"` hard-purges the matching rows from SQLite, vectors and Markdown in the same turn.

## 12. Night-shift gifts and safe self-evolution (opt-in)

- **Night-Shift Explorer:** during configured idle hours Rody reads only allowlisted paths — `.env`, cookies, passwords and banking are blindfolded structurally — and writes **gift builds** into `~/.rody/gifts/<date>/` (HTML dashboards, small utilities, research notes, `.patch` previews). It never mutates live user files; gifts await `[Accept Gift]`, which applies them with a backup.
- **Self-evolution** (`"ضيف لنفسك ميزة كذا"`): Rody proposes a plugin under `SKILLS/` or a `self-evo/<slug>` branch, runs the full gate (`pytest`, `cargo test`, `tsc --noEmit`), auto-rolls back on failure and applies only on green.

## 13. Configuration, onboarding and autostart

- A validated `RODY_CONFIG.json` (schema-checked, defaults merged) backs every visual, audio, persona, listening, privacy and automation setting. `update_rody_setting` is the single tool/endpoint for live changes from UI or voice (*"كبر الكورة"*, *"خلي الثيم أغمق"*, *"خليك بالاسم بس"*).
- **First-run wizard (< 3 min, 4 steps):** language & audio-mode calibration → 64-provider BYOK test → hardware/VRAM profile from `rody doctor` → privacy blindfold, night-shift opt-in and autostart.
- Autostart writes `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\RodyCompanion` (user scope only). The boot greeting is composed from `(time_of_day, unresolved_tasks, ready_gifts, cron_items, USER_TWIN)`.

## 13.5 Screen whiteboard (two-way annotations)

`event.annotate` carries primitives in physical/DPI-normalised coordinates:
`arrow` (from→to), `circle` (center+r), `underline`, `box`, `freehand`
(points[]) and `callout` (pos+text+optional step number), each with a colour,
an `animate_draw_ms` draw-in duration and a `ttl_ms` or sticky flag. The HUD
renders them as animated SVG strokes with glowing arrowheads and frosted
callouts, still click-through and never focus-stealing.

Draw-to-ask (`Ctrl+Shift+D` or the pencil button) turns the overlay into a
transparent canvas: the user circles whatever is puzzling them, the stroke is
normalised, and `vision.region` builds the crop prompt for the vision role.
`annotate_screen` exposes the same whiteboard to the agent, so explanations can
point at the exact control while speaking.

## 14. Changelog

- **v4 (shipped):** animated screen whiteboard (`event.annotate`) with draw-to-ask, one-shot and delayed schedules with a live tick loop, single-exe supervisor with system tray and in-app runtime setup, human-first onboarding/control language, speech-synced drawing tags, safe form mapping, aspect-correct vision framing, LAN mobile remote with fail-closed auth, and `event.shell_exec` for native actions.
- **v3 (this revision, scope locked):** Windows/RTX-4050 hardening (echo guard, VRAM governor, multi-monitor DPI + no-activate overlay, ghost rehearsal, gated clipboard, doctor + micro-cues), three listening modes with ambient tact gate and snooze, first-principles orchestrator with state checkpoints, co-evolution with zero-annoyance backoff, opt-in night-shift gifts and gated self-evolution, validated live config with a 3-minute onboarding wizard and user-scope autostart. No further subsystems will be added.
- **v2: eight upgrades — call-like latency cascade with zero-LLM reflex router and dual-speed brain; tagged synthetic input with < 15 ms physical auto-yield; continuous pHash-gated screen awareness; distinct hibernate vs full-pause power states; Command Center with sandboxed scripts and history ledger; multi-persona audible council; continuous memory extraction with instant forget/incognito; skill forge, OpenClaw/Hermes interop and optional encrypted Telegram bridge.
- **v1:** two-process topology, wire protocol, six-state orb, voice/AI/computer-use/memory/MCP contracts.
