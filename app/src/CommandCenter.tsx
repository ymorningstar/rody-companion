import { useCallback, useEffect, useState } from "react";
import { CouncilBubbles, Onboarding, PersonaStudio, StepStrip } from "./components";
import { mindLabel, SETTING_LABELS, t, type Lang } from "./i18n";
import { ProviderStudio } from "./ProviderStudio";
import type { Action } from "./state";
import type { Persona, RodyState } from "./types";

type Send = (method: string, params?: Record<string, unknown>) => Promise<unknown>;
type Row = Record<string, unknown>;
const TABS = ["home", "mind", "plan", "workspace", "history", "memory", "council", "skills", "gifts", "personas", "settings"] as const;
type Tab = (typeof TABS)[number];
const TAB_KEY: Record<Tab, string> = {
  home: "Home",
  mind: "Mind", plan: "Plan", workspace: "Workspace", history: "History", memory: "Memory",
  council: "Council", skills: "Skills", gifts: "Gifts", personas: "Personas", settings: "Settings",
};
const TAB_LABEL: Record<Tab, string> = {
  home: "tab.home",
  mind: "tab.mind", plan: "tab.plan", workspace: "tab.workspace", history: "tab.history",
  memory: "tab.memory", council: "tab.council", skills: "tab.skills", gifts: "tab.gifts",
  personas: "tab.personas", settings: "tab.settings",
};

function qrDataUri(svg: string): string {
  return svg ? `data:image/svg+xml;utf8,${encodeURIComponent(svg)}` : "";
}

function tauriInvoke(cmd: string, payload?: Record<string, unknown>): Promise<unknown> | undefined {
  const core = (window as unknown as { __TAURI__?: { core?: { invoke?: (c: string, p?: unknown) => Promise<unknown> } } }).__TAURI__?.core;
  return core?.invoke?.(cmd, payload);
}

