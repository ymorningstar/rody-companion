import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import App, { reducer, initial, type Action } from "../App";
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
} from "../components";
import type { Envelope, HudCard, Mark, StepEvent } from "../types";

const step = (overrides: Partial<StepEvent> = {}): StepEvent => ({
  run_id: "r1",
  index: 0,
  total: 3,
  action: "click",
  rationale: "افتح البحث",
  risk: "green",
  status: "running",
  mark: 4,
  ...overrides,
});

const envelope = (type: string, payload: Record<string, unknown>, ts = 1000): Envelope => ({
  v: 1,
  ts,
  type,
  payload,
});

describe("Orb", () => {
  it("renders every state with an accessible label", () => {
    for (const state of ["dormant", "listening", "thinking", "speaking", "acting", "nudge"] as const) {
      const { unmount } = render(<Orb state={state} size={60} power="active" />);
      expect(screen.getByRole("button")).toHaveAttribute("aria-label", expect.stringContaining(state));
      unmount();
    }
  });

  it("shrinks to a sleeping dot under hibernate", () => {
    const { container } = render(<Orb state="dormant" size={60} power="hibernate" />);
    expect(container.querySelector(".orb")).toHaveClass("orb-hibernate");
    expect(container.querySelector(".orb-sleep")).toBeInTheDocument();
  });

  it("is clickable for the power menu", async () => {
    const onClick = vi.fn();
    render(<Orb state="dormant" size={60} power="active" onClick={onClick} />);
    await userEvent.click(screen.getByRole("button"));
    expect(onClick).toHaveBeenCalledOnce();
  });
});

describe("HudCards", () => {
  it("renders cards and dispatches actions", async () => {
    const card: HudCard = {
      id: "y1",
      kind: "yield",
      title: "لاحظت إنك حركت الماوس",
      body: "في مشكلة ولا تحب تعدّل خطوة؟",
      actions: [
        { id: "resume", label: "كمّل", intent: "resume" },
        { id: "abort", label: "ألغي", intent: "abort" },
      ],
    };
    const onAction = vi.fn();
    render(<HudCards cards={[card]} onAction={onAction} />);
    expect(screen.getByText("لاحظت إنك حركت الماوس")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "كمّل" }));
    expect(onAction).toHaveBeenCalledWith(card.actions[0], card);
  });
});

describe("StepStrip", () => {
  it("shows the active step and wires pause/steer/abort", async () => {
    const onPause = vi.fn();
    const onSteer = vi.fn();
    const onAbort = vi.fn();
    render(
      <StepStrip
        steps={[step({ index: 0, status: "done" }), step({ index: 1, action: "type", rationale: "اكتب الاستعلام" })]}
        runState="step"
        onPause={onPause}
        onSteer={onSteer}
        onAbort={onAbort}
      />,
    );
    expect(screen.getByText(/Step 2\/3/)).toBeInTheDocument();
    expect(screen.getByText("type")).toBeInTheDocument();
    expect(screen.getByText(/Element 4/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /pause/i }));
    await userEvent.click(screen.getByRole("button", { name: /steer/i }));
    await userEvent.click(screen.getByRole("button", { name: /abort/i }));
    expect(onPause).toHaveBeenCalledOnce();
    expect(onSteer).toHaveBeenCalledOnce();
    expect(onAbort).toHaveBeenCalledOnce();
  });

  it("renders nothing without a plan", () => {
    const { container } = render(
      <StepStrip steps={[]} onPause={() => {}} onSteer={() => {}} onAbort={() => {}} />,
    );
    expect(container).toBeEmptyDOMElement();
  });
});

describe("Spotlight", () => {
  it("draws one bracket group per mark", () => {
    const marks: Mark[] = [
      { id: 1, rect: { x: 10, y: 20, w: 100, h: 40 }, label: "Search", role: "edit" },
      { id: 2, rect: { x: 120, y: 200, w: 80, h: 30 }, label: "Go", role: "button" },
    ];
    const { container } = render(<Spotlight marks={marks} ghost />);
    expect(container.querySelectorAll(".spot-bracket")).toHaveLength(2);
    expect(container.querySelector("svg")).toHaveAttribute("data-ghost", "true");
    expect(screen.getByText("1")).toBeInTheDocument();
  });
});

describe("PowerMenu", () => {
  it("fires power, listening and snooze intents", async () => {
    const onSetPower = vi.fn();
    const onWake = vi.fn();
    const onListening = vi.fn();
    const onSnooze = vi.fn();
    const onOpenCenter = vi.fn();
    render(
      <PowerMenu
        open
        power="active"
        listening="wake_word"
        onSetPower={onSetPower}
        onWake={onWake}
        onListening={onListening}
        onSnooze={onSnooze}
        onOpenCenter={onOpenCenter}
      />,
    );
    await userEvent.click(screen.getByRole("menuitem", { name: /Listen all the time/ }));
    await userEvent.click(screen.getByRole("menuitem", { name: /Quiet for 30/ }));
    await userEvent.click(screen.getByRole("menuitem", { name: /Sleep mode/ }));
    await userEvent.click(screen.getByRole("menuitem", { name: /Full pause/ }));
    expect(onListening).toHaveBeenCalledWith("ambient");
    expect(onSnooze).toHaveBeenCalledWith(30);
    expect(onSetPower).toHaveBeenNthCalledWith(1, "hibernate");
    expect(onSetPower).toHaveBeenNthCalledWith(2, "full_pause");
    expect(onWake).not.toHaveBeenCalled();
  });
});

