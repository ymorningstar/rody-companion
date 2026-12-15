import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { RodyBus, shellBusConfig, type SocketFactory } from "./bus";
import {
  CouncilBubbles,
  HudCards,
  Onboarding,
  Orb,
  PersonaStudio,
  PowerMenu,
  Spotlight,
  StepStrip,
  Whiteboard,
} from "./components";
import type {
  CardAction,
  Envelope,
  HudCard,
  LogItem,
  Persona,
  RodyState,
  ScriptRow,
  StepEvent,
} from "./types";

export const initial: RodyState = {
  connected: false,
  orb: "dormant",
  power: "active",
  listening: "wake_word",
  transcript: "",
  steps: [],
  marks: [],
  annotations: [],
  cards: [],
  council: [],
  councilActive: false,
  scripts: [],
  log: [],
  personas: [],
  providerCount: 64,
  memoryCount: 0,
};

const MIND_LABEL: Record<string, string> = {
  orb: "حالة رودي",
  speech: "كلام",
  transcript: "سمع",
  step: "خطوة",
  nudge: "اقتراح",
  script: "مهمة خلفية",
  council: "مجلس",
  power: "الطاقة",
  memory: "ذاكرة",
  observer: "ملاحظة",
  yield: "وقفة",
  error: "مشكلة",
};

const SETTING_LABEL: Record<string, string> = {
  orb_size: "حجم الكورة",
  theme: "الثيم",
  accent: "اللون الأساسي",
  opacity: "الشفافية",
  language: "اللغة",
  listening_mode: "شكل السماع",
  tts_tier: "طريقة الكلام",
  tts_voice_ar: "الصوت العربي",
  tts_voice_en: "الصوت الإنجليزي",
  humor_dial: "جرعة الدعابة",
  proactive: "اقتراحات من نفسه",
  dnd: "عدم الإزعاج",
  blindfold_mode: "درع الخصوصية",
  trust_yellow: "يثق في الخطوات العادية",
  night_shift: "مفاجآت الصبح",
  telegram: "تحكم من الموبايل",
  hotkey_ptt: "اختصار الكلام",
  hotkey_abort: "اختصار الإيقاف",
  hotkey_wake: "اختصار الصحوة",
  show_step_strip: "شريط الخطوات",
  ghost_mode: "معاينة قبل التنفيذ",
};

const DOCTOR_LABEL: Record<string, string> = {
  python: "بايثون",
  cuda: "كارت الشاشة",
  audio: "الميكروفون والسماعات",
  dpi: "دقة الشاشة",
  providers: "العقل الذكي",
  disk: "مساحة التخزين",
};

async function runShell(
  payload: Record<string, unknown>,
  bus: RodyBus,
  dispatch: (action: Action) => void,
): Promise<void> {
  const command = String(payload["command"] ?? "");
  const args = (payload["args"] as Record<string, unknown>) ?? {};
  const tauri = (window as unknown as {
    __TAURI__?: { core?: { invoke?: (cmd: string, payload?: unknown) => Promise<unknown> } };
  }).__TAURI__;
  try {
    if (!tauri?.core?.invoke) throw new Error("native shell is not attached");
    if (command === "type_text") {
      await tauri.core.invoke("type_text", { text: String(args["text"] ?? ""), cps: Number(args["cps"] ?? 40) });
    } else if (command === "capture_phash") {
      const hash = await tauri.core.invoke("capture_phash");
      await bus.request("vision.phash", { hash });
    } else if (command === "show_command_center") {
      await tauri.core.invoke("show_command_center");
    } else {
      throw new Error(`unsupported native action: ${command}`);
    }
    await bus.request("agent.step_result", { command, ok: true });
  } catch (error) {
    dispatch({ type: "local", text: `native action ${command}: ${String(error)}` });
    await bus.request("agent.step_result", { command, ok: false, error: String(error) }).catch(() => undefined);
  }
}

const MAX_CARDS = 4;
const MAX_LOG = 200;

function pushCard(cards: HudCard[], card: HudCard): HudCard[] {
  return [...cards.filter((existing) => existing.id !== card.id), card].slice(-MAX_CARDS);
}

function log(log: LogItem[], kind: string, text: string, ts = Date.now()): LogItem[] {
  return [...log, { ts, kind, text }].slice(-MAX_LOG);
}

export type Action =
  | { type: "status"; connected: boolean }
  | { type: "snapshot"; payload: Record<string, unknown> }
  | { type: "event"; msg: Envelope }
  | { type: "dismiss"; id: string }
  | { type: "prune"; now: number }
  | { type: "clear_annotations" }
  | { type: "local"; text: string };