export function CommandCenter({
  state,
  config,
  setConfig,
  personas,
  setPersonas,
  send,
  dispatch,
  lang,
  onLanguage,
  onboarded,
  setOnboarded,
}: {
  state: RodyState;
  config: Record<string, unknown>;
  setConfig: (next: Record<string, unknown>) => void;
  personas: Persona[];
  setPersonas: (next: Persona[]) => void;
  send: Send;
  dispatch: (action: Action) => void;
  lang: Lang;
  onLanguage: (key: string, value: unknown) => void;
  onboarded: boolean;
  setOnboarded: (value: boolean) => void;
}) {
  const [tab, setTab] = useState<Tab>("home");
  const [doctor, setDoctor] = useState<Row | null>(null);
  const [testResult, setTestResult] = useState("");
  const [bootstrap, setBootstrap] = useState<{ stage: string; percent: number } | null>(null);
  const [schedules, setSchedules] = useState<Row[]>([]);
  const [remote, setRemote] = useState<{ url?: string; pin?: string; qr_svg?: string } | null>(null);
  const [webhooks, setWebhooks] = useState<Row[]>([]);
  const [history, setHistory] = useState<Row[]>([]);
  const [memories, setMemories] = useState<Row[]>([]);
  const [memoryQuery, setMemoryQuery] = useState("");
  const [twin, setTwin] = useState<Row>({});
  const [incognito, setIncognito] = useState(false);
  const [councilTurns, setCouncilTurns] = useState(state.council);
  const [skills, setSkills] = useState<Row[]>([]);
  const [mcp, setMcp] = useState<{ servers?: Row[]; tools?: Row[] }>({});
  const [gifts, setGifts] = useState<Row[]>([]);
  const [stdin, setStdin] = useState<Record<string, string>>({});
  const [egress, setEgress] = useState<Row[]>([]);

  const report = useCallback((error: unknown) => dispatch({ type: "local", text: String(error) }), [dispatch]);
  const loadSchedules = useCallback(async () => {
    try {
      const payload = (await send("cron.list")) as { schedules?: Row[] };
      setSchedules(payload.schedules ?? []);
    } catch {
      setSchedules([]);
    }
  }, [send]);

  useEffect(() => {
    const tauri = (window as unknown as {
      __TAURI__?: { event?: { listen: (name: string, handler: (event: { payload: Record<string, unknown> }) => void) => Promise<() => void> } };
    }).__TAURI__;
    if (!tauri?.event?.listen) return;
    const unlisteners: Array<() => void> = [];
    void tauri.event
      .listen("rody://tray", (event) => {
        if (String(event.payload?.["action"] ?? "") === "settings") {
          setOnboarded(true);
          setTab("settings");
        }
      })
      .then((u) => unlisteners.push(u))
      .catch(() => undefined);
    void tauri.event
      .listen("rody://bootstrap", (event) => {
        const percent = Number(event.payload?.["percent"] ?? 0);
        const stage = String(event.payload?.["stage"] ?? "");
        if (stage) setBootstrap({ stage, percent });
      })
      .then((u) => unlisteners.push(u))
      .catch(() => undefined);
    return () => unlisteners.forEach((u) => u());
  }, [setOnboarded]);

  useEffect(() => {
    if (tab === "settings") void loadSchedules();
    if (tab === "workspace") {
      void send("workspace.status").then((payload) => setEgress(((payload as { egress?: Row[] }).egress ?? []) as Row[])).catch(report);
    }
    if (tab === "history") {
      void send("history.list", { limit: 50 }).then((payload) => setHistory((payload as { rows?: Row[] }).rows ?? [])).catch(report);
    }
    if (tab === "memory") {
      void send("memory.list", { limit: 100 }).then((payload) => setMemories((payload as { rows?: Row[] }).rows ?? [])).catch(report);
      void send("twin.get").then((payload) => setTwin(((payload as { twin?: Row }).twin ?? {}) as Row)).catch(report);
    }
    if (tab === "skills") {
      void send("skills.list").then((payload) => setSkills((payload as { skills?: Row[] }).skills ?? [])).catch(report);
      void send("mcp.servers").then((payload) => setMcp(payload as { servers?: Row[] })).catch(report);
      void send("mcp.tools").then((payload) => setMcp((prev) => ({ ...prev, tools: (payload as { tools?: Row[] }).tools }))).catch(report);
    }
    if (tab === "gifts") {
      void send("gifts.list").then((payload) => setGifts((payload as { gifts?: Row[] }).gifts ?? [])).catch(report);
    }
    if (tab === "council") setCouncilTurns(state.council);
  }, [tab, loadSchedules, send, dispatch, report, state.council]);

  const updateSetting = (key: string, value: unknown) => {
    setConfig({ ...config, [key]: value });
    onLanguage(key, value);
    if (key === "ui_language") void tauriInvoke("set_tray_language", { lang: String(value) })?.catch(() => undefined);
    if (key.startsWith("hotkey_")) {
      void tauriInvoke("rebind_hotkeys", {
        hotkeys: {
          ptt: key === "hotkey_ptt" ? value : config["hotkey_ptt"],
          abort: key === "hotkey_abort" ? value : config["hotkey_abort"],
          wake: key === "hotkey_wake" ? value : config["hotkey_wake"],
        },
      })?.catch(() => undefined);
    }
  };

  const rebind = () => {
    const hotkeys = { ptt: config["hotkey_ptt"], abort: config["hotkey_abort"], wake: config["hotkey_wake"] };
    const result = tauriInvoke("rebind_hotkeys", { hotkeys });
    if (!result) {
      dispatch({ type: "local", text: t(lang, "settings.hotkeysApplied") });
      return;
    }
    void result.then(() => dispatch({ type: "local", text: t(lang, "settings.hotkeysApplied") })).catch(report);
  };

  const startRemote = () =>
    send("remote.info")
      .then((payload) => {
        setRemote(payload as { url?: string; pin?: string; qr_svg?: string });
        return send("webhooks.list");
      })
      .then((payload) => setWebhooks(((payload as { webhooks?: Row[] }).webhooks ?? []) as Row[]))
      .catch(report);

  return (
    <div className="command-center" data-testid="command-center">
      <header className="cc-header">
        <div>
          <h1>
            {t(lang, "cc.title")} <span>{t(lang, "cc.subtitle")}</span>
          </h1>
          <p className={`conn ${state.connected ? "ok" : "off"}`}>
            {t(lang, state.connected ? "cc.connected" : "cc.disconnected")}
          </p>
        </div>
        <div className="chips">
          <span className={`chip ${state.connected ? "chip-ok" : ""}`}>
            {t(lang, state.connected ? "cc.online" : "cc.offline")}
          </span>
          <span className="chip">{t(lang, `power.${state.power}`)}</span>
          <span className="chip">{t(lang, "cc.mic", { mode: t(lang, `listen.${state.listening}`) })}</span>
          <span className="chip">{t(lang, "cc.memories", { count: state.memoryCount })}</span>
          <button type="button" onClick={() => send("power.set", { state: "hibernate", by: "orb" }).catch(report)}>{t(lang, "cc.sleep")}</button>
          <button type="button" onClick={() => send("power.wake", { by: "tray" }).catch(report)}>{t(lang, "cc.wake")}</button>
        </div>
      </header>
      <nav className="cc-tabs">
        {TABS.map((name) => (
          <button key={name} type="button" data-tab={TAB_KEY[name]} className={tab === name ? "active" : ""} onClick={() => setTab(name)}>
            {t(lang, TAB_LABEL[name])}
          </button>
        ))}
      </nav>
      <main className="cc-main">
        {tab === "home" && (
          <section className="home">
            <div className="home-hero">
              <div>
                <h2>{t(lang, "home.title")}</h2>
                <p>{t(lang, "home.subtitle")}</p>
              </div>
              <button type="button" className="primary" onClick={() => setTab("plan")}>{t(lang, "home.newTask")}</button>
            </div>
            <div className="home-grid">
              <article className="home-card">
                <span className="home-kicker">{t(lang, "home.connection")}</span>
                <strong>{state.connected ? t(lang, "cc.online") : t(lang, "cc.offline")}</strong>
                <p>{t(lang, "home.connectionBody")}</p>
              </article>
              <article className="home-card">
                <span className="home-kicker">{t(lang, "home.voice")}</span>
                <strong>{t(lang, `listen.${state.listening}`)}</strong>
                <p>{t(lang, "home.voiceBody")} · {t(lang, "home.language")}: {String(config["speech_language"] ?? "en")}</p>
              </article>
              <article className="home-card">
                <span className="home-kicker">{t(lang, "home.automation")}</span>
                <strong>{t(lang, `power.${state.power}`)}</strong>
                <p>{t(lang, "home.automationBody")} · {t(lang, `orb.${state.orb}`)}</p>
              </article>
              <article className="home-card">
                <span className="home-kicker">{t(lang, "home.memory")}</span>
                <strong>{t(lang, "cc.memories", { count: state.memoryCount })}</strong>
                <p>{t(lang, "home.memoryBody")}</p>
              </article>
            </div>
            <form
              className="home-ask"
              onSubmit={async (event) => {
                event.preventDefault();
                const text = new FormData(event.currentTarget).get("ask");
                if (typeof text === "string" && text.trim()) {
                  await send("chat.send", { text, role: "fast_voice" }).catch(report);
                  event.currentTarget.reset();
                }
              }}
            >
              <label className="sr-only" htmlFor="home-ask-input">{t(lang, "home.ask")}</label>
              <input id="home-ask-input" name="ask" placeholder={t(lang, "home.askPlaceholder")} aria-label={t(lang, "home.ask")} />
              <button type="submit" className="primary">{t(lang, "home.send")}</button>
            </form>
            <p className="home-tip">{t(lang, "home.tip")}</p>
            <h3>{t(lang, "home.recent")}</h3>
            {state.log.length === 0 ? (
              <p className="empty">{t(lang, "home.noRecent")}</p>
            ) : (
              <ul className="home-recent">
                {[...state.log].reverse().slice(0, 6).map((item, index) => (
                  <li key={`${item.ts}-${index}`} data-kind={item.kind}>
                    <time>{new Date(item.ts).toLocaleTimeString()}</time>
                    <span>{mindLabel(lang, item.kind)}</span>
                    <p>{item.text}</p>
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}

        {tab === "mind" && (
          <section>
            <h2>{t(lang, "mind.title")}</h2>
            {state.log.length === 0 && <p className="empty">{t(lang, "mind.empty")}</p>}
            <ul className="mind-stream">
              {[...state.log].reverse().map((item, index) => (
                <li key={`${item.ts}-${index}`} data-kind={item.kind}>
                  <time>{new Date(item.ts).toLocaleTimeString()}</time>
                  <strong>{mindLabel(lang, item.kind)}</strong>
                  <span>{item.text}</span>
                </li>
              ))}
            </ul>
          </section>
        )}

        {tab === "plan" && (
          <section>
            <h2>{t(lang, "plan.title")}</h2>
            <StepStrip
              steps={state.steps}
              runState={state.runState}
              lang={lang}
              onPause={() => send("agent.steer", { text: "wait" }).catch(report)}
              onSteer={() => send("agent.steer", { text: "steer" }).catch(report)}
              onAbort={() => send("agent.abort", { reason: "user abort" }).catch(report)}
            />
            <form
              className="inline-form"
              onSubmit={async (event) => {
                event.preventDefault();
                const goal = new FormData(event.currentTarget).get("goal");
                if (typeof goal === "string" && goal.trim()) await send("agent.start", { goal }).catch(report);
              }}
            >
              <label className="sr-only" htmlFor="plan-goal">{t(lang, "plan.goalPlaceholder")}</label>
              <input id="plan-goal" name="goal" placeholder={t(lang, "plan.goalPlaceholder")} aria-label={t(lang, "plan.goalPlaceholder")} />
              <button type="submit">{t(lang, "plan.start")}</button>
            </form>
          </section>
        )}

        {tab === "workspace" && (
          <section>
            <h2>{t(lang, "workspace.title")}</h2>
            <form
              className="inline-form column"
              onSubmit={async (event) => {
                event.preventDefault();
                const data = new FormData(event.currentTarget);
                await send("scripts.run", { code: data.get("code"), name: data.get("name"), lang: "python" }).catch(report);
              }}
            >
              <label className="sr-only" htmlFor="script-name">{t(lang, "workspace.name")}</label>
              <input id="script-name" name="name" placeholder={t(lang, "workspace.name")} aria-label={t(lang, "workspace.name")} defaultValue="nightly_report" />
              <label className="sr-only" htmlFor="script-code">{t(lang, "workspace.code")}</label>
              <textarea id="script-code" name="code" rows={5} defaultValue={"print('hello from the sandbox')"} aria-label={t(lang, "workspace.code")} />
              <button type="submit">{t(lang, "workspace.run")}</button>
            </form>
            {state.scripts.length === 0 && <p className="empty">{t(lang, "workspace.noRuns")}</p>}
            <ul className="scripts">
              {state.scripts.map((script) => (
                <li key={script.run_id}>
                  <strong>{script.name}</strong> <span data-status={script.status}>{script.status}</span>
                  <pre aria-label={t(lang, "workspace.output")}>{script.lines.join("\n")}</pre>
                  <div className="row">
                    <label className="sr-only" htmlFor={`stdin-${script.run_id}`}>{t(lang, "workspace.stdinPlaceholder")}</label>
                    <input
                      id={`stdin-${script.run_id}`}
                      aria-label={t(lang, "workspace.stdinPlaceholder")}
                      placeholder={t(lang, "workspace.stdinPlaceholder")}
                      value={stdin[script.run_id] ?? ""}
                      onChange={(event) => setStdin({ ...stdin, [script.run_id]: event.target.value })}
                    />
                    <button type="button" onClick={() => send("scripts.input", { run_id: script.run_id, text: stdin[script.run_id] ?? "" }).then(() => setStdin({ ...stdin, [script.run_id]: "" })).catch(report)}>
                      {t(lang, "workspace.send")}
                    </button>
                    {script.status === "running" && (
                      <button type="button" className="danger" onClick={() => send("scripts.kill", { run_id: script.run_id }).catch(report)}>
                        {t(lang, "workspace.kill")}
                      </button>
                    )}
                  </div>
                </li>
              ))}
            </ul>
            <h3>{t(lang, "workspace.egress")}</h3>
            {egress.length === 0 ? <p className="empty">{t(lang, "workspace.noEgress")}</p> : (
              <ul className="mind-stream">{egress.map((entry, index) => (
                <li key={index}><time>{String(entry.host)}</time><strong>egress</strong><span>{String(entry.url)}</span></li>
              ))}</ul>
            )}
          </section>
        )}

        {tab === "history" && (
          <section>
            <h2>{t(lang, "history.title")}</h2>
            <button type="button" onClick={() => send("history.list", { limit: 50 }).then((payload) => setHistory((payload as { rows?: Row[] }).rows ?? [])).catch(report)}>
              {t(lang, "history.refresh")}
            </button>
            {history.length === 0 && <p className="empty">{t(lang, "history.empty")}</p>}
            <ul className="mind-stream">
              {history.map((row) => (
                <li key={String(row.id)}>
                  <time>{new Date(Number(row.ts)).toLocaleString()}</time>
                  <strong>{String(row.kind)}</strong>
                  <span>{String(row.title)} — {String(row.body ?? "")} · {String(row.status)}</span>
                </li>
              ))}
            </ul>
          </section>
        )}

        {tab === "memory" && (
          <section>
            <h2>{t(lang, "memory.title")}</h2>
            <form className="inline-form" onSubmit={async (event) => {
              event.preventDefault();
              const query = new FormData(event.currentTarget).get("q");
              const payload = (await send("memory.search", { query, limit: 20 })) as { results?: Row[] };
              setMemories(payload.results ?? []);
            }}>
              <label className="sr-only" htmlFor="memory-query">{t(lang, "memory.search")}</label>
              <input id="memory-query" name="q" value={memoryQuery} onChange={(event) => setMemoryQuery(event.target.value)} placeholder={t(lang, "memory.searchPlaceholder")} aria-label={t(lang, "memory.search")} />
              <button type="submit">{t(lang, "memory.search")}</button>
              <button type="button" className={incognito ? "danger" : ""} onClick={() => send("memory.incognito", { on: !incognito }).then(() => setIncognito(!incognito)).catch(report)}>
                {t(lang, "memory.incognito")}
              </button>
            </form>
            {incognito && <p className="badge">{t(lang, "memory.incognitoOn")}</p>}
            {memories.length === 0 && <p className="empty">{t(lang, "memory.noResults")}</p>}
            <ul className="memory-list">
              {memories.map((row) => (
                <li key={String(row.id)}>
                  <span className="chip">{String(row.kind)}</span>
                  <span>{String(row.text)}</span>
                  <button type="button" onClick={() => send("memory.forget", { id: row.id }).then(() => setMemories(memories.filter((m) => m.id !== row.id))).catch(report)}>{t(lang, "memory.forget")}</button>
                </li>
              ))}
            </ul>
            <form className="inline-form" onSubmit={async (event) => {
              event.preventDefault();
              const text = new FormData(event.currentTarget).get("purge");
              if (typeof text === "string" && text.trim()) await send("memory.purge", { text }).then(() => setMemories([])).catch(report);
            }}>
              <label className="sr-only" htmlFor="memory-purge">{t(lang, "memory.purgePlaceholder")}</label>
              <input id="memory-purge" name="purge" placeholder={t(lang, "memory.purgePlaceholder")} aria-label={t(lang, "memory.purgePlaceholder")} />
              <button type="submit" className="danger">{t(lang, "memory.purge")}</button>
            </form>
            <h3>{t(lang, "memory.twin")}</h3>
            <pre>{JSON.stringify(twin, null, 1)}</pre>
          </section>
        )}

        {tab === "council" && (
          <section>
            <h2>{t(lang, "council.tabTitle")}</h2>
            <form className="inline-form" onSubmit={async (event) => {
              event.preventDefault();
              const topic = new FormData(event.currentTarget).get("topic");
              if (typeof topic === "string" && topic.trim()) {
                setCouncilTurns([]);
                await send("council.run", { topic, rounds: 1 }).catch(report);
              }
            }}>
              <label className="sr-only" htmlFor="council-topic">{t(lang, "council.topic")}</label>
              <input id="council-topic" name="topic" placeholder={t(lang, "council.topic")} aria-label={t(lang, "council.topic")} />
              <button type="submit">{t(lang, "council.start")}</button>
              <button type="button" className="danger" onClick={() => send("council.interrupt").catch(report)}>{t(lang, "council.interrupt")}</button>
            </form>
            <CouncilBubbles turns={councilTurns} active={state.councilActive} lang={lang} />
          </section>
        )}

        {tab === "skills" && (
          <section>
            <h2>{t(lang, "skills.title")}</h2>
            {skills.length === 0 && <p className="empty">{t(lang, "skills.empty")}</p>}
            <ul className="scripts">{skills.map((skill) => (
              <li key={String(skill.slug)}>
                <strong>{String(skill.name)}</strong> <span className="chip">{String(skill.status)}</span>
                <div className="row">
                  <button type="button" onClick={() => send("skills.run", { slug: skill.slug }).catch(report)}>{t(lang, "skills.run")}</button>
                  <button type="button" onClick={() => send("skills.export", { slug: skill.slug }).then((payload) => dispatch({ type: "local", text: String((payload as { markdown?: string }).markdown ?? "") })).catch(report)}>{t(lang, "skills.export")}</button>
                </div>
              </li>
            ))}</ul>
            <h3>{t(lang, "skills.mcp")}</h3>
            {(mcp.servers ?? []).length === 0 ? <p className="empty">{t(lang, "skills.mcpEmpty")}</p> : (
              <ul className="mind-stream">{(mcp.servers ?? []).map((server) => (
                <li key={String(server.name)}><strong>{String(server.name)}</strong><span>{String(server.tools)} tools</span></li>
              ))}</ul>
            )}
            <h3>{t(lang, "skills.tools")}</h3>
            <ul className="mind-stream">{(mcp.tools ?? []).map((tool, index) => (
              <li key={index}><strong>{String(tool.server)}</strong><span>{String(tool.name)} — {String(tool.description)}</span></li>
            ))}</ul>
          </section>
        )}

        {tab === "gifts" && (
          <section>
            <h2>{t(lang, "gifts.title")}</h2>
            <button type="button" onClick={() => send("gifts.build", {}).then(() => send("gifts.list")).then((payload) => setGifts((payload as { gifts?: Row[] }).gifts ?? [])).catch(report)}>
              {t(lang, "gifts.build")}
            </button>
            {gifts.length === 0 && <p className="empty">{t(lang, "gifts.empty")}</p>}
            <ul className="scripts">{gifts.map((gift) => (
              <li key={String(gift.slug)}>
                <strong>{String(gift.title)}</strong>
                <p>{String(gift.summary)}</p>
                <button type="button" onClick={() => send("gifts.accept", { slug: gift.slug }).catch(report)}>{t(lang, "gifts.accept")}</button>
              </li>
            ))}</ul>
          </section>
        )}

        {tab === "personas" && (
          <section>
            <h2>{t(lang, "personas.title")}</h2>
            <PersonaStudio
              personas={personas.length ? personas : state.personas}
              lang={lang}
              onAdd={(name, role) => send("personas.add", { name, role }).then(() => send("personas.list")).then((payload) => setPersonas((payload as { personas: Persona[] }).personas)).catch(report)}
              onDelete={(id) => send("personas.delete", { id }).then(() => send("personas.list")).then((payload) => setPersonas((payload as { personas: Persona[] }).personas)).catch(report)}
              onUpdate={(id, fields) => send("personas.update", { id, ...fields }).then((payload) => {
                const updated = (payload as { persona?: Persona }).persona;
                if (updated) setPersonas(personas.map((p) => (p.id === id ? updated : p)));
              }).catch(report)}
            />
          </section>
        )}

        {tab === "settings" && (
          <section>
            <h2>{t(lang, "settings.title")}</h2>
            <div className="settings-grid">
              <label>
                <span>{t(lang, "settings.uiLanguage")}</span>
                <select value={lang} aria-label={t(lang, "settings.uiLanguage")} onChange={(event) => updateSetting("ui_language", event.target.value)}>
                  <option value="en">English</option>
                  <option value="ar">العربية</option>
                </select>
              </label>
              <label>
                <span>{t(lang, "settings.speechLanguage")}</span>
                <select value={String(config["speech_language"] ?? "en")} aria-label={t(lang, "settings.speechLanguage")} onChange={(event) => updateSetting("speech_language", event.target.value)}>
                  <option value="en">English</option>
                  <option value="ar-EG">العربية المصرية</option>
                  <option value="auto">Auto</option>
                </select>
              </label>
              <label>
                <span>{t(lang, "settings.replyOutput")}</span>
                <select value={String(config["reply_output"] ?? "both")} aria-label={t(lang, "settings.replyOutput")} onChange={(event) => updateSetting("reply_output", event.target.value)}>
                  <option value="both">{t(lang, "settings.outputBoth")}</option>
                  <option value="text">{t(lang, "settings.outputText")}</option>
                  <option value="voice">{t(lang, "settings.outputVoice")}</option>
                </select>
              </label>
              {Object.entries(config).filter(([key]) => !["ui_language", "speech_language", "language", "reply_output", "routes"].includes(key)).map(([key, value]) => (
                <label key={key} htmlFor={`setting-${key}`}>
                  <span>{SETTING_LABELS[key] ?? key}</span>
                  {typeof value === "boolean" ? (
                    <input id={`setting-${key}`} type="checkbox" checked={value} aria-label={SETTING_LABELS[key] ?? key} onChange={(event) => updateSetting(key, event.target.checked)} />
                  ) : (
                    <input
                      id={`setting-${key}`}
                      type={typeof value === "number" ? "number" : "text"}
                      value={String(value)}
                      aria-label={SETTING_LABELS[key] ?? key}
                      onChange={(event) => setConfig({ ...config, [key]: event.target.value })}
                      onBlur={(event) => {
                        updateSetting(key, event.target.value);
                        if (key.startsWith("hotkey_")) rebind();
                      }}
                    />
                  )}
                </label>
              ))}
              <button type="button" onClick={() => send("doctor.run").then((payload) => setDoctor(payload as Row)).catch(report)}>{t(lang, "settings.doctor")}</button>
              <button type="button" onClick={() => send("config.get").then((payload) => setConfig((payload as { config: Record<string, unknown> }).config)).catch(report)}>{t(lang, "settings.refresh")}</button>
              <button type="button" onClick={rebind}>{t(lang, "settings.hotkeys")}</button>
            </div>

            <h3>{t(lang, "settings.mobile")}</h3>
            <div className="remote-card">
              {!remote ? <button type="button" onClick={startRemote}>{t(lang, "settings.mobileStart")}</button> : (
                <>
                  <img className="remote-qr" src={qrDataUri(remote.qr_svg ?? "")} alt={t(lang, "settings.qrAlt")} width={132} height={132} />
                  <div className="remote-meta">
                    <strong>PIN: {remote.pin}</strong>
                    <code>{remote.url}</code>
                    <span>{t(lang, "settings.mobileHint")}</span>
                  </div>
                </>
              )}
            </div>
            <h3>{t(lang, "settings.webhooks")}</h3>
            {webhooks.length === 0 ? <p className="empty">{t(lang, "settings.webhookEmpty")}</p> : (
              <ul className="mind-stream">{webhooks.map((hook) => (
                <li key={String(hook.name)}><strong>{String(hook.name)}</strong><span>POST {String(hook.url)}</span></li>
              ))}</ul>
            )}

            <h3>{t(lang, "settings.schedules")}</h3>
            <ul className="schedules">
              {schedules.length === 0 && <li className="empty">{t(lang, "settings.scheduleEmpty")}</li>}
              {schedules.map((entry) => {
                const spec = (entry.spec as Row) ?? {};
                const kind = String(spec["kind"] ?? "interval");
                const next = Number(entry.next_run_ms ?? 0);
                const kindLabel = kind === "once" ? "settings.once" : kind === "daily" ? "settings.daily" : kind === "weekly" ? "settings.weekly" : "settings.repeating";
                return (
                  <li key={String(entry.id)}>
                    <div>
                      <strong>{String(entry.name ?? "schedule")}</strong>
                      <span className="schedule-kind">
                        {t(lang, kindLabel)}{entry.enabled === false ? ` · ${t(lang, "settings.disabled")}` : next ? ` · ${new Date(next).toLocaleString()}` : ""}
                      </span>
                    </div>
                    <div className="schedule-actions">
                      <button type="button" onClick={() => send("cron.run", { id: entry.id }).then(() => loadSchedules()).catch(report)}>{t(lang, "settings.runNow")}</button>
                      <button type="button" className="danger" onClick={() => send("cron.remove", { id: entry.id }).then(() => loadSchedules()).catch(report)}>{t(lang, "settings.remove")}</button>
                    </div>
                  </li>
                );
              })}
            </ul>
            <form
              className="inline-form"
              onSubmit={async (event) => {
                event.preventDefault();
                const data = new FormData(event.currentTarget);
                await send("cron.add", { name: data.get("name"), schedule: data.get("schedule"), command: `say:${String(data.get("command") ?? "")}` }).then(() => loadSchedules()).catch(report);
                event.currentTarget.reset();
              }}
            >
              <label className="sr-only" htmlFor="schedule-name">{t(lang, "settings.scheduleName")}</label>
              <input id="schedule-name" name="name" placeholder={t(lang, "settings.scheduleName")} aria-label={t(lang, "settings.scheduleName")} />
              <label className="sr-only" htmlFor="schedule-when">{t(lang, "settings.scheduleWhen")}</label>
              <input id="schedule-when" name="schedule" placeholder={t(lang, "settings.scheduleWhen")} aria-label={t(lang, "settings.scheduleWhen")} />
              <label className="sr-only" htmlFor="schedule-message">{t(lang, "settings.scheduleMessage")}</label>
              <input id="schedule-message" name="command" placeholder={t(lang, "settings.scheduleMessage")} aria-label={t(lang, "settings.scheduleMessage")} />
              <button type="submit">{t(lang, "settings.scheduleAdd")}</button>
            </form>
            <h3>{t(lang, "providers.title")}</h3>
            <ProviderStudio send={send} lang={lang} connected={state.connected} />

            {doctor && (
              <div className="doctor">
                <p>{t(lang, doctor.recommended_profile === "high-vram" ? "settings.doctorHigh" : doctor.recommended_profile === "cpu-gaming-lite" ? "settings.doctorLite" : "settings.doctorBalanced")}</p>
                {((doctor.checks as Row[] | undefined) ?? []).map((check) => (
                  <div key={String(check.name)} className={`check check-${String(check.status)}`}>
                    <span>{check.status === "ok" ? "✓" : check.status === "warn" ? "!" : "×"}</span>
                    <span>{t(lang, `doctor.${String(check.name).split(":")[0] in ["python", "cuda", "audio", "dpi", "providers", "disk"] ? String(check.name).split(":")[0] : "extra"}`)}</span>
                  </div>
                ))}
              </div>
            )}
          </section>
        )}
      </main>
      {!onboarded && (
        <Onboarding
          lang={lang}
          send={send}
          connected={state.connected}
          config={config}
          doctor={doctor as { summary?: Record<string, number>; recommended_profile?: string } | null}
          testResult={testResult}
          bootstrap={bootstrap}
          onDoctor={() => send("doctor.run").then((payload) => setDoctor(payload as Row)).catch(report)}
          onTestRoute={() => send("chat.send", { text: "ping", role: "fast_voice", max_tokens: 16 }).then((payload) => setTestResult(JSON.stringify(payload).slice(0, 300))).catch((error) => setTestResult(String(error)))}
          onSetting={(key, value) => updateSetting(key, value)}
          onConnect={(provider, key) => { void send("provider.set_key", { provider, key }).then(() => setTestResult(t(lang, "onboarding.keySaved"))).catch((error) => setTestResult(String(error))); }}
          onBootstrap={() => {
            const result = tauriInvoke("bootstrap_runtime");
            if (!result) {
              setBootstrap({ stage: "Desktop build required", percent: 100 });
              return;
            }
            setBootstrap({ stage: "Preparing components…", percent: 10 });
            void result.catch((error) => setBootstrap({ stage: String(error), percent: 100 }));
          }}
          onDone={(reason) => {
            try { localStorage.setItem("rody.onboarded", "1"); } catch { /* private mode */ }
            setOnboarded(true);
            if (reason === "skip") setTab("settings");
          }}
        />
      )}
    </div>
  );
}
