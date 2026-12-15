import { useState } from "react";
import { ProviderStudio } from "./ProviderStudio";
import { t, type Lang } from "./i18n";
import type { Annotation, CardAction, CouncilTurn, HudCard, Mark, OrbState, Persona, PowerState, StepEvent } from "./types";

export function Orb({
  state,
  size,
  power,
  onClick,
  note,
  lang = "en",
}: {
  state: OrbState;
  size: number;
  power: PowerState;
  onClick?: () => void;
  note?: string;
  lang?: Lang;
}) {
  const sleeping = power !== "active";
  const label = t(lang, `orb.${state}`);
  return (
    <button
      type="button"
      className={`orb orb-${sleeping ? "hibernate" : state}`}
      style={{ width: size, height: size }}
      onClick={onClick}
      aria-label={label}
      title={note ? `${label} — ${note}` : label}
    >
      <span className="orb-core" />
      <span className="orb-ring ring-a" />
      <span className="orb-ring ring-b" />
      {state === "listening" && (
        <span className="orb-bars" aria-hidden>
          {Array.from({ length: 12 }).map((_, index) => (
            <i key={index} style={{ animationDelay: `${index * 55}ms` }} />
          ))}
        </span>
      )}
      {state === "thinking" && (
        <span className="orb-orbit" aria-hidden>
          <i />
          <i />
          <i />
        </span>
      )}
      {state === "acting" && <span className="orb-reticle" aria-hidden />}
      {state === "nudge" && <span className="orb-comet" aria-hidden />}
      {sleeping && <span className="orb-sleep" aria-hidden>⏾</span>}
    </button>
  );
}

export function HudCards({
  cards,
  onAction,
  lang = "en",
}: {
  cards: HudCard[];
  onAction: (action: CardAction, card: HudCard) => void;
  lang?: Lang;
}) {
  if (cards.length === 0) return null;
  return (
    <div className="hud-cards" role="log" aria-label="Rody cards">
      {cards.map((card) => (
        <article key={card.id} className={`hud-card card-${card.kind}`} data-risk={card.risk}>
          <header>
            <span className="card-kind">{t(lang, `card.${card.kind}`)}</span>
            <h3>{card.title}</h3>
          </header>
          <p>{card.body}</p>
          <div className="card-actions">
            {card.actions.map((action) => (
              <button key={action.id} type="button" onClick={() => onAction(action, card)}>
                {action.label}
              </button>
            ))}
          </div>
        </article>
      ))}
    </div>
  );
}

export function StepStrip({
  steps,
  runState,
  onPause,
  onSteer,
  onAbort,
  lang = "en",
}: {
  steps: StepEvent[];
  runState?: string;
  onPause: () => void;
  onSteer: () => void;
  onAbort: () => void;
  lang?: Lang;
}) {
  if (steps.length === 0) return null;
  const current = steps.find((step) => step.status === "running") ?? steps[steps.length - 1];
  return (
    <div className="step-strip" role="group" aria-label="Computer-use steps">
      <div className="step-head">
        <span className={`pill pill-${current.risk}`}>{t(lang, `risk.${current.risk}`)}</span>
        <span>
          {t(lang, "step.label", { index: current.index + 1, total: current.total })} ·{" "}
          {t(lang, `run.${runState ?? current.status}`)}
        </span>
      </div>
      <p className="step-action">
        <code>{current.action}</code> {current.rationale}
      </p>
      {current.mark !== undefined && <span className="step-mark">{t(lang, "step.item", { mark: current.mark })}</span>}
      <div className="step-dots">
        {steps.map((step, index) => (
          <i key={`${step.run_id}-${index}`} data-status={step.status} />
        ))}
      </div>
      <div className="step-actions">
        <button type="button" onClick={onPause} aria-label="Pause automation">
          {t(lang, "step.pause")}
        </button>
        <button type="button" onClick={onSteer} aria-label="Steer automation">
          {t(lang, "step.steer")}
        </button>
        <button type="button" className="danger" onClick={onAbort} aria-label="Abort automation">
          {t(lang, "step.abort")}
        </button>
      </div>
    </div>
  );
}