export function reducer(state: RodyState, action: Action): RodyState {
  switch (action.type) {
    case "status":
      return { ...state, connected: action.connected };
    case "snapshot": {
      const personas = (action.payload["personas"] as string[] | undefined) ?? [];
      const gateway = action.payload["gateway"] as { providers_total?: number } | undefined;
      const listening = action.payload["listening"] as { mode?: string } | undefined;
      const power = action.payload["power"] as { state?: string } | undefined;
      return {
        ...state,
        personas: personas.map((id) => ({ id, name: id })),
        providerCount: gateway?.providers_total ?? state.providerCount,
        memoryCount: Number(action.payload["memory_count"] ?? state.memoryCount),
        listening: listening?.mode ?? state.listening,
        power: (power?.state as RodyState["power"]) ?? state.power,
      };
    }
    case "dismiss":
      return { ...state, cards: state.cards.filter((card) => card.id !== action.id) };
    case "prune":
      return { ...state, annotations: state.annotations.filter((item) => !item.expires_at || item.expires_at > action.now) };
    case "clear_annotations":
      return { ...state, annotations: [] };
    case "local":
      return { ...state, log: log(state.log, "local", action.text) };
    case "event":
      return applyEvent(state, action.msg);
    default:
      return state;
  }
}

function applyEvent(state: RodyState, msg: Envelope): RodyState {
  const p = msg.payload;
  switch (msg.type) {
    case "event.orb":
      return {
        ...state,
        orb: (p["state"] as RodyState["orb"]) ?? state.orb,
        note: (p["note"] as string) ?? undefined,
        log: log(state.log, "orb", String(p["state"]), msg.ts),
      };
    case "event.transcript": {
      const text = String(p["text"] ?? "");
      if (p["final"] || !text) {
        return { ...state, transcript: text, log: log(state.log, "transcript", text, msg.ts) };
      }
      return { ...state, transcript: text };
    }
    case "event.speech": {
      const phase = String(p["phase"] ?? "");
      const text = String(p["text"] ?? "");
      if (phase === "chunk" && text) {
        const card: HudCard = {
          id: `speech-${state.cards.length}-${msg.ts}`,
          kind: "voice",
          title: String(p["persona"] ?? "Rody"),
          body: text,
          persona: p["persona"] ? String(p["persona"]) : undefined,
          actions: [{ id: "dismiss", label: "تمام", intent: "dismiss" }],
        };
        return {
          ...state,
          cards: pushCard(state.cards, card),
          orb: "speaking",
          log: log(state.log, "speech", text, msg.ts),
        };
      }
      return { ...state, log: log(state.log, "speech", phase, msg.ts) };
    }
    case "event.step": {
      const step = p as unknown as StepEvent;
      const steps = state.steps.filter((existing) => !(existing.run_id === step.run_id && existing.index === step.index));
      const merged = [...steps, step].sort((a, b) => a.index - b.index);
      return {
        ...state,
        steps: merged,
        orb: step.status === "running" ? "acting" : state.orb,
        runState: step.status,
        log: log(state.log, "step", `${step.index + 1}/${step.total} ${step.action} · ${step.risk}`, msg.ts),
      };
    }
    case "event.spotlight":
      return { ...state, marks: (p["marks"] as RodyState["marks"]) ?? [] };
    case "event.annotate": {
      const clear = Boolean(p["clear"]);
      const sticky = Boolean(p["sticky"]);
      const incoming = ((p["annotations"] as RodyState["annotations"]) ?? []).map((item, index) => ({
        ...item,
        id: item.id ?? `ann-${msg.ts}-${index}`,
        expires_at: sticky ? undefined : msg.ts + (item.ttl_ms ?? 6000),
      }));
      const base = clear ? [] : state.annotations;
      return { ...state, annotations: [...base, ...incoming].slice(-200) };
    }
    case "event.proactive": {
      const card: HudCard = {
        id: String(p["nudge_id"] ?? `nudge-${msg.ts}`),
        kind: "nudge",
        title: String(p["title"] ?? "اقتراح"),
        body: String(p["body"] ?? ""),
        actions: [
          { id: "dismiss", label: "مش دلوقتي", intent: "dismiss" },
          { id: "tell", label: "قولّي", intent: "resume" },
        ],
      };
      return { ...state, cards: pushCard(state.cards, card), orb: "nudge", log: log(state.log, "nudge", String(p["title"]), msg.ts) };
    }
    case "event.observation": {
      const summary = String(p["summary"] ?? "");
      const card: HudCard | null = p["error_signature"]
        ? {
            id: `obs-${msg.ts}`,
            kind: "observation",
            title: "ملاحظة على الشاشة",
            body: summary,
            actions: [{ id: "dismiss", label: "تمام", intent: "dismiss" }],
          }
        : null;
      return {
        ...state,
        cards: card ? pushCard(state.cards, card) : state.cards,
        log: log(state.log, "observer", summary, msg.ts),
      };
    }
    case "event.yield": {
      const card: HudCard = {
        id: `yield-${msg.ts}`,
        kind: "yield",
        title: "لاحظت إنك حركت الماوس",
        body: "في مشكلة ولا تحب تعدّل خطوة؟ وقفت كل حاجة ونا مستني قرارك.",
        actions: [
          { id: "resume", label: "كمّل", intent: "resume" },
          { id: "steer", label: "عدّل الخطوة", intent: "steer" },
          { id: "abort", label: "ألغي", intent: "abort" },
        ],
      };
      return {
        ...state,
        cards: pushCard(state.cards, card),
        orb: "listening",
        runState: "paused_yield",
        log: log(state.log, "yield", String(p["reason"]), msg.ts),
      };
    }
    case "event.power": {
      const power = String(p["state"] ?? "active") as RodyState["power"];
      return {
        ...state,
        power,
        orb: power === "active" ? state.orb : "dormant",
        cards: power === "active" ? state.cards : [],
        log: log(state.log, "power", power, msg.ts),
      };
    }
    case "event.council": {
      const phase = String(p["phase"]);
      if (phase === "turn") {
        const turn = {
          persona: String(p["speaker"] ?? ""),
          name: String(p["speaker"] ?? ""),
          text: String(p["text"] ?? ""),
          mood: "neutral",
        };
        return { ...state, councilActive: true, council: [...state.council, turn], log: log(state.log, "council", turn.text, msg.ts) };
      }
      return { ...state, councilActive: phase !== "end", log: log(state.log, "council", phase, msg.ts) };
    }
    case "event.script": {
      const row: ScriptRow = {
        run_id: String(p["run_id"] ?? ""),
        name: String(p["name"] ?? ""),
        lang: String(p["lang"] ?? ""),
        status: String(p["status"] ?? ""),
        exit_code: (p["exit_code"] as number | null) ?? null,
        lines: (p["lines"] as string[]) ?? [],
      };
      const scripts = [...state.scripts.filter((s) => s.run_id !== row.run_id), row];
      return { ...state, scripts, log: log(state.log, "script", `${row.name}: ${row.status}`, msg.ts) };
    }
    case "event.memory":
      return { ...state, memoryCount: Math.max(0, state.memoryCount + (Number(p["count"]) || 0) * (String(p["op"]).includes("forgot") ? -1 : 1)), log: log(state.log, "memory", String(p["op"]), msg.ts) };
    case "event.skill":
      return { ...state, log: log(state.log, "skill", `${p["name"]}: ${p["status"]}`, msg.ts) };
    case "error":
      return {
        ...state,
        log: log(state.log, "error", String(p["message"]), msg.ts),
        cards: pushCard(state.cards, {
          id: `error-${msg.ts}`,
          kind: "error",
          title: "حصلت مشكلة",
          body: String(p["message"]),
          actions: [{ id: "dismiss", label: "تمام", intent: "dismiss" }],
        }),
      };
    case "result":
    case "hello.ack":
    case "ping":
      return state;
    default:
      return { ...state, log: log(state.log, msg.type, "", msg.ts) };
  }
}

