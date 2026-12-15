// Window routing for the overlay and the solid Mission Control window.
//
// The overlay is a fullscreen WS_EX_TRANSPARENT window: navigating it to
// `?window=command` would paint Mission Control behind its own hit-test
// handler, where nothing is clickable. Packaged builds therefore always ask
// Tauri to show the real `command` window.

export type WindowMode = "overlay" | "command";

export function openCommandCenter(mode: WindowMode): void {
  const core = (
    window as unknown as { __TAURI__?: { core?: { invoke?: (cmd: string, args?: unknown) => Promise<unknown> } } }
  ).__TAURI__?.core;
  if (core?.invoke) {
    void core.invoke("show_command_center").catch(() => undefined);
    return;
  }
  // Browser-only demo: a query change is the only way to switch views.
  if (mode === "overlay") window.location.search = "?window=command";
}
