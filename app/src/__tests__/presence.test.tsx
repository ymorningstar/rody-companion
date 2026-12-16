import { act, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App";

type Handler = (event: { payload: Record<string, unknown> }) => void;

function installTauri() {
  const invoke = vi.fn(async (_cmd: string, _args?: unknown) => undefined);
  const listeners: Record<string, Handler> = {};
  (window as unknown as { __TAURI__?: unknown }).__TAURI__ = {
    core: { invoke },
    event: {
      listen: vi.fn(async (name: string, handler: Handler) => {
        listeners[name] = handler;
        return () => undefined;
      }),
    },
  };
  return { invoke, listeners };
}

function fakeSocket() {
  const socket = {
    sent: [] as string[],
    send(data: string) {
      this.sent.push(data);
    },
    close() {},
    onopen: null as ((ev: unknown) => void) | null,
    onclose: null as ((ev: unknown) => void) | null,
    onmessage: null as ((ev: { data: unknown }) => void) | null,
  };
  return socket;
}

const stepEvent = (status: string, index = 0) => ({
  data: JSON.stringify({
    v: 1,
    ts: 1,
    type: "event.step",
    payload: { run_id: "r1", index, total: 2, action: "click", risk: "green", status },
  }),
});

afterEach(() => {
  delete (window as unknown as { __TAURI__?: unknown }).__TAURI__;
  window.history.replaceState({}, "", "/");
});

describe("presence gating", () => {
  it("enables presence only for an active overlay run and ignores idle yields", async () => {
    const { invoke, listeners } = installTauri();
    const socket = fakeSocket();
    render(<App socketFactory={() => socket} />);
    await waitFor(() => expect(socket.onmessage).toBeTruthy());

    await waitFor(() =>
      expect(invoke).toHaveBeenCalledWith("presence_enabled", { enabled: false }),
    );
    expect(listeners["rody://yield"]).toBeTruthy();

    // Idle human motion: no daemon request.
    act(() => listeners["rody://yield"]({ payload: { reason: "mouse_movement" } }));
    expect(socket.sent.some((item) => item.includes("agent.yield"))).toBe(false);

    // A running step turns presence on.
    act(() => socket.onmessage?.(stepEvent("running")));
    await waitFor(() =>
      expect(invoke).toHaveBeenCalledWith("presence_enabled", { enabled: true }),
    );
    act(() => listeners["rody://yield"]({ payload: { reason: "mouse_movement" } }));
    expect(socket.sent.some((item) => item.includes("agent.yield"))).toBe(true);

    // Completion turns it off and further yields are ignored.
    const sentBefore = socket.sent.filter((item) => item.includes("agent.yield")).length;
    act(() => socket.onmessage?.(stepEvent("done", 1)));
    await waitFor(() => {
      const presenceCalls = invoke.mock.calls.filter(([cmd]) => cmd === "presence_enabled");
      expect(presenceCalls.at(-1)).toEqual(["presence_enabled", { enabled: false }]);
    });
    act(() => listeners["rody://yield"]({ payload: { reason: "mouse_movement" } }));
    expect(socket.sent.filter((item) => item.includes("agent.yield")).length).toBe(sentBefore);
  });

  it("does not register a yield listener in the command window", async () => {
    window.history.replaceState({}, "", "/?window=command");
    const { listeners } = installTauri();
    render(<App socketFactory={fakeSocket} />);
    await waitFor(() => expect(listeners["rody://tray"]).toBeTruthy());
    expect(listeners["rody://yield"]).toBeUndefined();
  });
});
