import type {
  CouncilTurn,
  Envelope,
  HudCard,
  LogItem,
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

export const MAX_CARDS = 4;
export const MAX_LOG = 200;

export function pushCard(cards: HudCard[], card: HudCard): HudCard[] {
  return [...cards.filter((existing) => existing.id !== card.id), card].slice(-MAX_CARDS);
}

export function log(log: LogItem[], kind: string, text: string, ts = Date.now()): LogItem[] {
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
          actions: [{ id: "dismiss", label: "ok", intent: "dismiss" }],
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
      const kind = String(p["kind"] ?? "nudge");
      const actions = (p["actions"] as HudCard["actions"] | undefined) ?? [
        { id: "dismiss", label: "not now", intent: "dismiss" },
        { id: "tell", label: "tell me", intent: "resume" },
      ];
      const card: HudCard = {
        id: String(p["nudge_id"] ?? `nudge-${msg.ts}`),
        kind: (["voice", "nudge", "yield", "observation", "ghost", "error", "handoff"] as const).includes(
          kind as HudCard["kind"],
        )
          ? (kind as HudCard["kind"])
          : "nudge",
        title: String(p["title"] ?? "Suggestion"),
        body: String(p["body"] ?? ""),
        risk: p["risk"] as HudCard["risk"],
        actions,
      };
      const runState = kind === "handoff" ? "paused_handoff" : state.runState;
      return { ...state, cards: pushCard(state.cards, card), orb: "nudge", runState, log: log(state.log, kind === "handoff" ? "yield" : "nudge", card.title, msg.ts) };
    }
    case "event.observation": {
      const summary = String(p["summary"] ?? "");
      const card: HudCard | null = p["error_fingerprint"]
        ? {
            id: `obs-${msg.ts}`,
            kind: "observation",
            title: "Screen note",
            body: summary,
            actions: [{ id: "dismiss", label: "ok", intent: "dismiss" }],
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
        title: "Paused for you",
        body: "I stopped and I'm waiting for your call.",
        actions: [
          { id: "resume", label: "continue", intent: "resume" },
          { id: "steer", label: "edit step", intent: "steer" },
          { id: "abort", label: "abort", intent: "abort" },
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
        const turn: CouncilTurn = {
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
      const existing = state.scripts.find((script) => script.run_id === row.run_id);
      const nextRow = existing && row.status === "running" ? { ...row, lines: [...existing.lines, ...row.lines].slice(-400) } : row;
      const scripts = [...state.scripts.filter((s) => s.run_id !== row.run_id), nextRow];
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
          title: "Something went wrong",
          body: String(p["message"]),
          actions: [{ id: "dismiss", label: "ok", intent: "dismiss" }],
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
