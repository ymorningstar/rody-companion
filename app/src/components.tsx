import { useMemo, useState } from "react";
import type { Annotation, CardAction, CouncilTurn, HudCard, Mark, OrbState, Persona, PowerState, StepEvent } from "./types";

const STATE_LABEL: Record<OrbState, string> = {
  dormant: "ساكن · dormant",
  listening: "بيسمع · listening",
  thinking: "بيفكر · thinking",
  speaking: "بيتكلم · speaking",
  acting: "بينفّذ · acting",
  nudge: "عنده اقتراح · nudge",
};

export function Orb({
  state,
  size,
  power,
  onClick,
  note,
}: {
  state: OrbState;
  size: number;
  power: PowerState;
  onClick?: () => void;
  note?: string;
}) {
  const sleeping = power !== "active";
  return (
    <button
      type="button"
      className={`orb orb-${sleeping ? "hibernate" : state}`}
      style={{ width: size, height: size }}
      onClick={onClick}
      aria-label={STATE_LABEL[state]}
      title={note ? `${STATE_LABEL[state]} — ${note}` : STATE_LABEL[state]}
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
}: {
  cards: HudCard[];
  onAction: (action: CardAction, card: HudCard) => void;
}) {
  if (cards.length === 0) return null;
  return (
    <div className="hud-cards" role="log" aria-label="Rody cards">
      {cards.map((card) => (
        <article key={card.id} className={`hud-card card-${card.kind}`} data-risk={card.risk}>
          <header>
            <span className="card-kind">{card.kind === "ghost" ? "معاينة · ghost" : card.kind}</span>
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
}: {
  steps: StepEvent[];
  runState?: string;
  onPause: () => void;
  onSteer: () => void;
  onAbort: () => void;
}) {
  if (steps.length === 0) return null;
  const current = steps.find((step) => step.status === "running") ?? steps[steps.length - 1];
  return (
    <div className="step-strip" role="group" aria-label="Computer-use steps">
      <div className="step-head">
        <span className={`pill pill-${current.risk}`}>{current.risk}</span>
        <span>
          خطوة {current.index + 1}/{current.total} · {runState ?? current.status}
        </span>
      </div>
      <p className="step-action">
        <code>{current.action}</code> {current.rationale}
      </p>
      {current.mark !== undefined && <span className="step-mark">mark #{current.mark}</span>}
      <div className="step-dots">
        {steps.map((step, index) => (
          <i key={`${step.run_id}-${index}`} data-status={step.status} />
        ))}
      </div>
      <div className="step-actions">
        <button type="button" onClick={onPause} aria-label="Pause automation">
          Pause
        </button>
        <button type="button" onClick={onSteer} aria-label="Steer automation">
          Steer
        </button>
        <button type="button" className="danger" onClick={onAbort} aria-label="Abort automation">
          Abort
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

const POWER_LABEL: Record<PowerState, string> = {
  active: "شغّال",
  hibernate: "وضع السبات",
  full_pause: "إيقاف كامل",
};

export function PowerMenu({
  open,
  power,
  listening,
  onSetPower,
  onWake,
  onListening,
  onSnooze,
}: {
  open: boolean;
  power: PowerState;
  listening: string;
  onSetPower: (state: PowerState) => void;
  onWake: () => void;
  onListening: (mode: string) => void;
  onSnooze: (minutes: number) => void;
}) {
  if (!open) return null;
  return (
    <div className="power-menu" role="menu" aria-label="Rody power menu">
      <div className="power-state">
        {POWER_LABEL[power]} · {listening}
      </div>
      <button type="button" role="menuitem" onClick={() => onListening("ambient")} disabled={power !== "active"}>
        اسمعني طول الوقت
      </button>
      <button type="button" role="menuitem" onClick={() => onListening("wake_word")} disabled={power !== "active"}>
        بالاسم بس
      </button>
      <button type="button" role="menuitem" onClick={() => onSnooze(30)} disabled={power !== "active"}>
        اسكت ٣٠ دقيقة
      </button>
      <button type="button" role="menuitem" onClick={() => onSetPower("hibernate")} disabled={power !== "active"}>
        وضع السبات
      </button>
      <button type="button" role="menuitem" onClick={() => onSetPower("full_pause")} disabled={power === "full_pause"}>
        إيقاف كامل
      </button>
      <button type="button" role="menuitem" onClick={onWake} disabled={power === "active"}>
        صحوة (Ctrl+Alt+R)
      </button>
    </div>
  );
}

export function CouncilBubbles({ turns, active }: { turns: CouncilTurn[]; active: boolean }) {
  if (turns.length === 0 && !active) return null;
  return (
    <section className="council" aria-label="Council debate">
      <h3>مجلس رودي {active ? "· بيتكلموا" : "· خلص"}</h3>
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

export function Onboarding({
  onDone,
  onSetting,
  doctor,
  onDoctor,
  onTestRoute,
  testResult,
}: {
  onDone: () => void;
  onSetting: (key: string, value: unknown) => void;
  doctor: { summary?: Record<string, number>; recommended_profile?: string } | null;
  onDoctor: () => void;
  onTestRoute: () => void;
  testResult: string;
}) {
  const [step, setStep] = useState(0);
  const steps = useMemo(
    () => [
      {
        title: "١ · اللغة والصوت",
        body: (
          <div className="wizard-grid">
            <button type="button" onClick={() => onSetting("language", "ar-EG")}>
              عربي (مصر)
            </button>
            <button type="button" onClick={() => onSetting("language", "en")}>
              English
            </button>
            <button type="button" onClick={() => onSetting("tts_tier", "online")}>
              سماعات (أوضح)
            </button>
            <button type="button" onClick={() => onSetting("tts_tier", "streaming")}>
              سبيكر (echo guard)
            </button>
          </div>
        ),
      },
      {
        title: "٢ · جرّب مزود ذكاء",
        body: (
          <div className="wizard-grid">
            <p>64 مزود BYOK. Pollinations شغال من غير مفتاح.</p>
            <button type="button" onClick={onTestRoute}>
              اختبر الاتصال
            </button>
            <pre>{testResult || "..."}</pre>
          </div>
        ),
      },
      {
        title: "٣ · العتاد",
        body: (
          <div className="wizard-grid">
            <button type="button" onClick={onDoctor}>
              شغّل rody doctor
            </button>
            <p>
              {doctor?.recommended_profile
                ? `البروفايل المقترح: ${doctor.recommended_profile}`
                : "لسه ما اتشغّلش."}
            </p>
          </div>
        ),
      },
      {
        title: "٤ · الخصوصية والبداية",
        body: (
          <div className="wizard-grid">
            <button type="button" onClick={() => onSetting("blindfold_mode", "strict")}>
              Blindfold صارم
            </button>
            <button type="button" onClick={() => onSetting("night_shift", true)}>
              Night-shift gifts (اختياري)
            </button>
            <button type="button" onClick={() => onSetting("listening_mode", "wake_word")}>
              بالاسم بس
            </button>
          </div>
        ),
      },
    ],
    [doctor, onDoctor, onSetting, onTestRoute, testResult],
  );
  const current = steps[step];
  return (
    <div className="wizard" role="dialog" aria-label="First-run setup">
      <div className="wizard-card">
        <h2>{current.title}</h2>
        {current.body}
        <footer>
          <button type="button" disabled={step === 0} onClick={() => setStep((s) => Math.max(0, s - 1))}>
            رجوع
          </button>
          {step < steps.length - 1 ? (
            <button type="button" className="primary" onClick={() => setStep((s) => s + 1)}>
              التالي
            </button>
          ) : (
            <button type="button" className="primary" onClick={onDone}>
              يلا نبدأ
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
}: {
  personas: Persona[];
  onAdd: (name: string, role: string) => void;
  onDelete: (id: string) => void;
}) {
  const [name, setName] = useState("");
  const [role, setRole] = useState("");
  return (
    <div className="persona-studio">
      <div className="persona-list">
        {personas.map((persona) => (
          <article key={persona.id} className="persona" style={{ borderColor: persona.color ?? "#38e1ff" }}>
            <strong style={{ color: persona.color ?? "#38e1ff" }}>{persona.name}</strong>
            <p>{persona.role_specialty || "عضو في الطاقم"}</p>
            <button type="button" onClick={() => onDelete(persona.id)} disabled={["rody", "ahmed", "nour"].includes(persona.id)}>
              حذف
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
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="اسم الشخصية" aria-label="Persona name" />
        <input value={role} onChange={(e) => setRole(e.target.value)} placeholder="تخصصها" aria-label="Persona role" />
        <button type="submit">ضيف للطاقم</button>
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
        const color = item.color ?? "#38e1ff";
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
