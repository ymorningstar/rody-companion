export type OrbState = "dormant" | "listening" | "thinking" | "speaking" | "acting" | "nudge";
export type PowerState = "active" | "hibernate" | "full_pause";
export type Risk = "green" | "yellow" | "red";
export type StepStatus = "pending" | "running" | "done" | "skipped" | "failed" | "yielded";

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface Envelope {
  v: number;
  id?: string;
  ts: number;
  type: string;
  payload: Record<string, unknown>;
}

export interface StepEvent {
  run_id: string;
  index: number;
  total: number;
  action: string;
  rationale: string;
  risk: Risk;
  status: StepStatus;
  mark?: number;
  error?: string;
}

export interface Mark {
  id: number;
  rect: Rect;
  label: string;
  role: string;
}

export interface CouncilTurn {
  persona: string;
  name: string;
  text: string;
  mood: string;
}

export interface Persona {
  id: string;
  name: string;
  gender?: string;
  role_specialty?: string;
  personality_prompt?: string;
  color?: string;
  humor_dial?: number;
  voice?: Record<string, Record<string, unknown>>;
}

export interface CardAction {
  id: string;
  label: string;
  intent: "resume" | "steer" | "abort" | "dismiss" | "confirm" | "reject" | "open_command_center";
}

export interface HudCard {
  id: string;
  kind: "voice" | "nudge" | "yield" | "observation" | "ghost" | "error";
  title: string;
  body: string;
  persona?: string;
  risk?: Risk;
  actions: CardAction[];
}

export interface ScriptRow {
  run_id: string;
  name: string;
  lang: string;
  status: string;
  exit_code?: number | null;
  lines: string[];
}

export interface LogItem {
  ts: number;
  kind: string;
  text: string;
}

export interface RodyState {
  connected: boolean;
  orb: OrbState;
  note?: string;
  power: PowerState;
  listening: string;
  transcript: string;
  steps: StepEvent[];
  marks: Mark[];
  cards: HudCard[];
  council: CouncilTurn[];
  councilActive: boolean;
  scripts: ScriptRow[];
  log: LogItem[];
  personas: Persona[];
  providerCount: number;
  memoryCount: number;
  runState?: string;
  ghostText?: string;
}
