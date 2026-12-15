// Native shell bridge. Every daemon `event.shell_exec` lands here, runs a real
// tagged Win32 action through Tauri, and reports the result back on the bus.
//
// Capture commands return payloads the daemon awaits (draw-to-ask regions,
// observation hashes, active-window identity). No command falls through to
// "unsupported native action" any more.

import type { RodyBus } from "./bus";

type Dispatch = (action: { type: "local"; text: string }) => void;

interface TauriCore {
  invoke?: (cmd: string, args?: Record<string, unknown>) => Promise<unknown>;
}

function tauriCore(): TauriCore | undefined {
  return (window as unknown as { __TAURI__?: { core?: TauriCore } }).__TAURI__?.core;
}

const NATIVE_COMMANDS = new Set([
  "mouse_move",
  "mouse_click",
  "mouse_drag",
  "mouse_scroll",
  "press_hotkey",
  "focus_window",
  "open_app",
  "get_active_window",
  "capture_screen_region",
  "capture_full_screen",
]);

export async function runShell(
  payload: Record<string, unknown>,
  bus: RodyBus,
  dispatch: Dispatch,
): Promise<void> {
  const command = String(payload["command"] ?? "");
  const args = (payload["args"] as Record<string, unknown>) ?? {};
  const requestId = args["_request_id"] ? String(args["_request_id"]) : undefined;
  const core = tauriCore();
  let result: unknown = { ok: true };
  try {
    if (!core?.invoke) throw new Error("native shell is not attached");
    if (command === "type_text") {
      result = { typed: await core.invoke("type_text", { text: String(args["text"] ?? ""), cps: Number(args["cps"] ?? 40) }) };
    } else if (command === "capture_phash") {
      const hash = Number(await core.invoke("capture_phash"));
      result = { hash };
      await bus.request("vision.phash", { hash }).catch(() => undefined);
    } else if (command === "show_command_center") {
      await core.invoke("show_command_center");
      result = { shown: true };
    } else if (command === "get_active_window") {
      result = await core.invoke("native_action", { command: "get_active_window", args: {} });
      const windowPayload = result as { title?: string; process?: string; hwnd?: number };
      await bus.request("vision.window", windowPayload).catch(() => undefined);
    } else if (NATIVE_COMMANDS.has(command)) {
      result = await core.invoke("native_action", { command, args });
    } else {
      throw new Error(`unsupported native action: ${command}`);
    }
    await bus.request("agent.step_result", {
      command,
      ok: true,
      result,
      ...(requestId ? { _request_id: requestId } : {}),
    });
  } catch (error) {
    dispatch({ type: "local", text: `native action ${command}: ${String(error)}` });
    await bus
      .request("agent.step_result", {
        command,
        ok: false,
        error: String(error),
        ...(requestId ? { _request_id: requestId } : {}),
      })
      .catch(() => undefined);
  }
}