export function Spotlight({ marks, ghost }: { marks: Mark[]; ghost?: boolean }) {
  if (marks.length === 0) return null;
  return (
    <svg className="spotlight" aria-hidden data-ghost={ghost ? "true" : "false"}>
      {marks.map((mark) => {
        const { x, y, w, h } = mark.rect;
        const size = Math.min(18, w / 3, h / 3);
        return (
          <g key={mark.id} className="spot-bracket">
            <path d={`M${x} ${y + size} L${x} ${y} L${x + size} ${y}`} />
            <path d={`M${x + w - size} ${y} L${x + w} ${y} L${x + w} ${y + size}`} />
            <path d={`M${x} ${y + h - size} L${x} ${y + h} L${x + size} ${y + h}`} />
            <path d={`M${x + w - size} ${y + h} L${x + w} ${y + h} L${x + w} ${y + h - size}`} />
            <circle cx={x + w / 2} cy={y + h / 2} r={3} />
            <text x={x + 6} y={y + 16}>
              {mark.id}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

export function PowerMenu({
  open,
  power,
  listening,
  onSetPower,
  onWake,
  onListening,
  onSnooze,
  onOpenCenter,
  lang = "en",
}: {
  open: boolean;
  power: PowerState;
  listening: string;
  onSetPower: (state: PowerState) => void;
  onWake: () => void;
  onListening: (mode: string) => void;
  onSnooze: (minutes: number) => void;
  onOpenCenter?: () => void;
  lang?: Lang;
}) {
  if (!open) return null;
  return (
    <div className="power-menu" role="menu" aria-label="Rody power menu">
      <div className="power-state">
        {t(lang, `power.${power}`)} · {t(lang, `listen.${listening}`)}
      </div>
      {onOpenCenter && (
        <button type="button" role="menuitem" onClick={onOpenCenter}>
          {lang === "ar" ? "فتح مركز التحكم والإعدادات" : "Open Mission Control & Settings"}
        </button>
      )}
      <button type="button" role="menuitem" onClick={() => onListening("ambient")} disabled={power !== "active"}>
        {t(lang, "power.listenAll")}
      </button>
      <button type="button" role="menuitem" onClick={() => onListening("wake_word")} disabled={power !== "active"}>
        {t(lang, "power.nameOnly")}
      </button>
      <button type="button" role="menuitem" onClick={() => onSnooze(30)} disabled={power !== "active"}>
        {t(lang, "power.snooze")}
      </button>
      <button type="button" role="menuitem" onClick={() => onSetPower("hibernate")} disabled={power !== "active"}>
        {t(lang, "power.hibernate")}
      </button>
      <button type="button" role="menuitem" onClick={() => onSetPower("full_pause")} disabled={power === "full_pause"}>
        {t(lang, "power.fullPause")}
      </button>
      <button type="button" role="menuitem" onClick={onWake} disabled={power === "active"}>
        {t(lang, "power.wake")}
      </button>
    </div>
  );
}

export function CouncilBubbles({ turns, active, lang = "en" }: { turns: CouncilTurn[]; active: boolean; lang?: Lang }) {
  if (turns.length === 0 && !active) return null;
  return (
    <section className="council" aria-label="Council debate">
      <h3>
        {t(lang, "council.title")} · {t(lang, active ? "council.live" : "council.done")}
      </h3>
      <div className="council-bubbles">
        {turns.map((turn, index) => (
          <article key={`${turn.persona}-${index}`} className="bubble" data-persona={turn.persona}>
            <strong>{turn.name || turn.persona}</strong>
            <p>{turn.text}</p>
          </article>
        ))}
      </div>
    </section>
  );
}

type StudioSend = (method: string, params?: Record<string, unknown>) => Promise<unknown>;

export function Onboarding({
  onDone,
  onSkip,
  onSetting,
  send,
  connected = false,
  config,
  doctor,
  onDoctor,
  onTestRoute,
  testResult,
  providers = [
    { id: "pollinations", name: "Free instantly — no key" },
    { id: "groq", name: "Groq — very fast" },
    { id: "openai_api", name: "OpenAI" },
    { id: "anthropic", name: "Anthropic" },
    { id: "gemini", name: "Google Gemini" },
    { id: "ollama", name: "Local model on this PC" },
  ],
  onConnect,
  onBootstrap,
  bootstrap,
  lang = "en",
}: {
  onDone?: (reason?: "skip" | "finish") => void;
  onSkip?: () => void;
  onSetting: (key: string, value: unknown) => void;
  send?: StudioSend;
  connected?: boolean;
  config?: Record<string, unknown>;
  doctor: { summary?: Record<string, number>; recommended_profile?: string } | null;
  onDoctor: () => void;
  onTestRoute: () => void;
  testResult: string;
  providers?: Array<{ id: string; name: string }>;
  onConnect?: (provider: string, key: string) => void;
  onBootstrap?: () => void;
  bootstrap?: { stage: string; percent: number } | null;
  lang?: Lang;
}) {
  const readStored = (key: string): string | undefined => {
    try {
      return localStorage.getItem(key) ?? undefined;
    } catch {
      return undefined;
    }
  };
  const [step, setStep] = useState(0);
  const [provider, setProvider] = useState(providers[0]?.id ?? "pollinations");
  const [key, setKey] = useState("");
  const uiLanguage = readStored("rody.ui_language") ?? config?.ui_language ?? lang;
  const speechLanguage =
    readStored("rody.speech_language") ?? config?.speech_language ?? "en";
  const listeningMode = config?.listening_mode ?? "wake_word";
  const doctorSummary = doctor?.summary
    ? `${doctor.summary.ok ?? 0} checks ready · profile: ${
        doctor.recommended_profile === "high-vram"
          ? "high performance"
          : doctor.recommended_profile === "cpu-gaming-lite"
            ? "light for gaming"
            : "balanced"
      }`
    : "";
  const steps = [
    {
      title: t(lang, "onboarding.step1"),
      intro: t(lang, "onboarding.step1Intro"),
      body: (
        <>
          <p className="wizard-help">{t(lang, "onboarding.whatRody")}</p>
          <div className="wizard-grid">
            <button
              type="button"
              className={uiLanguage === "en" ? "primary" : ""}
              aria-pressed={uiLanguage === "en"}
              onClick={() => onSetting("ui_language", "en")}
            >
              {t(lang, "onboarding.uiEnglish")}
            </button>
            <button
              type="button"
              className={uiLanguage === "ar" ? "primary" : ""}
              aria-pressed={uiLanguage === "ar"}
              onClick={() => onSetting("ui_language", "ar")}
            >
              {t(lang, "onboarding.uiArabic")}
            </button>
            <button
              type="button"
              className={speechLanguage === "en" ? "primary" : ""}
              aria-pressed={speechLanguage === "en"}
              onClick={() => onSetting("speech_language", "en")}
            >
              {t(lang, "onboarding.speechEnglish")}
            </button>
            <button
              type="button"
              className={speechLanguage === "ar-EG" ? "primary" : ""}
              aria-pressed={speechLanguage === "ar-EG"}
              onClick={() => onSetting("speech_language", "ar-EG")}
            >
              {t(lang, "onboarding.speechArabic")}
            </button>
            <button
              type="button"
              className={speechLanguage === "auto" ? "primary" : ""}
              aria-pressed={speechLanguage === "auto"}
              onClick={() => onSetting("speech_language", "auto")}
            >
              {t(lang, "onboarding.speechAuto")}
            </button>
            <button
              type="button"
              className={listeningMode === "wake_word" ? "primary" : ""}
              aria-pressed={listeningMode === "wake_word"}
              onClick={() => onSetting("listening_mode", "wake_word")}
            >
              {t(lang, "onboarding.listenName")}
            </button>
            <button
              type="button"
              className={listeningMode === "ambient" ? "primary" : ""}
              aria-pressed={listeningMode === "ambient"}
              onClick={() => onSetting("listening_mode", "ambient")}
            >
              {t(lang, "onboarding.listenAmbient")}
            </button>
          </div>
        </>
      ),
    },
    {
      title: t(lang, "onboarding.step2"),
      intro: t(lang, "onboarding.step2Intro"),
      body: send ? (
        <ProviderStudio send={send} lang={lang} compact connected={connected} />
      ) : (
        <div className="wizard-grid">
          <select aria-label={t(lang, "onboarding.provider")} value={provider} onChange={(event) => setProvider(event.target.value)}>
            {providers.map((item) => (
              <option key={item.id} value={item.id}>{item.name}</option>
            ))}
          </select>
          <input aria-label={t(lang, "onboarding.key")} placeholder={t(lang, "onboarding.key")} value={key} onChange={(event) => setKey(event.target.value)} />
          <button type="button" onClick={() => onConnect?.(provider, key)} disabled={!onConnect || (!key && provider !== "pollinations" && provider !== "ollama")}>
            {t(lang, "onboarding.saveKey")}
          </button>
          <button type="button" onClick={onTestRoute}>{t(lang, "onboarding.test")}</button>
          <span className={testResult ? "badge ok" : "badge"}>{testResult || t(lang, "onboarding.notTested")}</span>
        </div>
      ),
    },
    {
      title: t(lang, "onboarding.step3"),
      intro: t(lang, "onboarding.step3Intro"),
      body: (
        <div className="wizard-grid">
          <button type="button" onClick={onDoctor}>{t(lang, "onboarding.doctor")}</button>
          <p>{doctorSummary || t(lang, "onboarding.notChecked")}</p>
          <button type="button" onClick={onBootstrap} disabled={!onBootstrap}>{t(lang, "onboarding.bootstrap")}</button>
          {bootstrap && (
            <div className="progress">
              <div style={{ width: `${bootstrap.percent}%` }} />
              <span>{bootstrap.stage}</span>
            </div>
          )}
        </div>
      ),
    },
    {
      title: t(lang, "onboarding.step4"),
      intro: t(lang, "onboarding.step4Intro"),
      body: (
        <div className="wizard-toggles">
          <label>
            <input type="checkbox" defaultChecked onChange={(event) => onSetting("listening_mode", event.target.checked ? "ambient" : "wake_word")} />
            <span>{t(lang, "onboarding.ambientToggle")}</span>
          </label>
          <label>
            <input type="checkbox" defaultChecked onChange={(event) => onSetting("blindfold_mode", event.target.checked ? "strict" : "relaxed")} />
            <span>{t(lang, "onboarding.blindfoldToggle")}</span>
          </label>
          <label>
            <input type="checkbox" defaultChecked onChange={(event) => onSetting("ghost_mode", event.target.checked)} />
            <span>{t(lang, "onboarding.ghostToggle")}</span>
          </label>
          <label>
            <input type="checkbox" onChange={(event) => onSetting("night_shift", event.target.checked)} />
            <span>{t(lang, "onboarding.nightToggle")}</span>
          </label>
          <label>
            <input type="checkbox" onChange={(event) => onSetting("autostart", event.target.checked)} />
            <span>{t(lang, "onboarding.autostartToggle")}</span>
          </label>
        </div>
      ),
    },
  ];
  const current = steps[step];
  return (
    <div className="wizard" role="dialog" aria-label={t(lang, "onboarding.step1")}>
      <div className="wizard-card">
        <h2>{current.title}</h2>
        <p className="wizard-intro">{current.intro}</p>
        {current.body}
        <footer>
          <button type="button" disabled={step === 0} onClick={() => setStep((s) => Math.max(0, s - 1))}>{t(lang, "onboarding.back")}</button>
          {step < steps.length - 1 ? (
            <>
              <button
                type="button"
                className="skip"
                onClick={() => {
                  onSkip?.();
                  onDone?.("skip");
                }}
              >
                {t(lang, "onboarding.skip")}
              </button>
              <button type="button" className="primary" onClick={() => setStep((s) => s + 1)}>
                {t(lang, "onboarding.next")}
              </button>
            </>
          ) : (
            <button type="button" className="primary" onClick={() => onDone?.("finish")}>
              {t(lang, "onboarding.start")}
            </button>
          )}
        </footer>
      </div>
    </div>
  );
}

export function PersonaStudio({
  personas,
  onAdd,
  onDelete,
  onUpdate,
  lang = "en",
}: {
  personas: Persona[];
  onAdd: (name: string, role: string) => void;
  onDelete: (id: string) => void;
  onUpdate?: (id: string, fields: Record<string, unknown>) => void;
  lang?: Lang;
}) {
  const [name, setName] = useState("");
  const [role, setRole] = useState("");
  return (
    <div className="persona-studio">
      <div className="persona-list">
        {personas.length === 0 && <p className="empty">{t(lang, "personas.empty")}</p>}
        {personas.map((persona) => (
          <article key={persona.id} className="persona" style={{ borderColor: persona.color ?? "var(--cyan)" }}>
            <strong style={{ color: persona.color ?? "var(--cyan)" }}>{persona.name}</strong>
            <p>{persona.role_specialty || (lang === "ar" ? "عضو في الطاقم" : "Crew member")}</p>
            <div className="persona-controls">
              <label>
                <span>{t(lang, "personas.gender")}</span>
                <select
                  id={`persona-${persona.id}-gender`}
                  aria-label={`${persona.name} ${t(lang, "personas.gender")}`}
                  value={persona.gender ?? "neutral"}
                  onChange={(event) => onUpdate?.(persona.id, { gender: event.target.value })}
                >
                  <option value="neutral">neutral</option>
                  <option value="male">male</option>
                  <option value="female">female</option>
                </select>
              </label>
              <label>
                <span>{t(lang, "personas.dialect")}</span>
                <select
                  id={`persona-${persona.id}-dialect`}
                  aria-label={`${persona.name} ${t(lang, "personas.dialect")}`}
                  value={(persona as Persona & { dialect_style?: string }).dialect_style ?? "Egyptian Arabic"}
                  onChange={(event) => onUpdate?.(persona.id, { dialect_style: event.target.value })}
                >
                  <option value="Egyptian Arabic">Egyptian Arabic</option>
                  <option value="Modern Standard Arabic">Modern Standard Arabic</option>
                  <option value="English">English</option>
                </select>
              </label>
              <label>
                <span>{t(lang, "personas.voice")}</span>
                <input
                  id={`persona-${persona.id}-voice`}
                  aria-label={`${persona.name} ${t(lang, "personas.voice")}`}
                  defaultValue={String(persona.voice?.online?.voice ?? "")}
                  onBlur={(event) => onUpdate?.(persona.id, { voice: { ...(persona.voice ?? {}), online: { ...(persona.voice?.online ?? {}), voice: event.target.value } } })}
                />
              </label>
            </div>
            <button type="button" onClick={() => onDelete(persona.id)} disabled={["rody", "ahmed", "nour"].includes(persona.id)}>
              {t(lang, "personas.delete")}
            </button>
          </article>
        ))}
      </div>
      <form
        className="persona-form"
        onSubmit={(event) => {
          event.preventDefault();
          if (!name.trim()) return;
          onAdd(name.trim(), role.trim());
          setName("");
          setRole("");
        }}
      >
        <label className="sr-only" htmlFor="persona-name">{t(lang, "personas.name")}</label>
        <input id="persona-name" value={name} onChange={(event) => setName(event.target.value)} placeholder={t(lang, "personas.name")} aria-label={t(lang, "personas.name")} />
        <label className="sr-only" htmlFor="persona-role">{t(lang, "personas.role")}</label>
        <input id="persona-role" value={role} onChange={(event) => setRole(event.target.value)} placeholder={t(lang, "personas.role")} aria-label={t(lang, "personas.role")} />
        <button type="submit">{t(lang, "personas.add")}</button>
      </form>
    </div>
  );
}

function arrowHead(from: { x: number; y: number }, to: { x: number; y: number }, size = 14): string {
  const angle = Math.atan2(to.y - from.y, to.x - from.x);
  const left = `${to.x - size * Math.cos(angle - 0.45)},${to.y - size * Math.sin(angle - 0.45)}`;
  const right = `${to.x - size * Math.cos(angle + 0.45)},${to.y - size * Math.sin(angle + 0.45)}`;
  return `${to.x},${to.y} ${left} ${right}`;
}

/** Two-way screen whiteboard: arrows, circles, boxes, freehand and callouts. */
export function Whiteboard({ annotations }: { annotations: Annotation[] }) {
  if (annotations.length === 0) return null;
  return (
    <svg className="whiteboard" aria-label="Rody whiteboard">
      {annotations.map((item, index) => {
        const color = item.color ?? "var(--cyan)";
        const style = { animationDuration: `${item.animate_draw_ms ?? 450}ms` } as const;
        const key = item.id ?? `${item.shape}-${index}`;
        if (item.shape === "arrow" && item.from && item.to) {
          return (
            <g key={key} data-shape="arrow">
              <line x1={item.from.x} y1={item.from.y} x2={item.to.x} y2={item.to.y} pathLength={1} className="wb-draw" style={{ ...style, stroke: color }} />
              <polygon points={arrowHead(item.from, item.to)} style={{ fill: color }} />
            </g>
          );
        }
        if (item.shape === "circle" && item.center) {
          return (
            <circle key={key} data-shape="circle" cx={item.center.x} cy={item.center.y} r={item.r ?? 40} pathLength={1} className="wb-draw" style={{ ...style, stroke: color }} />
          );
        }
        if (item.shape === "underline" && item.from && item.to) {
          return <line key={key} data-shape="underline" x1={item.from.x} y1={item.from.y} x2={item.to.x} y2={item.to.y} pathLength={1} className="wb-draw wb-underline" style={{ ...style, stroke: color }} />;
        }
        if (item.shape === "box" && item.rect) {
          return <rect key={key} data-shape="box" x={item.rect.x} y={item.rect.y} width={item.rect.w} height={item.rect.h} rx={8} pathLength={1} className="wb-draw" style={{ ...style, stroke: color }} />;
        }
        if (item.shape === "freehand" && item.points && item.points.length > 1) {
          const d = item.points.map((point, pointIndex) => `${pointIndex === 0 ? "M" : "L"}${point.x} ${point.y}`).join(" ");
          return <path key={key} data-shape="freehand" d={d} pathLength={1} fill="none" className="wb-draw" style={{ ...style, stroke: color }} />;
        }
        if (item.shape === "callout" && item.pos) {
          const text = item.text ?? "";
          const width = Math.min(360, Math.max(120, text.length * 8 + (item.step_num ? 46 : 24)));
          return (
            <g key={key} data-shape="callout" transform={`translate(${item.pos.x}, ${item.pos.y})`}>
              <rect className="wb-callout-bg" width={width} height={34} rx={10} style={{ stroke: color }} />
              {item.step_num !== undefined && (
                <g>
                  <circle cx={16} cy={17} r={9} style={{ fill: color }} />
                  <text x={16} y={21} textAnchor="middle" className="wb-step-num">{item.step_num}</text>
                </g>
              )}
              <text x={item.step_num ? 32 : 12} y={22} className="wb-callout-text" style={{ fill: color }}>
                {text}
              </text>
            </g>
          );
        }
        return null;
      })}
    </svg>
  );
}