describe("CouncilBubbles", () => {
  it("renders colour-coded turns", () => {
    const { container } = render(
      <CouncilBubbles
        active
        turns={[
          { persona: "rody", name: "Rody", text: "أرشح TS", mood: "playful" },
          { persona: "ahmed", name: "Ahmed", text: "أرشح Rust للجزء الحرج", mood: "serious" },
        ]}
      />,
    );
    expect(container.querySelectorAll(".bubble")).toHaveLength(2);
    expect(screen.getByText("Ahmed")).toBeInTheDocument();
  });
});

describe("Onboarding", () => {
  it("walks the four steps and completes", async () => {
    const onDone = vi.fn();
    const onSetting = vi.fn();
    render(
      <Onboarding onDone={onDone} onSetting={onSetting} doctor={null} onDoctor={() => {}} onTestRoute={() => {}} testResult="" />,
    );
    expect(screen.getByText(/Language & voice/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Interface: Arabic" }));
    expect(onSetting).toHaveBeenCalledWith("ui_language", "ar");
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText(/The brain/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByRole("heading", { name: /Style & privacy/ })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Let's begin" }));
    expect(onDone).toHaveBeenCalledOnce();
  });
});

describe("Onboarding guidance", () => {
  it("shows the active choices and can skip straight to Settings", async () => {
    localStorage.clear();
    const onDone = vi.fn();
    const onSetting = vi.fn();
    render(
      <Onboarding
        onDone={onDone}
        onSetting={onSetting}
        config={{ ui_language: "en", speech_language: "en", listening_mode: "wake_word" }}
        doctor={null}
        onDoctor={() => {}}
        onTestRoute={() => {}}
        testResult=""
      />,
    );
    const english = screen.getByRole("button", { name: "Interface: English" });
    expect(english).toHaveClass("primary");
    expect(english).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Interface: Arabic" })).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByText(/floating desktop companion/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Skip setup" }));
    expect(onDone).toHaveBeenCalledWith("skip");
  });
});

describe("window routing", () => {
  it("opens the real command window from the overlay without navigating it", async () => {
    const invoke = vi.fn(async () => undefined);
    const listeners: Record<string, (event: { payload: Record<string, unknown> }) => void> = {};
    (window as unknown as { __TAURI__?: unknown }).__TAURI__ = {
      core: { invoke },
      event: {
        listen: vi.fn(async (name: string, handler: (event: { payload: Record<string, unknown> }) => void) => {
          listeners[name] = handler;
          return () => undefined;
        }),
      },
    };
    localStorage.clear();
    const socketFactory = () => ({ send: () => undefined, close: () => undefined, onopen: null, onclose: null, onmessage: null });
    render(<App socketFactory={socketFactory} />);
    expect(document.documentElement.dataset.window).toBe("overlay");
    await waitFor(() => expect(listeners["rody://tray"]).toBeTruthy());
    await act(async () => {
      listeners["rody://tray"]({ payload: { action: "open" } });
    });
    expect(invoke).toHaveBeenCalledWith("show_command_center");
    expect(window.location.search).toBe("");
    delete (window as unknown as { __TAURI__?: unknown }).__TAURI__;
  });
});

describe("PersonaStudio", () => {
  it("adds a custom persona", async () => {
    const onAdd = vi.fn();
    render(
      <PersonaStudio
        personas={[{ id: "rody", name: "Rody", role_specialty: "co-pilot", color: "#38e1ff" }]}
        onAdd={onAdd}
        onDelete={() => {}}
      />,
    );
    await userEvent.type(screen.getByLabelText("Persona name"), "Salma");
    await userEvent.type(screen.getByLabelText("Specialty"), "QA");
    await userEvent.click(screen.getByRole("button", { name: /Add to the crew/ }));
    expect(onAdd).toHaveBeenCalledWith("Salma", "QA");
  });
});

