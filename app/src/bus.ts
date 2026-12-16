import type { Envelope } from "./types";

type SocketLike = {
  send(data: string): void;
  close(): void;
  onopen: ((ev: unknown) => void) | null;
  onclose: ((ev: unknown) => void) | null;
  onmessage: ((ev: { data: unknown }) => void) | null;
};

export type SocketFactory = (url: string) => SocketLike | null;

export interface BusOptions {
  url: string;
  token: string;
  onMessage: (msg: Envelope) => void;
  onStatus: (connected: boolean) => void;
  factory?: SocketFactory;
}

let counter = 0;

/**
 * Authenticated localhost client for the Rody daemon.
 *
 * The token is handed to the shell by Tauri (`window.__RODY__`) or, in a plain
 * browser, read from a Vite env var. A closed socket retries the same token;
 * the daemon closes with 4401 forever if the token is wrong.
 */
export class RodyBus {
  private socket: SocketLike | null = null;
  private readonly pending = new Map<string, { resolve: (v: unknown) => void; reject: (e: Error) => void }>();
  private closedByUser = false;
  private readonly factory: SocketFactory;
  private resolveReady: (ok: boolean) => void = () => undefined;
  readonly ready: Promise<boolean>;

  constructor(private readonly opts: BusOptions) {
    this.factory =
      opts.factory ??
      ((url: string) => {
        if (typeof WebSocket === "undefined") return null;
        return new WebSocket(url) as unknown as SocketLike;
      });
    this.ready = new Promise((resolve) => {
      this.resolveReady = resolve;
    });
    this.attach();
  }

  private attach() {
    const socket = this.factory(this.opts.url);
    this.socket = socket;
    if (!socket) {
      this.opts.onStatus(false);
      this.resolveReady(false);
      return;
    }
    socket.onopen = () => {
      this.push({
        v: 1,
        ts: Date.now(),
        type: "hello",
        payload: { token: this.opts.token, protocol: 1, client: "rody-shell", version: "0.1.0" },
      });
    };
    socket.onclose = () => {
      this.opts.onStatus(false);
      for (const [, waiter] of this.pending) waiter.reject(new Error("bus closed"));
      this.pending.clear();
      if (!this.closedByUser) {
        setTimeout(() => {
          if (!this.closedByUser) this.attach();
        }, 2000);
      }
    };
    socket.onmessage = (event) => {
      let msg: Envelope;
      try {
        msg = JSON.parse(String(event.data)) as Envelope;
      } catch {
        return;
      }
      if (msg.type === "hello.ack") {
        const ok = Boolean(msg.payload["ok"]);
        this.opts.onStatus(ok);
        this.resolveReady(ok);
      }
      if (msg.id && this.pending.has(msg.id)) {
        const waiter = this.pending.get(msg.id)!;
        this.pending.delete(msg.id);
        if (msg.type === "error") {
          waiter.reject(new Error(String(msg.payload["message"] ?? "daemon error")));
          // The caller owns this failure; never draw a HUD error card for a
          // request whose promise was already handled.
          return;
        }
        waiter.resolve(msg.payload["payload"]);
      }
      this.opts.onMessage(msg);
    };
  }

  private push(env: Envelope) {
    this.socket?.send(JSON.stringify(env));
  }

  request(method: string, params: Record<string, unknown> = {}): Promise<unknown> {
    const id = `req-${++counter}`;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.push({ v: 1, id, ts: Date.now(), type: "request", payload: { method, params } });
    });
  }

  close() {
    this.closedByUser = true;
    this.socket?.close();
  }
}

export function shellBusConfig(): { url: string; token: string } {
  const injected = (globalThis as unknown as { __RODY__?: { wsUrl?: string; token?: string } }).__RODY__;
  const env = ((import.meta as unknown as { env?: Record<string, string> }).env ?? {}) as Record<string, string>;
  return {
    url: injected?.wsUrl ?? env.VITE_RODY_WS ?? "ws://127.0.0.1:7431",
    token: injected?.token ?? env.VITE_RODY_TOKEN ?? "",
  };
}