type Send = (method: string, params?: Record<string, unknown>) => Promise<unknown>;

export default function App({ socketFactory }: { socketFactory?: SocketFactory }) {
  const [state, dispatch] = useReducer(reducer, initial);
  const [menu, setMenu] = useState(false);
  const [steering, setSteering] = useState<string | null>(null);
  const [drawing, setDrawing] = useState(false);
  const [stroke, setStroke] = useState<Array<{ x: number; y: number }>>([]);
  const [doctor, setDoctor] = useState<Record<string, unknown> | null>(null);
  const [config, setConfig] = useState<Record<string, unknown>>({});
  const [personas, setPersonas] = useState<Persona[]>([]);
  const [testResult, setTestResult] = useState("");
  const [bootstrap, setBootstrap] = useState<{ stage: string; percent: number } | null>(null);
  const [schedules, setSchedules] = useState<Array<Record<string, unknown>>>([]);
  const [remote, setRemote] = useState<{ url?: string; pin?: string; qr_svg?: string } | null>(null);
  const busRef = useRef<RodyBus | null>(null);
  const tabs = ["Mind Stream", "Plan", "Scripts", "History", "Personas", "Settings"] as const;
  const TAB_LABEL: Record<(typeof tabs)[number], string> = {
    "Mind Stream": "شايف إيه",
    Plan: "الخطة",
    Scripts: "مهام الخلفية",
    History: "السجل",
    Personas: "الطاقم",
    Settings: "الإعدادات",
  };
  const [tab, setTab] = useState<(typeof tabs)[number]>("Mind Stream");
  const [onboarded, setOnboarded] = useState(() => {
    try {
      return localStorage.getItem("rody.onboarded") === "1";
    } catch {
      return true;
    }
  });

  const params = new URLSearchParams(typeof location !== "undefined" ? location.search : "");
  const mode = params.get("window") === "command" ? "command" : "overlay";

  const send: Send = useCallback(async (method, payload = {}) => {
    if (!busRef.current) throw new Error("daemon not connected");
    return busRef.current.request(method, payload);
  }, []);

  useEffect(() => {
    let cancelled = false;
    const start = async () => {
      let cfg = shellBusConfig();
      const tauri = (window as unknown as {
        __TAURI__?: { core?: { invoke?: (cmd: string, args?: unknown) => Promise<unknown> } };
      }).__TAURI__;
      if (tauri?.core?.invoke) {
        try {
          const credentials = (await tauri.core.invoke("bus_credentials")) as { url?: string; token?: string };
          if (credentials?.token) cfg = { url: credentials.url ?? cfg.url, token: credentials.token };
        } catch {
          /* fall back to the baked dev config */
        }
      }
      if (cancelled) return;
      const bus = new RodyBus({
        url: cfg.url,
        token: cfg.token,
        factory: socketFactory,
        onMessage: (msg) => {
          if (msg.type === "event.shell_exec") {
            void runShell(msg.payload, bus, dispatch);
            return;
          }
          dispatch({ type: "event", msg });
        },
        onStatus: (connected) => dispatch({ type: "status", connected }),
      });
      busRef.current = bus;
      (window as unknown as { __RODY_BUS__?: RodyBus }).__RODY_BUS__ = bus;
      void bus.ready.then((ok) => {
        if (!ok || cancelled) return;
        void bus.request("status").then((payload) => dispatch({ type: "snapshot", payload: payload as Record<string, unknown> }));
        void bus.request("personas.list").then((payload) => {
          const list = (payload as { personas?: Persona[] }).personas;
          if (list) setPersonas(list);
        });
        void bus.request("config.get").then((payload) => {
          const cfgValue = (payload as { config?: Record<string, unknown> }).config;
          if (cfgValue) setConfig(cfgValue);
        });
      });
    };
    void start();
    return () => {
      cancelled = true;
      busRef.current?.close();
    };
  }, [socketFactory]);

  useEffect(() => {
    const timer = window.setInterval(() => dispatch({ type: "prune", now: Date.now() }), 1000);
    return () => window.clearInterval(timer);
  }, []);

  const loadSchedules = useCallback(async () => {
    try {
      const payload = (await send("cron.list")) as { schedules?: Array<Record<string, unknown>> };
      setSchedules(payload.schedules ?? []);
    } catch {
      setSchedules([]);
    }
  }, [send]);

  useEffect(() => {
    if (tab === "Settings") void loadSchedules();
  }, [tab, loadSchedules]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.ctrlKey && event.shiftKey && event.key.toLowerCase() === "d") {
        event.preventDefault();
        setDrawing((value) => !value);
        setStroke([]);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    const tauri = (window as unknown as { __TAURI__?: { core?: { invoke?: (cmd: string, args: unknown) => Promise<unknown> } } }).__TAURI__;
    if (!tauri?.core?.invoke) return;
    const collect = () => {
      const nodes = [
        document.querySelector(".orb"),
        ...Array.from(document.querySelectorAll(".hud-card, .step-strip, .power-menu, .steer-box")),
      ].filter(Boolean) as HTMLElement[];
      const regions = nodes.map((node) => {
        const rect = node.getBoundingClientRect();
        return { x: rect.x, y: rect.y, w: rect.width, h: rect.height };
      });
      void tauri.core!.invoke!("set_hit_regions", { regions }).catch(() => undefined);
    };
    collect();
    const timer = window.setInterval(collect, 900);
    return () => window.clearInterval(timer);
  }, [state.cards, state.steps, menu, steering]);

  useEffect(() => {
    const tauri = (window as unknown as {
      __TAURI__?: { event?: { listen: (name: string, handler: (event: { payload: Record<string, unknown> }) => void) => Promise<() => void> } };
    }).__TAURI__;
    if (!tauri?.event?.listen) return;
    const unlisteners: Array<() => void> = [];
    void tauri.event
      .listen("rody://yield", (event) => {
        void busRef.current?.request("agent.yield", event.payload ?? {}).catch(() => undefined);
        dispatch({ type: "local", text: `human presence: ${String(event.payload?.["reason"] ?? "yield")}` });
      })
      .then((unlisten) => unlisteners.push(unlisten))
      .catch(() => undefined);
    void tauri.event
      .listen("rody://hotkey", (event) => {
        const name = String(event.payload?.["name"] ?? "");
        if (name === "abort-all") void busRef.current?.request("agent.abort", { reason: "hotkey" }).catch(() => undefined);
        if (name === "mute") void busRef.current?.request("power.set", { state: "hibernate", by: "hotkey" }).catch(() => undefined);
        if (name === "command-bar") void busRef.current?.request("reflex.run", { text: "" }).catch(() => undefined);
      })
      .then((unlisten) => unlisteners.push(unlisten))
      .catch(() => undefined);
    void tauri.event
      .listen("rody://bootstrap", (event) => {
        setBootstrap({
          stage: String(event.payload?.["stage"] ?? "بيجهز المكوّنات…"),
          percent: Number(event.payload?.["percent"] ?? 45),
        });
      })
      .then((unlisten) => unlisteners.push(unlisten))
      .catch(() => undefined);
    void tauri.event
      .listen("rody://tray", (event) => {
        const action = String(event.payload?.["action"] ?? "");
        if (action === "sleep") void busRef.current?.request("power.set", { state: "hibernate", by: "tray" }).catch(() => undefined);
        if (action === "open" || action === "settings") window.location.search = "?window=command";
      })
      .then((unlisten) => unlisteners.push(unlisten))
      .catch(() => undefined);
    return () => unlisteners.forEach((unlisten) => unlisten());
  }, []);

  const act = useCallback(
    async (action: CardAction, card: HudCard) => {
      switch (action.intent) {
        case "dismiss":
          dispatch({ type: "dismiss", id: card.id });
          return;
        case "abort":
          await send("agent.abort", { reason: "user abort" }).catch(report);
          dispatch({ type: "dismiss", id: card.id });
          return;
        case "resume":
          await send(state.runState === "paused_yield" ? "agent.resume" : "agent.resume").catch(report);
          dispatch({ type: "dismiss", id: card.id });
          return;
        case "confirm":
          await send("agent.confirm").catch(report);
          dispatch({ type: "dismiss", id: card.id });
          return;
        case "reject":
          await send("agent.abort", { reason: "rejected rehearsal" }).catch(report);
          dispatch({ type: "dismiss", id: card.id });
          return;
        case "steer":
          setSteering(card.id);
          return;
        case "open_command_center":
          window.location.search = "?window=command";
          return;
      }
    },
    [send, state.runState],
  );

  const report = (error: unknown) => dispatch({ type: "local", text: String(error) });

  if (mode === "overlay") {
    return (
      <div className={`overlay power-${state.power} ${state.connected ? "" : "disconnected"}`} data-testid="overlay">
        <Whiteboard annotations={state.annotations} />
        <Spotlight marks={state.marks} ghost={state.orb === "acting"} />
        {drawing && (
          <svg
            className="draw-layer"
            aria-label="Draw to ask"
            onPointerDown={(event) => setStroke([{ x: event.clientX, y: event.clientY }])}
            onPointerMove={(event) => {
              if (event.buttons === 1 && stroke.length > 0) {
                setStroke((points) => [...points, { x: event.clientX, y: event.clientY }]);
              }
            }}
            onPointerUp={() => {
              if (stroke.length >= 3) {
                const xs = stroke.map((point) => point.x);
                const ys = stroke.map((point) => point.y);
                const width = window.innerWidth || 1;
                const height = window.innerHeight || 1;
                const bbox = [
                  Math.min(...xs) / width,
                  Math.min(...ys) / height,
                  (Math.max(...xs) - Math.min(...xs)) / width,
                  (Math.max(...ys) - Math.min(...ys)) / height,
                ];
                void send("vision.region", {
                  question: "إيه ده؟",
                  points: stroke.map((point) => ({ x: point.x / width, y: point.y / height })),
                  bbox,
                })
                  .then(() => dispatch({ type: "local", text: "draw-to-ask: بعت التحديد للدمون" }))
                  .catch((error) => dispatch({ type: "local", text: `draw-to-ask: ${String(error)}` }));
              }
              setStroke([]);
              setDrawing(false);
            }}
          >
            {stroke.length > 1 && (
              <path d={stroke.map((point, index) => `${index === 0 ? "M" : "L"}${point.x} ${point.y}`).join(" ")} className="draw-stroke" />
            )}
          </svg>
        )}
        {drawing && <div className="draw-hint">ارسم دايرة حوالين اللي محتاجه · Ctrl+Shift+D للخروج</div>}
        <div className="orb-dock">
          <PowerMenu
            open={menu}
            power={state.power}
            listening={state.listening}
            onSetPower={(power) => send("power.set", { state: power, by: "orb" }).catch(report)}
            onWake={() => send("power.wake", { by: "tray" }).catch(report)}
            onListening={(modeValue) => send("listening.set", { mode: modeValue }).catch(report)}
            onSnooze={(minutes) => send("listening.snooze", { minutes }).catch(report)}
          />
          <button type="button" className="board-button" aria-label="اسأل بالرسم" onClick={() => setDrawing((value) => !value)}>
            ✎
          </button>
          <Orb
            state={state.orb}
            size={Number(config["orb_size"] ?? 60)}
            power={state.power}
            note={state.note}
            onClick={() => setMenu((open) => !open)}
          />
        </div>
        <HudCards cards={state.cards} onAction={act} />
        <StepStrip
          steps={state.steps}
          runState={state.runState}
          onPause={() => send("agent.steer", { text: "اتفضل، استنيت" }).catch(report)}
          onSteer={() => setSteering("strip")}
          onAbort={() => send("agent.abort", { reason: "user abort" }).catch(report)}
        />
        {steering && (
          <form
            className="steer-box"
            onSubmit={async (event) => {
              event.preventDefault();
              const input = new FormData(event.currentTarget).get("steer");
              if (typeof input === "string" && input.trim()) {
                await send("agent.steer", { text: input }).catch(report);
                dispatch({ type: "local", text: `steered: ${input}` });
              }
              setSteering(null);
            }}
          >
            <input name="steer" placeholder="لا استنى اكتب في المربع التاني" autoFocus aria-label="Steer instruction" />
            <button type="submit">عدّل</button>
            <button type="button" onClick={() => setSteering(null)}>
              إلغاء
            </button>
          </form>
        )}
        <CouncilBubbles turns={state.council} active={state.councilActive} />
      </div>
    );
  }

  return (
    <div className="command-center" data-testid="command-center">
      <header className="cc-header">
        <div>
          <h1>
            RODY <span>· مركز التحكم</span>
          </h1>
          <p className={`conn ${state.connected ? "ok" : "off"}`}>{state.connected ? "متصل بالدمون" : "الدمون مش شغال — شغّل `rody serve`"}</p>
        </div>
        <div className="chips">
          <span className="chip">رودي: {state.orb === "acting" ? "بينفّذ" : state.orb === "listening" ? "بيسمعك" : state.orb === "thinking" ? "بيفكر" : state.orb === "speaking" ? "بيتكلم" : "مستعد"}</span>
          <span className="chip">{state.power === "active" ? "صاحي" : state.power === "hibernate" ? "في السبات" : "إيقاف كامل"}</span>
          <span className="chip">الميكروفون: {state.listening === "ambient" ? "يسمعك دايماً" : state.listening === "wake_word" ? "بالاسم بس" : "نايم"}</span>
          <span className="chip">العقل الذكي متصل</span>
          <span className="chip">{state.memoryCount} ذكرى</span>
          <button type="button" onClick={() => send("power.set", { state: "hibernate", by: "orb" }).catch(report)}>
            السبات
          </button>
          <button type="button" onClick={() => send("power.wake", { by: "tray" }).catch(report)}>
            صحوة
          </button>
        </div>
      </header>
      <nav className="cc-tabs">
        {tabs.map((name) => (
          <button key={name} type="button" data-tab={name} className={tab === name ? "active" : ""} onClick={() => setTab(name)}>
            {TAB_LABEL[name]}
          </button>
        ))}
      </nav>
      <main className="cc-main">
        {tab === "Mind Stream" && (
          <section>
            <h2>شايف إيه دلوقتي</h2>
            <ul className="mind-stream">
              {[...state.log].reverse().map((item, index) => (
                <li key={`${item.ts}-${index}`} data-kind={item.kind}>
                  <time>{new Date(item.ts).toLocaleTimeString()}</time>
                  <strong>{MIND_LABEL[item.kind] ?? "رودي"}</strong>
                  <span>{item.text}</span>
                </li>
              ))}
            </ul>
          </section>
        )}
        {tab === "Plan" && (
          <section>
            <h2>الخطة والخطوات</h2>
            <StepStrip
              steps={state.steps}
              runState={state.runState}
              onPause={() => send("agent.steer", { text: "pause" }).catch(report)}
              onSteer={() => setSteering("cc")}
              onAbort={() => send("agent.abort", { reason: "user abort" }).catch(report)}
            />
            <form
              className="inline-form"
              onSubmit={async (event) => {
                event.preventDefault();
                const goal = new FormData(event.currentTarget).get("goal");
                if (typeof goal === "string" && goal.trim()) {
                  await send("agent.start", { goal }).catch(report);
                }
              }}
            >
              <input name="goal" placeholder="قوللي عايز تعمل إيه…" aria-label="Goal" />
              <button type="submit">ابدأ خطة</button>
            </form>
          </section>
        )}
        {tab === "Scripts" && (
          <section>
            <h2>مهام في الخلفية</h2>
            <form
              className="inline-form column"
              onSubmit={async (event) => {
                event.preventDefault();
                const data = new FormData(event.currentTarget);
                await send("scripts.run", { code: data.get("code"), name: data.get("name"), lang: "python" }).catch(report);
              }}
            >
              <input name="name" placeholder="script name" aria-label="Script name" defaultValue="nightly_report" />
              <textarea name="code" rows={6} defaultValue={"print('hello from the sandbox')"} aria-label="Script code" />
              <button type="submit">شغّل مهمة</button>
            </form>
            <ul className="scripts">
              {state.scripts.map((script) => (
                <li key={script.run_id}>
                  <strong>{script.name}</strong> <span data-status={script.status}>{script.status}</span>
                  <pre>{script.lines.join("\n")}</pre>
                  {script.status === "running" && (
                    <button type="button" onClick={() => send("scripts.kill", { run_id: script.run_id }).catch(report)}>
                      Kill
                    </button>
                  )}
                </li>
              ))}
            </ul>
          </section>
        )}
        {tab === "History" && (
          <section>
            <h2>السجل</h2>
            <button type="button" onClick={() => send("history.list", { limit: 30 }).then((payload) => dispatch({ type: "local", text: JSON.stringify(payload).slice(0, 400) })).catch(report)}>
              تحديث السجل
            </button>
            <ul className="mind-stream">
              {state.log
                .filter((item) => ["task", "nudge", "script", "council", "power"].includes(item.kind))
                .map((item, index) => (
                  <li key={index}>
                    <time>{new Date(item.ts).toLocaleString()}</time>
                    <strong>{MIND_LABEL[item.kind] ?? "رودي"}</strong>
                    <span>{item.text}</span>
                  </li>
                ))}
            </ul>
          </section>
        )}
        {tab === "Personas" && (
          <section>
            <h2>الطاقم</h2>
            <PersonaStudio
              personas={personas.length ? personas : state.personas}
              onAdd={(name, role) =>
                send("personas.add", { name, role })
                  .then(() => send("personas.list"))
                  .then((payload) => setPersonas((payload as { personas: Persona[] }).personas))
                  .catch(report)
              }
              onDelete={(id) =>
                send("personas.delete", { id })
                  .then(() => send("personas.list"))
                  .then((payload) => setPersonas((payload as { personas: Persona[] }).personas))
                  .catch(report)
              }
            />
          </section>
        )}
        {tab === "Settings" && (
          <section>
            <h2>الإعدادات</h2>
            <div className="settings-grid">
              {Object.entries(config).map(([key, value]) => (
                <label key={key}>
                  <span>{SETTING_LABEL[key] ?? "خيار"}</span>
                  {typeof value === "boolean" ? (
                    <input
                      type="checkbox"
                      checked={value}
                      onChange={(event) => {
                        setConfig({ ...config, [key]: event.target.checked });
                        send("config.update", { key, value: event.target.checked }).catch(report);
                      }}
                    />
                  ) : (
                    <input
                      type={typeof value === "number" ? "number" : "text"}
                      value={String(value)}
                      onChange={(event) => setConfig({ ...config, [key]: event.target.value })}
                      onBlur={(event) => send("config.update", { key, value: event.target.value }).catch(report)}
                    />
                  )}
                </label>
              ))}
              <button type="button" onClick={() => send("doctor.run").then((payload) => setDoctor(payload as Record<string, unknown>)).catch(report)}>
                فحص ذكي للجهاز
              </button>
              <button type="button" onClick={() => send("config.get").then((payload) => setConfig((payload as { config: Record<string, unknown> }).config)).catch(report)}>
                تحديث الإعدادات
              </button>
            </div>
            <h3>الموبايل</h3>
            <div className="remote-card">
              {!remote ? (
                <button
                  type="button"
                  onClick={() =>
                    send("remote.info")
                      .then((payload) => setRemote(payload as { url?: string; pin?: string; qr_svg?: string }))
                      .catch(report)
                  }
                >
                  شغّل التحكم من الموبايل
                </button>
              ) : (
                <>
                  <div className="remote-qr" dangerouslySetInnerHTML={{ __html: remote.qr_svg ?? "" }} />
                  <div className="remote-meta">
                    <strong>PIN: {remote.pin}</strong>
                    <code>{remote.url}</code>
                    <span>امسح الكود بالموبايل، وادخل الـ PIN. كل حاجة بتقفل تلقائياً لو الرقم غلط.</span>
                  </div>
                </>
              )}
            </div>
            <h3>المواعيد والمهام المؤجلة</h3>
            <ul className="schedules">
              {schedules.length === 0 && <li className="empty">مفيش مواعيد لسه — قول «فكرني بعد نص ساعة…» أو أضف موعد تحت.</li>}
              {schedules.map((entry) => {
                const spec = (entry.spec as Record<string, unknown>) ?? {};
                const kind = String(spec["kind"] ?? "interval");
                const next = Number(entry.next_run_ms ?? 0);
                return (
                  <li key={String(entry.id)}>
                    <div>
                      <strong>{String(entry.name ?? "موعد")}</strong>
                      <span className="schedule-kind">
                        {kind === "once" ? "مرة واحدة" : kind === "daily" ? "كل يوم" : kind === "weekly" ? "كل أسبوع" : "متكرر"}
                        {entry.enabled === false ? " · اتشغّل" : next ? ` · ${new Date(next).toLocaleString("ar-EG")}` : ""}
                      </span>
                    </div>
                    <div className="schedule-actions">
                      <button
                        type="button"
                        onClick={() => send("cron.run", { id: entry.id }).then(() => loadSchedules()).catch(report)}
                      >
                        شغّل الآن
                      </button>
                      <button
                        type="button"
                        className="danger"
                        onClick={() => send("cron.remove", { id: entry.id }).then(() => loadSchedules()).catch(report)}
                      >
                        حذف
                      </button>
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
                await send("cron.add", {
                  name: data.get("name"),
                  schedule: data.get("schedule"),
                  command: `say:${String(data.get("command") ?? "")}`,
                })
                  .then(() => loadSchedules())
                  .catch(report);
                event.currentTarget.reset();
              }}
            >
              <input name="name" placeholder="اسم الموعد" aria-label="Schedule name" />
              <input name="schedule" placeholder="فكرني بعد نص ساعة / كل يوم 9 الصبح" aria-label="Schedule when" />
              <input name="command" placeholder="هقولك إيه؟" aria-label="Schedule message" />
              <button type="submit">أضف موعد</button>
            </form>
            {doctor && (
              <div className="doctor">
                <p>{(doctor as { recommended_profile?: string }).recommended_profile === "high-vram"
                  ? "جهازك جاهز للأداء العالي — الصوت والرؤية محليين."
                  : (doctor as { recommended_profile?: string }).recommended_profile === "cpu-gaming-lite"
                    ? "هشتغل بوضع خفيف عشان أسيب كارت الشاشة للألعاب."
                    : "الوضع المتوازن مُفعّل — سرعة جيدة من غير ما يزحم الجهاز."}</p>
                {((doctor as { checks?: Array<{ name: string; status: string; detail: string }> }).checks ?? []).map((check) => (
                  <div key={check.name} className={`check check-${check.status}`}>
                    <span>{check.status === "ok" ? "✓" : check.status === "warn" ? "!" : "×"}</span>
                    <span>{(DOCTOR_LABEL[check.name] ?? (check.name.startsWith("pkg:") ? "مكوّن إضافي" : "فحص"))}</span>
                  </div>
                ))}
              </div>
            )}
          </section>
        )}
      </main>
      {!onboarded && (
        <Onboarding
          doctor={doctor as { summary?: Record<string, number>; recommended_profile?: string } | null}
          testResult={testResult}
          onDoctor={() => send("doctor.run").then((payload) => setDoctor(payload as Record<string, unknown>)).catch(report)}
          onTestRoute={() =>
            send("chat.send", { text: "ping", role: "fast_voice", max_tokens: 16 })
              .then((payload) => setTestResult(JSON.stringify(payload).slice(0, 300)))
              .catch((error) => setTestResult(String(error)))
          }
          onSetting={(key, value) => {
            setConfig({ ...config, [key]: value });
            send("config.update", { key, value }).catch(report);
          }}
          onConnect={(provider, key) => {
            void send("provider.set_key", { provider, key })
              .then(() => setTestResult("اتحفظ المفتاح ✓"))
              .catch((error) => setTestResult(String(error)));
          }}
          bootstrap={bootstrap}
          onBootstrap={() => {
            const tauri = (window as unknown as { __TAURI__?: { core?: { invoke?: (cmd: string, args?: unknown) => Promise<unknown> } } }).__TAURI__;
            if (!tauri?.core?.invoke) {
              setBootstrap({ stage: "التجهيز متاح في نسخة سطح المكتب", percent: 100 });
              return;
            }
            setBootstrap({ stage: "بيجهز المكوّنات…", percent: 10 });
            void tauri.core.invoke("bootstrap_runtime").catch((error) => setBootstrap({ stage: String(error), percent: 100 }));
          }}
          onDone={() => {
            try {
              localStorage.setItem("rody.onboarded", "1");
            } catch {
              /* private mode */
            }
            setOnboarded(true);
          }}
        />
      )}
    </div>
  );
}
