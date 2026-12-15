# Rody · رودي

**A spaceship-HUD companion for Windows that listens, sees, speaks Egyptian Arabic + English, and drives the desktop under your hand — at conversation latency, with a hard privacy floor.**

[![License: MIT](https://img.shields.io/badge/License-MIT-7ef2a8)](LICENSE)
[![CI](https://github.com/ymorningstar/rody-companion/actions/workflows/ci.yml/badge.svg)](https://github.com/ymorningstar/rody-companion/actions/workflows/ci.yml)
[![Local-First](https://img.shields.io/badge/Local--First-offline--capable-38e1ff)](#privacy-is-a-floor)
[![Windows 11](https://img.shields.io/badge/Windows-11-38e1ff)](https://www.microsoft.com/windows)
[![Rust 1.88+](https://img.shields.io/badge/Rust-1.88%2B-ffb45c)](engine/)

![Live Demo](docs/demo.gif)

*The recording above is the real React HUD talking to the real Python daemon: push-to-talk, a ghost-rehearsed booking run with spotlight brackets, live screen whiteboard annotations, the human auto-yield prompt, a proactive nudge from the local engine, hibernate/wake, the Command Center and the first-run wizard.*

---

## What it is

Rody is **not** another chat window. It is two cooperating processes on your machine:

- a **transparent, click-through overlay** with a living reactor orb, sprouting HUD cards, an on-screen highlighter and a two-way chalkboard layer;
- a **local daemon** that owns speech, vision, memory, schedules and computer-use planning.

Only the orb and open cards accept clicks. The rest of your desktop stays exactly as it was. When a human hand moves the physical mouse during automation, Rody freezes in under 15 ms and asks what you want to do — it never fights you for the wheel.

```mermaid
flowchart LR
    subgraph A["Engine A · Rody shell (Tauri v2 / Rust / React 19)"]
        O[Transparent overlay + orb]
        H[Hotkeys · presence hooks]
        T[Tagged SendInput typing]
        C[GDI capture + dHash]
        CC[Command Center + wizard]
    end
    subgraph B["Engine B · Rody daemon (Python 3.14)"]
        V[VAD · STT · TTS router]
        G[Provider gateway · vault]
        M[SQLite memory · twin]
        F[Computer-use FSM · ghost]
        S[Cron · proactive · sandbox]
        R[Mobile remote · QR]
    end
    A -- "authenticated localhost WebSocket" --> B
    B -- "event.orb · step · annotate · shell_exec" --> A
    B --> RL[(SQLite)]
    B --> OS[(Local models)]
```

### The pieces you will actually notice

| | |
|---|---|
| **Living orb** | Six states — dormant, listening, thinking, speaking, acting, nudge — approved by a closed state machine, never painted by the renderer. |
| **Whiteboard** | Rody draws arrows, circles, underlines and numbered callouts over your real screen while it explains, animated stroke-by-stroke. |
| **Draw-to-Ask** | `Ctrl+Shift+D` turns the overlay into a pencil. Circle anything; the crop prompt goes to the vision role. |
| **Eyes that can point** | UIAutomation tree + numbered Set-of-Mark badges, capped and deduplicated, so a click targets a real control. |
| **A council** | Rody, Ahmed and Nour debate in parallel, then speak in turn with distinct voices; you can interrupt by voice. |
| **Memory you can edit** | Facts go to SQLite (FTS5 + vectors), `USER_TWIN.json` and `USER_MEMORY.md`. "انسى الكلام ده" hard-deletes from all three. |
| **A quiet worker** | Schedules ("فكرني بعد نص ساعة", "كل يوم 9 الصبح") run in the background, stay silent in hibernate, and queue their alerts for wake. |

---

## Install

### 1 · The one-click way (Windows 11)

1. Build the installer (`npm run tauri build` in `app/`) or use a release artifact.
2. Run the NSIS `Rody_0.1.0_x64-setup.exe` (2.0 MiB) or the MSI `Rody_0.1.0_x64_en-US.msi` (3.0 MiB). Double-click the app: no terminal, no ports, no tokens.
3. The shell mints a private bus token in memory, starts the daemon hidden with `CREATE_NO_WINDOW`, watches it, and stops it when Rody quits.
4. The four-step welcome wizard appears: language and voice, mind connection, local component setup (one click, progress bar), privacy and style.
5. If Python audio/vision components are missing, the wizard installs them into `%LOCALAPPDATA%\Rody\venv` — still without a terminal.

The tray icon gives you *Open*, *Sleep*, *Settings* and *Quit nicely*.

### 2 · Developer setup (from a git clone)

```powershell
git clone https://github.com/ymorningstar/rody-companion.git
cd rody-companion
```

```powershell
cd daemon
uv venv --python 3.14 .venv
uv pip install --python .venv\Scripts\python.exe -e .
```

```powershell
.venv\Scripts\python.exe -m rody doctor
$env:RODY_BUS_TOKEN="pick-a-long-random-string"
.venv\Scripts\python.exe -m rody serve
```

```powershell
cd ..\app
npm install
npm run dev            # HUD at http://localhost:5173/?window=overlay
```

For the native shell:

```powershell
cd src-tauri
cargo run              # or: npm run tauri build
```

Set `VITE_RODY_TOKEN` to the same value as `RODY_BUS_TOKEN` when running the browser HUD against a developer daemon.

### Optional capability packs

Everything degrades cleanly; install only what your machine can run.

```powershell
# local ears (Whisper) + online neural voice + audio devices
uv pip install --python .venv\Scripts\python.exe -e ".[voice]"

# screen reading / UIA
uv pip install --python .venv\Scripts\python.exe -e ".[vision]"

# same-voice cloning with a 5 s reference clip (RTX 4050 or better)
uv pip install --python .venv\Scripts\python.exe -e ".[tts-cloning]"
```

`rody doctor` (or the wizard's *فحص ذكي تلقائي*) tells you exactly what is present and what is missing, with a one-line fix each.

---

## Everyday use

### Talk, type, draw

| Shortcut | What it does |
|---|---|
| `Ctrl+Alt+X` | Talk / push-to-talk (hold or toggle, your choice) |
| `Ctrl+Alt+D` | Voice dictation into the focused field |
| `Ctrl+Shift+D` | Draw-to-Ask whiteboard |
| `Ctrl+Shift+X` / `Esc` | Instant abort of everything |
| `Ctrl+Alt+R` | Wake from hibernate (the only way out) |
| `Ctrl+Shift+M` | Sleep / mute |
| `Ctrl+Shift+K` | Command bar |

Arabic and English type through `KEYEVENTF_UNICODE`, so a laptop keyboard layout cannot corrupt either script. Every synthetic event carries a `dwExtraInfo` tag; any untagged mouse movement or key press while Rody acts is a human taking over.

### Three listening moods

- **بالاسم بس** — wake word `"رودي" / "Rody"`, plus a six-second follow-up window so you do not repeat the name each turn.
- **يسمعك دايماً (ambient)** — complete utterances are transcribed; a local tact gate intervenes only for questions, frustration or actionable goals — and never during calls, media, DND or a snooze.
- **السبات (hibernate)** — microphone, capture and nudges off; cron, MCP and background scripts keep running silently until `Ctrl+Alt+R`.

### Computer use without surprises

1. Ask in your own words. Rody plans with numbered marks.
2. **Ghost rehearsal** (`agent.rehearse`) shows every bracket, the exact text and the risk level before anything is dispatched. Red steps are never auto-approved.
3. Move your mouse mid-run — automation freezes, a card sprouts, and you can *Resume*, *Steer* or *Abort*.
4. The blindfold halts capture instantly on banking, password managers, private browsing and `.env` files; both processes classify from the same shared corpus.

### Schedules and reminders

Spoken or typed:

- *"فكرني بعد نص ساعة أشرب مية"* → a one-shot task, persisted, fires once and stops.
- *"كل يوم الساعة 9 الصبح قولي صباح الخير"* → a daily task.
- *"every monday at 10 pm"* → weekly.

A real asyncio tick loop checks due tasks every couple of seconds, executes `script:` tasks through the sandbox and `say:` tasks through the proactive emitter, records history, and queues alerts during hibernate. The Command Center lists everything with **تشغيل الآن** and **حذف**.

### The crew and the council

`PERSONAS.json` defines unlimited personas, each with a per-tier voice. The shipped trio:

- **Rody** — fast, warm Egyptian co-pilot.
- **Ahmed** — calm security and architecture reviewer.
- **Nour** — creative strategist.

`council.run` lets them answer in parallel and speak sequentially in their own voices; a voice barge-in stops the current speaker and routes your remark into the next round.

### Memory, forgetting and incognito

`memory.add`, `memory.search`, `memory.forget_last`, `memory.purge`, `memory.incognito` — plus the same operations from voice. The extractor writes durable facts after each turn, skipping secret-bearing lines; **Incognito Turn** suppresses writes entirely. The Markdown mirror is regenerated after every change, so nothing lingers in a file you cannot see.

### Mobile remote

The `الموبايل` card starts a LAN HTTP companion: scan the SVG QR, enter the 6-digit PIN, then talk or type from the phone, toggle hibernate, switch listening mode, or abort a run. Every path fails closed — a missing or wrong token/PIN returns `401`, and the command allowlist refuses everything else.

### Sandbox, MCP and gifts

- `scripts.run` executes Python / PowerShell / Node inside a per-run workspace with a stripped environment, output cap, timeout and kill switch.
- The MCP client speaks stdio JSON-RPC (`initialize → tools/list → tools/call`), and every tool output passes the redaction firewall.
- Opt-in **Night Explorer** reads allowlisted folders only and writes gifts to `gifts/<date>/`; accepting a gift copies with a `.bak` backup. Nothing live is mutated unattended.

---

## CLI

```powershell
rody doctor --json          # hardware + configuration report
rody providers              # all 64 endpoints
rody routes --check         # role chains and availability
rody memory search "coffee"
rody memory forget --match القهوة
rody twin show
rody cron add standup "كل يوم 9 الصبح" "say:standup thirty seconds"
rody cron list
rody vault set provider:groq        # reads the secret from stdin if omitted
rody personas list
rody config set theme amber
rody autostart status
rody skills list
rody history --kind script
rody power set hibernate
```

`--json` is global and machine-readable for every command that returns structure.

---

## Configuration

Settings live in `%LOCALAPPDATA%\Rody\RODY_CONFIG.json`, validated and editable from the Command Center or by voice (`"كبر الكورة"`, `"خلي الثيم أغمق"`, `"خليك بالاسم بس"`).

| Area | Values |
|---|---|
| `listening_mode` | `wake_word`, `ambient`, `hibernate` |
| `tts_tier` | `auto`, `cloning`, `streaming`, `online` |
| `humor_dial` | `0.0` – `1.0`, clamps playful/excited and forces serious under stress |
| `blindfold_mode` | `strict`, `relaxed` |
| `ghost_mode` | preview before dispatch |
| `night_shift` | opt-in morning gifts |
| `trust_yellow` | auto-accept non-destructive edits (Red is still confirmed) |

Environment variables (see [`.env.example`](.env.example)) cover the daemon port/token, role routes (`RODY_ROUTE_FAST_VOICE`, `RODY_ROUTE_DEEP_WORKER`, …), daily request/token budgets and the `RODY_MASTER_KEY` override for the credential vault.

### Providers

64 endpoints are declared as facts — OpenAI-compatible, Anthropic and local dialects; bearer, `x-api-key`, `api-key`, GCP and keyless. Routing supports per-role fallback chains, a circuit breaker (5 failures / 60 s → open 120 s), `429/5xx` hopping with jitter, and a persisted daily budget. Keys live in an AES-256-GCM vault whose master secret comes from Windows Credential Manager; plaintext keys never touch disk or logs. Provider metadata is data only — no vendor SDK is bundled.

Free and local first: **Pollinations** needs no key, **Ollama / LM Studio / llama.cpp** run locally. Everything else is bring-your-own-key.

---

## Measured, not claimed

Captured while building this repository on Windows 11 (RTX 4050 Laptop, 16 GB RAM):

| What | Result |
|---|---|
| Rust engine | **86 tests** — orb FSM, hit geometry, DPI/absolute transforms, hotkeys, presence detector, surrogate-safe typing, dHash gate, 21-message protocol |
| Python daemon | **155 tests** — vault tampering, redaction, routing/breaker/budget, segmenter, VAD, echo guard, emotion router, whiteboard/marks, blindfold parity, FSM/risk, memory/forget/incognito, cron (including one-shot), MCP stdio, sandbox, council, orchestrator, remote fail-closed, live WebSocket auth + abort concurrency |
| React HUD | **18 vitest cases** plus `tsc --noEmit` |
| Static gates | `ruff` clean, `mypy` clean on 70 modules |
| Demo | `docs/demo.gif`, **2.3 MB**, 24 real Playwright frames |
| Protocol corpus | 21 message types, parsed by both Rust and Python from the same fixture file |

### Honest limitations

- **Audio and vision need optional packs.** Whisper, Silero, cloning TTS and UIA are real adapters, but they require the extras and a desktop session. CI runs without a microphone, GPU or WebView2.
- **Live mouse control is partially wired.** Typing is injected through tagged `SendInput`; `mouse_click` is emitted by the executor but the shell rejects it until the native mouse command lands — the run reports the failure instead of pretending.
- **The installer ships the native shell, not the Python sources yet.** A verified local build produced `app/src-tauri/target/release/bundle/nsis/Rody_0.1.0_x64-setup.exe` (2.02 MiB) and `.../msi/Rody_0.1.0_x64_en-US.msi` (3.00 MiB); release compilation needs ~4 GB of headroom (one job was used here). The single-exe supervisor expects the `daemon/` tree next to it (or `RODY_DAEMON_DIR`), so a redistributable installer must add the engine as a bundled resource — the code path exists, the packaging step is the remaining gap and is stated plainly rather than shipped half-working.
- **Tunnels are yours to choose.** The mobile remote serves LAN over HTTP; putting it on the internet requires your own Cloudflare/Tailscale tunnel and is deliberately not automated here.
- **The 800 ms first-audio budget is a design contract**, measured by the ledger on hardware where the voice stack is installed. It is not verified in this environment.
- Unattended automation remains a sharp tool: ghost mode, the Red gate and the physical auto-yield are the defaults for a reason.

---

## Privacy is a floor

- Banking, password managers, private browsing and secrets files are blindfolded **in both processes**, from the same `examples/privacy_cases.json`.
- The clipboard and draw-to-ask captures are gated by that blindfold and scrubbed by the redaction firewall.
- Screenshot frames live in memory; the frame ring is bounded and never uploaded unless the change gate or an explicit request says so.
- "Forget" is a hard delete across SQLite, the vector index and the Markdown mirror.
- No telemetry. The only outbound traffic is the provider call you configured (and the mobile/bridge features you enable).
- Red actions (delete, payment, credentials, registry, shell) always require explicit confirmation and are impossible in hibernate.

## Troubleshooting

| Symptom | Fix |
|---|---|
| HUD says *الدمون مش شغال* | Start `python -m rody serve` (dev) or relaunch `Rody.exe` (packaged). Check `%LOCALAPPDATA%\Rody\logs\daemon.log`. |
| No voice, text works | Install the `voice` extra; run **فحص ذكي**; confirm the mic in Windows Sound settings. |
| `401` on the bus | The shell token and daemon token differ. Relaunch the shell so it mints/passes a matching token. |
| Provider fails | `rody routes --check`, then add a key or switch to Pollinations/Ollama. |
| Automation pauses immediately | That is the human-presence detector: a physical mouse/key took over. Resume or steer. |
| Mobile page `401` | Scan a fresh QR; the token rotates, and the 6-digit PIN is required for commands. |

## License

MIT © Youssif Abdelfattah — see [LICENSE](LICENSE).
