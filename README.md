# Rody · رودي

**A local-first Windows companion that listens, sees, speaks English and Egyptian Arabic, and drives your desktop under your hand — with a hard privacy floor and an explicit “your turn” at every human-only gate.**

[![License: MIT](https://img.shields.io/badge/License-MIT-7ef2a8)](LICENSE)
[![CI](https://github.com/ymorningstar/rody-companion/actions/workflows/ci.yml/badge.svg)](https://github.com/ymorningstar/rody-companion/actions/workflows/ci.yml)
[![Release](https://img.shields.io/badge/Release-v0.1.2-38e1ff)](https://github.com/ymorningstar/rody-companion/releases)
[![Local-First](https://img.shields.io/badge/Local--First-offline--capable-7ef2a8)](#privacy-is-a-floor)
[![Windows 11](https://img.shields.io/badge/Windows-11-38e1ff)](https://www.microsoft.com/windows)
[![Rust 1.88+](https://img.shields.io/badge/Rust-1.88%2B-ffb45c)](engine/)

![Live Demo](docs/demo.gif)

*The recording above is the shipped React HUD talking to the shipped Python daemon: English chrome by default, push-to-talk, a ghost-rehearsed booking run with spotlight brackets, the whiteboard, human auto-yield and steering, the Quick Command bar (`Ctrl+Shift+K`), a proactive nudge, the human-only **Open Watch / Hand Back** gate, hibernate/wake, the Live Agent Workspace, Memory & Twin, the crew, the two language switches, and the first-run wizard.*

---

## What this actually is

Rody is two cooperating processes on one machine:

- **Engine A — the shell.** A transparent, no-activate, per-pixel click-through Tauri v2 window with a living orb, sprouting cards, a UIA spotlight and a two-way chalkboard. Rust owns everything Windows treats as latency: tagged `SendInput`, capture, hotkeys and the human-presence hooks.
- **Engine B — the daemon.** Python owns speech, vision gating, memory, schedules, providers, the sandbox, MCP, the agent loop and the long-horizon orchestrator.

They meet over an authenticated localhost WebSocket. Only the orb and open cards accept clicks. Mission Control is a separate, solid, centered `command` window: the overlay never navigates itself into it, tray **Open Rody / Settings**, the orb menu and handoff cards all call `show_command_center`. Closing Mission Control hides it to the tray, and the first launch opens it automatically so setup is never hidden behind the transparent window. When a physical hand touches the mouse or keyboard during automation, Rody freezes in under 15 ms and asks what you want — it never fights you for the wheel.

```mermaid
flowchart LR
    subgraph A["Engine A · Tauri v2 / Rust / React 19"]
        O[Overlay · orb · whiteboard]
        N[platform.rs · tagged Win32]
        C[GDI capture · PNG · dHash]
        H[Hotkeys · presence hooks]
        CC[Mission Control · Quick Command]
    end
    subgraph B["Engine B · Python 3.14"]
        V[VAD · STT · TTS router]
        G[Gateway · vault · budgets]
        M[SQLite memory · twin]
        L[AgentLoop · Orchestrator]
        E[Egress guard · sandbox · MCP]
        S[Cron · proactive · gifts]
        R[Mobile remote · webhooks]
    end
    A -- "authenticated localhost WebSocket" --> B
    B -- "orb · step · annotate · shell_exec" --> A
    B --> DB[(SQLite + user JSON)]
    B --> X[(Local models)]
    L --> N
    E --> NET[(Allowlisted network)]
```

### The pieces you feel

| | |
|---|---|
| **English first, Arabic equal** | `ui_language` (`en` default / `ar`) switches the overlay, Mission Control, wizard, tray, mobile page and `dir`/`rtl` live. `speech_language` (`en` default / `ar-EG` / `auto`) independently controls what Rody says and how personas write. |
| **A real computer-use loop** | Observe the active window + live UIAutomation Set-of-Mark → plan JSON → 3-tier risk gate → ghost rehearsal → tagged Win32 dispatch → verify the screen → continue to `finish()`. |
| **Capable Win32 actions** | `mouse_move`, `mouse_click` (left/right/double), `mouse_drag`, `mouse_scroll`, `press_hotkey`, `focus_window`, `open_app`, `get_active_window`, `capture_screen_region`, `capture_full_screen`, Unicode typing. |
| **Your turn, always** | Login, 2FA, CAPTCHA and passkeys pause into `PAUSED_HANDOFF`. Rody never solves or bypasses them: **Open Watch**, finish it yourself, **Hand Back to Rody**. |
| **A shadow browser** | Long web tasks can run in an isolated Playwright profile under `%LOCALAPPDATA%\Rody\browser_profiles\` — separate cookies, separate tabs, no hijacking your Chrome. |
| **A crew that owns steps** | The long-horizon orchestrator assigns plan steps across Rody, Ahmed and Nour with role attribution, and checkpoints `STATE.json` after every completed step. |
| **A whiteboard** | Arrows, circles, underlines, boxes, freehand and numbered callouts drawn over the real screen while Rody explains. `Ctrl+Shift+D` turns the overlay into a pencil for **Draw-to-Ask**. |
| **A Live Agent Workspace** | Streaming script output, interactive stdin, pause/steer/hand-back/kill, and an egress log of every domain a tool touched. |
| **All 64 providers, discoverable** | A searchable catalog (All / Free & Local / Connected), live model discovery for OpenAI-compatible, Anthropic, Gemini, Ollama and Pollinations, custom endpoint URLs, and curated fallbacks when an endpoint has no `/models`. |
| **Per-role fallback chains** | One smart chain or seven role-specific chains (`chat`, `fast_voice`, `deep_worker`, `vision`, `planner`, `summariser`, `council`) with ordered primary/fallback entries, live hot-reload and breaker reset — no restart. |
| **Memory you can edit** | Facts go to SQLite (FTS5 + vectors), `USER_TWIN.json` and `USER_MEMORY.md`. “Forget” is a hard delete everywhere; incognito writes nothing. |
| **Zero-terminal install** | A bundled `Rody.exe` mints a bus token, starts the daemon hidden, waits for one-click runtime setup on a clean machine, and never crash-loops before the venv exists. |

---

## Install

### Release artifacts (recommended)

Download from [Releases](https://github.com/ymorningstar/rody-companion/releases):

- `Rody_0.1.0_x64-setup.exe` — NSIS installer
- `Rody_0.1.0_x64_en-US.msi` — MSI
- `Rody-portable.exe` — the unsigned portable shell

Double-click and follow the four-step wizard. No terminal, no ports, no tokens to copy. The first run offers a one-click runtime setup that creates `%LOCALAPPDATA%\Rody\venv` and installs the daemon with `.[voice,vision]`, with live progress in the wizard.

> The binaries are unsigned. Windows SmartScreen may ask you to confirm the publisher; the source and workflows are in this repository.

### Developer setup

```powershell
git clone https://github.com/ymorningstar/rody-companion.git
cd rody-companion
```

```powershell
cd daemon
uv venv --python 3.14 .venv
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
```

```powershell
.venv\Scripts\python.exe -m rody doctor
$env:RODY_BUS_TOKEN="pick-a-long-random-string"
.venv\Scripts\python.exe -m rody serve
```

```powershell
cd ..\app
npm install
npm run dev            # http://localhost:5173/?window=overlay
```

```powershell
cd src-tauri
cargo run              # or, from app/: npm run tauri build
```

Set `VITE_RODY_TOKEN` and `VITE_RODY_WS` to match the daemon when running the browser HUD against a developer daemon.

### Optional packs

Everything degrades honestly; install only what the machine can run.

```powershell
uv pip install --python .venv\Scripts\python.exe -e ".[voice]"          # Whisper, edge-tts, sherpa, miniaudio
uv pip install --python .venv\Scripts\python.exe -e ".[vision]"         # UIAutomation + Pillow
uv pip install --python .venv\Scripts\python.exe -e ".[tts-cloning]"    # Chatterbox/XTTS reference voice
uv pip install --python .venv\Scripts\python.exe -e ".[web]"            # isolated Playwright browser
```

`rody doctor` (or the wizard’s device check) reports exactly what is present, what is missing and the one-line fix.

---

## Everyday use

### Keys

| Shortcut | Action |
|---|---|
| `Ctrl+Shift+Space` | Push-to-talk (configurable) |
| `Ctrl+Alt+Space` | Voice dictation into the focused field |
| `Ctrl+Shift+K` | Quick Command bar, anywhere |
| `Ctrl+Shift+D` | Draw-to-Ask whiteboard |
| `Ctrl+Shift+X` | Instant abort |
| `Ctrl+Alt+R` | Wake from hibernate (the only way out) |
| `Ctrl+Shift+M` | Sleep / mute |

Hotkeys are re-registered live from Settings (`hotkey_ptt`, `hotkey_abort`, `hotkey_wake`). Arabic and English type through `KEYEVENTF_UNICODE`, so a laptop layout cannot corrupt either script. Every synthetic event carries `dwExtraInfo = RODY_TAG`; any untagged input during a run is a human taking over.

### Three listening modes

- **Name only** — wake word “Rody” / “رودي”, with a short follow-up window.
- **Ambient** — complete utterances are transcribed; a local tact gate intervenes only for questions, frustration or actionable goals, never during calls, media, DND or snooze.
- **Hibernate** — mic, capture and nudges off; cron, MCP, sandbox and Telegram keep running silently until `Ctrl+Alt+R`.

### Computer use without surprises

1. Ask in your own words. Rody captures the active window and live UIA marks, then plans against those marks only — a hallucinated click is rejected before dispatch.
2. **Ghost rehearsal** draws every bracket, the exact text and the risk level first. Red steps always require confirmation; Yellow can be trusted explicitly.
3. Move your mouse mid-run — the presence hook freezes the loop and offers *continue*, *edit step* or *abort*.
4. On a login, 2FA, CAPTCHA or passkey prompt the run enters `PAUSED_HANDOFF`; the card offers **Open Watch** and **Hand Back to Rody**.
5. The blindfold halts capture on banking, password managers, private browsing and secret files; both processes classify from the same `examples/privacy_cases.json`.

### The long-horizon route

Goals that are not UI-shaped (build, refactor, research, files, multi-step dev work) go through the orchestrator instead of the screen loop. It plans across four avenues — an existing tool, UIA/browser, sandbox code, research — assigns each step to a crew member, and writes `STATE.json` after every checkpoint. A crash resumes at the next pending step. The same loop powers `/api/webhook/orchestrate` and the mobile **Start task** button.

### Schedules, gifts and the quiet worker

Spoken or typed schedules — *“remind me in half an hour”*, *“every day at 9 am”*, *“every monday at 10 pm”* — persist and fire during hibernate. `script:` tasks run in the sandbox, `say:` tasks go through the proactive emitter, and alerts queue for wake. With `night_shift` enabled, Rody reads allowlisted folders only and leaves a gift in `gifts/<date>/`; accepting copies files with a `.bak` backup.

### Mobile control and webhooks

The **Mobile** card starts a LAN HTTP companion: scan the QR (rendered as a safe `<img>`, never `dangerouslySetInnerHTML`), enter the 6-digit PIN, then chat, start/approve/steer/abort tasks, manage schedules and toggle power. Wrong PINs return `401` and stay locked — the page only unlocks on a real `200` with `ok === true`. It ships in English and Arabic with `dir` switching.

Authenticated webhooks wake named workflows from external tools:

```powershell
$body = '{"goal":"Refresh the changelog and open a PR"}'
$sig = (Get-FileHash -InputStream ([IO.MemoryStream]::new([Text.Encoding]::UTF8.GetBytes($body))) -Algorithm SHA256).Hash
curl --noproxy '*' -X POST http://127.0.0.1:<port>/api/webhook/orchestrate `
  -H "X-Rody-Webhook: <token>" -H "Content-Type: application/json" -d $body
```

`X-Rody-Signature` (HMAC-SHA256 of the body with the webhook token) is accepted instead of the bearer token. The registered workflows are `orchestrate`, `research` and `script`; unknown names are refused.

### Sandbox, MCP, skills and crew

- `scripts.run` executes Python/PowerShell/Node in a per-run workspace with a stripped environment, output cap, timeout, kill switch and streaming stdin.
- URLs embedded in scripts or passed to MCP tool arguments are inspected by the **egress guard** (allowlist, blocklist, private ranges, secret-leak check) before anything runs; contacted domains land in History.
- The MCP client speaks stdio JSON-RPC (`initialize → tools/list → tools/call`) and redacts every tool output.
- The skill forge distils a successful run into `SKILL.md`, `workflow.yaml` and a generated, compiled `run.py`; importing/exporting uses the same frontmatter shape.
- `PERSONAS.json` defines unlimited personas with per-tier voices, gender and dialect. The council lets Rody, Ahmed and Nour answer in parallel and speak in turn.

---

## CLI

```powershell
rody doctor --json          # hardware + configuration report
rody providers              # every declared endpoint
rody routes --check         # role chains and availability
rody memory search "coffee"
rody memory forget --match القهوة
rody twin show
rody cron add standup "every day at 9 am" "say:standup thirty seconds"
rody cron list
rody vault set provider:groq        # reads the secret from stdin if omitted
rody personas list
rody config set ui_language ar
rody config set speech_language ar-EG
rody autostart status
rody skills list
rody history --kind script
rody power set hibernate
```

`--json` is global and machine-readable for every structured command.

---

## Configuration

Settings live in `%LOCALAPPDATA%\Rody\RODY_CONFIG.json`, validated and editable from Mission Control or by voice.

| Key | Values |
|---|---|
| `ui_language` | `en` (default), `ar` — interface chrome, tray, mobile page, `dir` |
| `speech_language` | `en` (default), `ar-EG`, `auto` — spoken replies and persona language |
| `reply_output` | `both`, `text`, `voice` |
| `listening_mode` | `wake_word`, `ambient`, `hibernate` |
| `tts_tier` | `auto`, `cloning`, `streaming`, `online` |
| `blindfold_mode` | `strict`, `relaxed` |
| `ghost_mode` | preview before dispatch |
| `night_shift` | opt-in morning gifts |
| `trust_yellow` | auto-accept non-destructive edits (Red is still confirmed) |
| `mcp_servers` | `name=command args;other=command args`, or a JSON object |
| `gift_folders` | extra allowlisted folders for the night shift |
| `routes` | per-role ordered `provider:model` fallback chains, validated and hot-reloaded |

Environment variables (see [`.env.example`](.env.example)) cover the bus, role routes, budgets, languages, `RODY_DEMO_URL`, `RODY_EGRESS_ALLOW` / `RODY_EGRESS_BLOCK`, `RODY_MCP_SERVERS`, Telegram, and the vault master-key override.

Loopback traffic explicitly bypasses system/VPN proxies (`proxy=None` for websockets, an empty `ProxyHandler` for urllib), so a corporate proxy cannot break the local bus with HTTP 400.

### Providers

The catalog declares OpenAI-compatible, Anthropic and local dialects with bearer, `x-api-key`, `api-key`, GCP, OAuth and keyless auth. Routing supports per-role fallback chains, a circuit breaker, `429/5xx` hopping with jitter, and a persisted daily budget. Keys live in an AES-256-GCM vault (PBKDF2-SHA256, per-record associated data) whose master secret comes from Windows Credential Manager; plaintext keys never touch disk or logs. **Pollinations** needs no key; **Ollama / LM Studio / llama.cpp** stay local.

---

## Measured, not claimed

Captured on Windows 11 (RTX 4050 Laptop, 16 GB RAM) while building this repository:

| What | Result |
|---|---|
| Python daemon | **208 tests** — vault tampering, redaction, routing/breaker/budget, i18n defaults and Arabic switching, observer fingerprints, handoff FSM, egress guard, audio mime/decode, personas, settings, store SQL safety, memory/forget/incognito, cron, MCP stdio, sandbox streaming, council, orchestrator, remote fail-closed + HMAC, live WebSocket auth and abort concurrency, 64-provider catalog, model discovery parsers and 429→success failover |
| Rust engine | **92 tests** — orb FSM, hit geometry, DPI/absolute transforms, negative/degenerate inputs, hotkeys, presence detector, surrogate-safe typing, dHash/ring gates, 21-message protocol |
| React HUD | **32 vitest cases** plus `tsc --noEmit` and `vite build` |
| Static gates | `ruff` clean; `mypy` clean on **81 modules** |
| Demo | `docs/demo.gif`, **2.3 MB**, 28 real Playwright frames |
| Wire protocol | 21 message types, parsed by both Rust and Python from one shared corpus |

### Honest limits

- **Live desktop work needs a real Windows session.** Input and capture compile and run, but CI has no interactive desktop; the unit tests cover geometry/gating, not a physical click.
- **Optional models are optional.** Whisper, sherpa, Chatterbox and UIA need their extras. Without them Rody reports *why* and stays usable as a text companion.
- **The shadow browser needs Playwright + a Chromium install.** It is isolated and optional; the daemon boots without it.
- **Audio first-audio budgets are design contracts**, measured on hardware where the voice stack is installed — not in CI.
- **No CAPTCHA/2FA solving, ever.** Those are handoffs by design, not missing features.
- **No tunnel is created for you.** The mobile page is LAN HTTP; internet exposure is your own Cloudflare/Tailscale decision.
- **Binaries are unsigned.** SmartScreen may warn; hashes and source are public.
- Unattended automation remains sharp: ghost mode, Red confirmation and physical auto-yield are defaults for a reason.

---

## Privacy is a floor

- Banking, password managers, private browsing and secret files are blindfolded in both processes from the same corpus.
- Clipboard and Draw-to-Ask captures are gated by the blindfold and scrubbed by the redaction firewall.
- Screenshot frames live in memory; the ring is bounded and nothing is uploaded unless the change gate or an explicit request says so.
- Egress is checked before a tool contacts a host, and the domain is recorded in History.
- “Forget” hard-deletes from SQLite, the vector index and the Markdown mirror; incognito writes nothing.
- No telemetry. The only outbound traffic is the provider call you configured and the bridges you explicitly enable.
- Red actions (delete, payment, credentials, registry, shell) always require explicit confirmation and are impossible in hibernate.

## Troubleshooting

| Symptom | Fix |
|---|---|
| HUD says *Daemon is not running* | Start `python -m rody serve` (dev) or relaunch `Rody.exe`. Check `%LOCALAPPDATA%\Rody\logs\daemon.log`. |
| First launch never reaches the orb | Finish the wizard’s one-click runtime; the supervisor intentionally waits instead of crash-looping before `%LOCALAPPDATA%\Rody\venv` exists. |
| No voice, text works | Install the `voice` extra, run the device check, confirm the Windows input/output devices. |
| `401` on the bus | Shell and daemon tokens differ. Relaunch the shell so it mints/passes a matching token. |
| Provider fails | `rody routes --check`, add a key, or switch to Pollinations/Ollama. |
| Automation pauses immediately | That is the human-presence detector: a physical mouse/key took over. Continue, steer or abort. |
| Mobile page `401` | Scan a fresh QR; the token rotates, and the 6-digit PIN is required for every command. |
| Webhook `404` | The workflow name is not registered. Use `orchestrate`, `research` or `script`. |

## Building the release artifacts

```powershell
cd app
npm ci
npm run tauri build
```

Artifacts land in `app/src-tauri/target/release/bundle/` (NSIS + MSI) and the portable binary in `app/src-tauri/target/release/`. The tag-driven `.github/workflows/release.yml` builds the same set on `windows-latest`, uploads them as workflow artifacts and attaches them to the GitHub Release.

## License

MIT © Youssif Abdelfattah — see [LICENSE](LICENSE).
