// Records docs/demo.gif from the real built HUD and the real daemon.
//
// Prerequisites:
//   1. `RODY_BUS_TOKEN=... python -m rody serve`  (daemon/, see README)
//   2. `VITE_RODY_TOKEN=... VITE_RODY_WS=ws://127.0.0.1:7431 npm run build`
//   3. `npx vite preview --port 4173 --strictPort` (app/)
//   4. `node scripts/capture_demo.mjs` (from app/)
//
// Every frame is a Playwright screenshot of the shipped React app talking to
// the shipped daemon over the authenticated bus. Nothing is mocked.

import { chromium } from "playwright";
import { mkdirSync, rmSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const appRoot = dirname(dirname(fileURLToPath(import.meta.url)));
const root = dirname(appRoot);
const framesDir = join(root, "docs", "frames");
rmSync(framesDir, { recursive: true, force: true });
mkdirSync(framesDir, { recursive: true });

const URL_BASE = process.env.RODY_DEMO_URL ?? "http://127.0.0.1:4173";

let browser;
try {
  browser = await chromium.launch({ channel: "chrome", headless: true });
} catch {
  browser = await chromium.launch({ headless: true });
}
const page = await browser.newPage({ viewport: { width: 1280, height: 720 }, deviceScaleFactor: 1 });
await page.addInitScript(() => {
  try {
    localStorage.setItem("rody.onboarded", "1");
  } catch {
    /* ignore */
  }
});

let frame = 0;
const snap = async () => {
  const name = `frame-${String(frame++).padStart(2, "0")}.png`;
  await page.screenshot({ path: join(framesDir, name) });
  return name;
};
const wait = (ms) => page.waitForTimeout(ms);
const rpc = (method, params = {}) =>
  page.evaluate(([m, p]) => window.__RODY_BUS__.request(m, p), [method, params]);

await page.goto(`${URL_BASE}/?window=overlay`, { waitUntil: "networkidle" });
await page.addStyleTag({
  content:
    "html,body{background:radial-gradient(1200px 800px at 72% 8%, #0d2236 0%, #04070b 62%) !important;}",
});
await page.waitForFunction(() => Boolean(window.__RODY_BUS__), null, { timeout: 15000 });
await page.evaluate(() => window.__RODY_BUS__.ready);
await page.evaluate(() => window.__RODY_BUS__.request("agent.reset").catch(() => undefined));
await page.evaluate(() => window.__RODY_BUS__.request("power.wake", { by: "hotkey" }).catch(() => undefined));
await wait(700);
await snap(); // 0 · dormant orb, English chrome

// 1–3 · push-to-talk listening
await rpc("voice.ptt", { down: true });
await wait(500);
await snap();
await wait(450);
await snap();
await wait(450);
await snap(); // 3 · waveform ring

// 4 · thinking after the key is released
await rpc("voice.ptt", { down: false });
await wait(500);
await snap();

// 5–6 · plan a computer-use run (run:false so the browser demo never executes)
await rpc("agent.start", { goal: "Book a table at a restaurant", run: false });
await wait(300);
const plan = JSON.stringify({
  steps: [
    { action: "click", args: { mark: 1 }, rationale: "Open the search box" },
    { action: "type", args: { text: "Table for two, 8 pm" }, rationale: "Type the booking request" },
    { action: "click", args: { mark: 2 }, rationale: "Confirm the booking" },
    { action: "click", args: { mark: 3 }, rationale: "Delete the old account" },
  ],
});
const markDetails = [
  { id: 1, rect: { x: 120, y: 170, w: 320, h: 44 }, label: "Search", role: "edit" },
  { id: 2, rect: { x: 120, y: 236, w: 150, h: 40 }, label: "Confirm booking", role: "button" },
  { id: 3, rect: { x: 120, y: 300, w: 210, h: 40 }, label: "Delete account", role: "button" },
];
await rpc("agent.plan", { plan, marks: [1, 2, 3] });
await wait(350);
await snap(); // 5 · plan ready

// 6–11 · ghost rehearsal: steps, spotlight, then the whiteboard
await page.evaluate(
  ([marks]) => {
    window.__RODY_BUS__.request("agent.rehearse", { mark_details: marks, delay_s: 0.85 });
  },
  [markDetails],
);
await wait(600);
await snap(); // 6 · first step + bracket
await wait(700);
await snap(); // 7
await page.evaluate(() => {
  window.__RODY_BUS__.request("annotate_screen", {
    annotations: [
      { shape: "arrow", from: { x: 620, y: 430 }, to: { x: 300, y: 196 }, color: "#38e1ff", animate_draw_ms: 420 },
      { shape: "circle", center: { x: 280, y: 192 }, r: 54, color: "#ffb45c", animate_draw_ms: 480 },
      { shape: "underline", from: { x: 126, y: 262 }, to: { x: 286, y: 262 }, color: "#7ef2a8" },
      { shape: "callout", pos: { x: 360, y: 120 }, text: "This is the search box — type here", step_num: 1, color: "#38e1ff" },
    ],
    sticky: true,
  });
});
await wait(650);
await snap(); // 8 · whiteboard over the live screen
await wait(700);
await snap(); // 9 · later step
await wait(900);
await snap(); // 10 · red step skipped
await wait(900);
await snap(); // 11 · rehearsal complete

// 12–13 · human auto-yield + steering
await rpc("agent.yield", { reason: "mouse_movement", displacement_px: 33.5 });
await wait(500);
await snap();
await page.locator(".step-actions button").nth(1).click();
await page.getByLabel("Steer instruction").fill("Wait — type in the second box instead");
await wait(250);
await snap(); // 13 · steer box
await page.locator(".steer-box button[type=submit]").click();
await wait(400);

// 14 · Quick Command bar (Ctrl+Shift+K)
await page.keyboard.press("Control+Shift+K");
await wait(300);
await page.getByLabel("Ask or command anything…").fill("Open Spotify and play my focus playlist");
await wait(300);
await snap(); // 14 · quick command
await page.keyboard.press("Escape");

// 15 · proactive nudge from the real engine
await rpc("proactive.evaluate", {
  error_signature: "vite proxy econnrefused",
  error_age_s: 140,
  now_ms: Date.now(),
});
await wait(600);
await snap();

// 16 · human-only handoff: Rody never bypasses a login/2FA/CAPTCHA
await page.reload({ waitUntil: "networkidle" });
await page.waitForFunction(() => Boolean(window.__RODY_BUS__), null, { timeout: 15000 });
await page.evaluate(() => window.__RODY_BUS__.ready);
await rpc("agent.reset");
await rpc("power.wake", { by: "hotkey" });
await rpc("annotate_screen", { annotations: [], clear: true });
await rpc("agent.start", { goal: "Sign in to the supplier portal", run: false });
await rpc("agent.handoff", { reason: "login_required", detail: "Two-factor verification" });
await wait(650);
await snap(); // 16 · Open Watch / Hand Back card
await rpc("agent.hand_back");
await rpc("agent.reset");

// 17–18 · hibernate then hardware wake
await rpc("power.set", { state: "hibernate", by: "voice" });
await wait(600);
await snap(); // 17 · sleeping dot
await rpc("power.wake", { by: "hotkey" });
await wait(500);
await snap(); // 18 · awake again

// 19–24 · Mission Control
await page.goto(`${URL_BASE}/?window=command`, { waitUntil: "networkidle" });
await page.waitForFunction(() => Boolean(window.__RODY_BUS__), null, { timeout: 15000 });
await page.evaluate(() => window.__RODY_BUS__.ready);
await page.evaluate(() => window.__RODY_BUS__.request("agent.reset").catch(() => undefined));
await wait(400);
await page.evaluate(() => {
  const bus = window.__RODY_BUS__;
  void bus.request("agent.start", { goal: "Summarize the sales report and draft an email", run: false });
  void bus.request("agent.plan", {
    plan: JSON.stringify({
      steps: [
        { action: "click", args: { mark: 1 }, rationale: "Open the report" },
        { action: "type", args: { text: "Weekly summary" }, rationale: "Write the subject" },
        { action: "click", args: { mark: 2 }, rationale: "Save the draft" },
      ],
    }),
    marks: [1, 2],
  });
  void bus.request("agent.rehearse", { delay_s: 0.15 });
  void bus.request("proactive.evaluate", {
    error_signature: "vite proxy econnrefused",
    error_age_s: 160,
    now_ms: Date.now(),
  });
  void bus.request("annotate_screen", {
    annotations: [
      { shape: "box", rect: { x: 120, y: 170, w: 320, h: 52 }, color: "#7ef2a8" },
      { shape: "callout", pos: { x: 150, y: 120 }, text: "The report is here", step_num: 1, color: "#38e1ff" },
    ],
    sticky: true,
  });
});
await page.evaluate(() =>
  window.__RODY_BUS__.request("scripts.run", { code: "print('report ready: 128 rows')", name: "nightly_report" }).catch(() => undefined),
);
await wait(900);
await snap(); // 19 · mind stream with real activity
await page.evaluate(() => document.querySelector('[data-tab="Plan"]').click());
await wait(400);
await snap(); // 20
await page.evaluate(() => document.querySelector('[data-tab="Workspace"]').click());
await wait(700);
await snap(); // 21 · live agent workspace
await page.evaluate(() => document.querySelector('[data-tab="Memory"]').click());
await wait(700);
await snap(); // 22 · memory & twin
await page.evaluate(() => document.querySelector('[data-tab="Personas"]').click());
await wait(500);
await snap(); // 23 · crew with voice pickers
await page.evaluate(() => document.querySelector('[data-tab="Settings"]').click());
await wait(600);
await snap(); // 24 · language + speech toggles

// 25–27 · first-run welcome (English by default)
const welcome = await browser.newPage({ viewport: { width: 1280, height: 720 } });
await welcome.goto(`${URL_BASE}/?window=command`, { waitUntil: "networkidle" });
await welcome.evaluate(() => localStorage.removeItem("rody.onboarded"));
await welcome.reload({ waitUntil: "networkidle" });
await welcome.waitForTimeout(900);
await welcome.screenshot({ path: join(framesDir, `frame-${String(frame++).padStart(2, "0")}.png`) });
await welcome.getByRole("button", { name: "Next" }).click();
await welcome.waitForTimeout(500);
await welcome.screenshot({ path: join(framesDir, `frame-${String(frame++).padStart(2, "0")}.png`) });
await welcome.getByRole("button", { name: "Next" }).click();
await welcome.waitForTimeout(500);
await welcome.screenshot({ path: join(framesDir, `frame-${String(frame++).padStart(2, "0")}.png`) });
await welcome.close();

await browser.close();
console.log(`captured ${frame} frames into ${framesDir}`);
