import { describe, expect, it, vi } from "vitest";
import { RodyBus } from "../bus";
import type { Envelope } from "../types";

type FakeSocket = {
  sent: string[];
  send(data: string): void;
  close(): void;
  onopen: ((ev: unknown) => void) | null;
  onclose: ((ev: unknown) => void) | null;
  onmessage: ((ev: { data: unknown }) => void) | null;
};

function fakeSocket(): FakeSocket {
  return {
    sent: [],
    send(data) {
      this.sent.push(data);
    },
    close() {},
    onopen: null,
    onclose: null,
    onmessage: null,
  };
}

const envelope = (msg: Envelope) => ({ data: JSON.stringify(msg) });

describe("RodyBus error routing", () => {
  it("rejects a handled RPC error without forwarding it to the HUD", async () => {
    const socket = fakeSocket();
    const onMessage = vi.fn();
    const bus = new RodyBus({
      url: "ws://127.0.0.1:1",
      token: "t",
      factory: () => socket,
      onMessage,
      onStatus: () => undefined,
    });
    socket.onopen?.({});
    const pending = bus.request("agent.yield", { reason: "mouse_movement" });
    const error: Envelope = {
      v: 1,
      id: "req-1",
      ts: 2,
      type: "error",
      payload: { code: 4040, message: "no active run" },
    };
    socket.onmessage?.(envelope(error));
    await expect(pending).rejects.toThrow("no active run");
    expect(onMessage).not.toHaveBeenCalled();
  });

  it("still shows unsolicited push errors that no request owns", () => {
    const socket = fakeSocket();
    const onMessage = vi.fn();
    new RodyBus({
      url: "ws://127.0.0.1:1",
      token: "t",
      factory: () => socket,
      onMessage,
      onStatus: () => undefined,
    });
    const push: Envelope = { v: 1, ts: 3, type: "error", payload: { code: 5500, message: "push failure" } };
    socket.onmessage?.(envelope(push));
    expect(onMessage).toHaveBeenCalledWith(push);
  });
});