describe("reducer", () => {
  const dispatch = (state = initial, actions: Action[]) => actions.reduce(reducer, state);

  it("moves the orb through speech and acting steps", () => {
    let state = dispatch(initial, [{ type: "event", msg: envelope("event.orb", { state: "listening" }) }]);
    expect(state.orb).toBe("listening");
    state = reducer(state, { type: "event", msg: envelope("event.speech", { phase: "chunk", text: "تمام يا يوسف", persona: "rody" }, 2000) });
    expect(state.orb).toBe("speaking");
    expect(state.cards[0].kind).toBe("voice");
    state = reducer(state, { type: "event", msg: envelope("event.step", { ...step({ status: "running" }) }, 3000) });
    expect(state.orb).toBe("acting");
    expect(state.steps).toHaveLength(1);
  });

  it("yield pauses with resumable actions and hibernate clears the HUD", () => {
    let state = reducer(initial, {
      type: "event",
      msg: envelope("event.yield", { run_id: "r1", reason: "mouse_movement", displacement_px: 31 }),
    });
    expect(state.runState).toBe("paused_yield");
    expect(state.cards[0].actions.map((a) => a.intent)).toEqual(["resume", "steer", "abort"]);
    state = reducer(state, { type: "event", msg: envelope("event.power", { state: "hibernate", by: "voice" }, 4000) });
    expect(state.power).toBe("hibernate");
    expect(state.orb).toBe("dormant");
    expect(state.cards).toEqual([]);
  });

  it("collects council turns and updates scripts in place", () => {
    let state = reducer(initial, {
      type: "event",
      msg: envelope("event.council", { phase: "turn", speaker: "ahmed", text: "أرشح Rust" }),
    });
    expect(state.council[0].persona).toBe("ahmed");
    state = reducer(state, {
      type: "event",
      msg: envelope("event.script", { run_id: "s1", name: "report", lang: "python", status: "running", lines: [] }, 5000),
    });
    state = reducer(state, {
      type: "event",
      msg: envelope("event.script", { run_id: "s1", name: "report", lang: "python", status: "done", exit_code: 0, lines: ["ok"] }, 6000),
    });
    expect(state.scripts).toHaveLength(1);
    expect(state.scripts[0].status).toBe("done");
  });

  it("dismisses cards by id and caps the stack", () => {
    let state = initial;
    for (let index = 0; index < 6; index += 1) {
      state = reducer(state, {
        type: "event",
        msg: envelope("event.proactive", { nudge_id: `n${index}`, title: `t${index}`, body: "b" }, 7000 + index),
      });
    }
    expect(state.cards.length).toBeLessThanOrEqual(4);
    const id = state.cards[0].id;
    state = reducer(state, { type: "dismiss", id });
    expect(state.cards.some((card) => card.id === id)).toBe(false);
  });
});


describe("Whiteboard", () => {
  it("renders every primitive with the animated stroke class", () => {
    const { container } = render(
      <Whiteboard
        annotations={[
          { shape: "arrow", from: { x: 600, y: 400 }, to: { x: 420, y: 210 }, color: "#38e1ff", animate_draw_ms: 300 },
          { shape: "circle", center: { x: 500, y: 220 }, r: 44, color: "#ffb45c" },
          { shape: "underline", from: { x: 100, y: 300 }, to: { x: 260, y: 300 } },
          { shape: "box", rect: { x: 20, y: 20, w: 120, h: 60 } },
          { shape: "freehand", points: [{ x: 1, y: 2 }, { x: 40, y: 50 }, { x: 90, y: 20 }] },
          { shape: "callout", pos: { x: 430, y: 150 }, text: "ده مربع البحث", step_num: 2, color: "#7ef2a8" },
        ]}
      />,
    );
    expect(container.querySelectorAll('[data-shape="arrow"]')).toHaveLength(1);
    expect(container.querySelectorAll('[data-shape="circle"]')).toHaveLength(1);
    expect(container.querySelectorAll('[data-shape="box"]')).toHaveLength(1);
    expect(container.querySelectorAll(".wb-draw").length).toBeGreaterThanOrEqual(5);
    expect(screen.getByText("ده مربع البحث")).toBeInTheDocument();
    expect(screen.getByText("2")).toBeInTheDocument();
    expect(screen.getByLabelText("Rody whiteboard")).toBeInTheDocument();
  });

  it("renders nothing for an empty board", () => {
    const { container } = render(<Whiteboard annotations={[]} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("whiteboard reducer", () => {
  it("adds annotate batches, honours clear and expires by ttl", () => {
    let state = reducer(initial, {
      type: "event",
      msg: envelope("event.annotate", {
        annotations: [
          { shape: "arrow", from: { x: 1, y: 2 }, to: { x: 3, y: 4 }, ttl_ms: 1000 },
          { shape: "callout", pos: { x: 5, y: 6 }, text: "بص هنا", ttl_ms: 1000 },
        ],
        clear: false,
        sticky: false,
      }, 1000),
    });
    expect(state.annotations).toHaveLength(2);
    expect(state.annotations[0].expires_at).toBe(2000);
    state = reducer(state, { type: "prune", now: 2500 });
    expect(state.annotations).toHaveLength(0);
    state = reducer(state, {
      type: "event",
      msg: envelope("event.annotate", { annotations: [{ shape: "circle", center: { x: 9, y: 9 }, r: 5 }], sticky: true }, 3000),
    });
    expect(state.annotations[0].expires_at).toBeUndefined();
    state = reducer(state, {
      type: "event",
      msg: envelope("event.annotate", { annotations: [], clear: true }, 4000),
    });
    expect(state.annotations).toHaveLength(0);
  });
});
