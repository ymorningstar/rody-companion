import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { QuickCommand } from "../QuickCommand";
import { dirFor, normalizeLang, t } from "../i18n";
import { initial, reducer } from "../state";
import type { Envelope } from "../types";

const envelope = (type: string, payload: Record<string, unknown>, ts = 1000): Envelope => ({ v: 1, ts, type, payload });

describe("i18n", () => {
  it("ships English first with a full Arabic alternative", () => {
    expect(normalizeLang(undefined)).toBe("en");
    expect(normalizeLang("ar")).toBe("ar");
    expect(normalizeLang("ar-EG")).toBe("ar");
    expect(dirFor("en")).toBe("ltr");
    expect(dirFor("ar")).toBe("rtl");
    expect(t("en", "settings.mobile")).toBe("Mobile");
    expect(t("ar", "settings.mobile")).toBe("الموبايل");
    expect(t("en", "step.label", { index: 2, total: 3 })).toBe("Step 2/3");
    expect(t("en", "missing.key")).toBe("missing.key");
  });

  it("renders the QR-safe handoff card from the bus", () => {
    const state = reducer(initial, {
      type: "event",
      msg: envelope("event.proactive", {
        kind: "handoff",
        nudge_id: "h1",
        title: "I need you for a moment",
        body: "Finish the login yourself.",
        actions: [
          { id: "open", label: "Open Watch", intent: "open_command_center" },
          { id: "handback", label: "Hand Back to Rody", intent: "hand_back" },
        ],
      }),
    });
    expect(state.runState).toBe("paused_handoff");
    expect(state.cards[0].kind).toBe("handoff");
    expect(state.cards[0].actions.map((action) => action.intent)).toEqual(["open_command_center", "hand_back"]);
  });

  it("ticks script output into one growing row instead of duplicating", () => {
    let state = reducer(initial, {
      type: "event",
      msg: envelope("event.script", { run_id: "s1", name: "job", lang: "python", status: "running", lines: ["one"] }, 1),
    });
    state = reducer(state, {
      type: "event",
      msg: envelope("event.script", { run_id: "s1", name: "job", lang: "python", status: "running", lines: ["two"] }, 2),
    });
    expect(state.scripts).toHaveLength(1);
    expect(state.scripts[0].lines).toEqual(["one", "two"]);
  });
});

describe("QuickCommand", () => {
  it("runs a reflex first and falls back to chat", async () => {
    const send = vi.fn(async (method: string) => (method === "reflex.run" ? { matched: false } : { text: "ok" }));
    const onClose = vi.fn();
    render(<QuickCommand open onClose={onClose} send={send} />);
    await userEvent.type(screen.getByRole("dialog").querySelector("input")!, "open spotify");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(send).toHaveBeenNthCalledWith(1, "reflex.run", { text: "open spotify" });
    expect(send).toHaveBeenNthCalledWith(2, "chat.send", { text: "open spotify", role: "fast_voice" });
  });

  it("does not call the model when a reflex matched", async () => {
    const send = vi.fn(async () => ({ matched: true }));
    render(<QuickCommand open onClose={() => {}} send={send} />);
    await userEvent.type(screen.getByRole("dialog").querySelector("input")!, "sleep mode");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(send).toHaveBeenCalledTimes(1));
  });
});
