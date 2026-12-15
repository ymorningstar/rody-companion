import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { RodyBus, shellBusConfig, type SocketFactory } from "./bus";
import { CommandCenter } from "./CommandCenter";
import { dirFor, normalizeLang } from "./i18n";
import { OverlayView } from "./OverlayView";
import { runShell } from "./shell";
import { initial, reducer, type Action } from "./state";
import type { CardAction, HudCard, Persona, RodyState } from "./types";

export { initial, reducer };
export type { Action };

type Send = (method: string, params?: Record<string, unknown>) => Promise<unknown>;

export default function App({ socketFactory }: { socketFactory?: SocketFactory }) {
  const [state, dispatch] = useReducer(reducer, initial);
  const [config, setConfig] = useState<Record<string, unknown>>({});
  const [personas, setPersonas] = useState<Persona[]>([]);
  const [onboarded, setOnboarded] = useState(() => {
    try {
      return localStorage.getItem("rody.onboarded") === "1";
    } catch {
      return true;
    }
  });
  const busRef = useRef<RodyBus | null>(null);

  const params = new URLSearchParams(typeof location !== "undefined" ? location.search : "");
  const mode = params.get("window") === "command" ? "command" : "overlay";
  const lang = normalizeLang(config["ui_language"]);

  useEffect(() => {
    document.documentElement.lang = lang;
    document.documentElement.dir = dirFor(lang);
    const tauri = (window as unknown as { __TAURI__?: { core?: { invoke?: (cmd: string, args?: unknown) => Promise<unknown> } } }).__TAURI__;
    void tauri?.core?.invoke?.("set_tray_language", { lang }).catch(() => undefined);
  }, [lang]);

  useEffect(() => {
    if (!config["hotkey_ptt"] && !config["hotkey_abort"] && !config["hotkey_wake"]) return;
    const tauri = (window as unknown as { __TAURI__?: { core?: { invoke?: (cmd: string, args?: unknown) => Promise<unknown> } } }).__TAURI__;
    void tauri?.core
      ?.invoke?.("rebind_hotkeys", {
        hotkeys: { ptt: config["hotkey_ptt"], abort: config["hotkey_abort"], wake: config["hotkey_wake"] },
      })
      .catch(() => undefined);
  }, [config["hotkey_ptt"], config["hotkey_abort"], config["hotkey_wake"]]);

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
        if (tauri?.core?.invoke) void bus.request("shell.attach", { native: true }).catch(() => undefined);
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

  useEffect(() => {
    const tauri = (window as unknown as { __TAURI__?: { core?: { invoke?: (cmd: string, args: unknown) => Promise<unknown> } } }).__TAURI__;
    if (!tauri?.core?.invoke) return;
    const collect = () => {
      const nodes = [
        document.querySelector(".orb"),
        ...Array.from(document.querySelectorAll(".hud-card, .step-strip, .power-menu, .steer-box, .quick-command")),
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
  }, [state.cards, state.steps]);

  useEffect(() => {
    const tauri = (window as unknown as {
      __TAURI__?: { event?: { listen: (name: string, handler: (event: { payload: Record<string, unknown> }) => void) => Promise<() => void> } };
    }).__TAURI__;
    if (!tauri?.event?.listen) return;
    const unlisteners: Array<() => void> = [];
    const listen = (name: string, handler: (payload: Record<string, unknown>) => void) =>
      void tauri.event!
        .listen(name, (event) => handler(event.payload ?? {}))
        .then((unlisten) => unlisteners.push(unlisten))
        .catch(() => undefined);
    listen("rody://yield", (payload) => {
      void busRef.current?.request("agent.yield", payload).catch(() => undefined);
      dispatch({ type: "local", text: `human presence: ${String(payload["reason"] ?? "yield")}` });
    });
    listen("rody://hotkey", (payload) => {
      const name = String(payload["name"] ?? "");
      if (name === "abort-all") void busRef.current?.request("agent.abort", { reason: "hotkey" }).catch(() => undefined);
      if (name === "mute") void busRef.current?.request("power.set", { state: "hibernate", by: "hotkey" }).catch(() => undefined);
    });
    listen("rody://tray", (payload) => {
      const action = String(payload["action"] ?? "");
      if (action === "sleep") void busRef.current?.request("power.set", { state: "hibernate", by: "tray" }).catch(() => undefined);
      if (action === "open" || action === "settings") window.location.search = "?window=command";
    });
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
          await send("agent.resume").catch(report);
          dispatch({ type: "dismiss", id: card.id });
          return;
        case "confirm":
          await send("agent.confirm").catch(report);
          dispatch({ type: "dismiss", id: card.id });
          return;
        case "hand_back":
          await send("agent.hand_back").catch(report);
          dispatch({ type: "dismiss", id: card.id });
          return;
        case "reject":
          await send("agent.abort", { reason: "rejected rehearsal" }).catch(report);
          dispatch({ type: "dismiss", id: card.id });
          return;
        case "open_command_center":
          window.location.search = "?window=command";
          return;
        case "steer":
          window.location.search = "?window=command";
          return;
      }
    },
    [send],
  );

  const report = (error: unknown) => dispatch({ type: "local", text: String(error) });

  const onLanguage = (key: string, value: unknown) => {
    setConfig((previous) => ({ ...previous, [key]: value }));
    void send("config.update", { key, value }).catch(report);
  };

  if (mode === "overlay") {
    return <OverlayView state={state} config={config} lang={lang} send={send} dispatch={dispatch} act={act} />;
  }

  return (
    <CommandCenter
      state={state as RodyState}
      config={config}
      setConfig={setConfig}
      personas={personas}
      setPersonas={setPersonas}
      send={send}
      dispatch={dispatch}
      lang={lang}
      onLanguage={onLanguage}
      onboarded={onboarded}
      setOnboarded={setOnboarded}
    />
  );
}
