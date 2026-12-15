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

const browser = await chromium.launch({ channel: "chrome", headless: true });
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
await snap(); // 0 · dormant orb connected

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

// 5–6 · plan a computer-use run
await rpc("agent.start", { goal: "احجز طاولة على موقع المطعم" });
await wait(300);
const plan = JSON.stringify({
  steps: [
    { action: "click", args: { mark: 1 }, rationale: "افتح مربع البحث" },
    { action: "type", args: { text: "حجز طاولة لشخصين" }, rationale: "اكتب طلب الحجز" },
    { action: "click", args: { mark: 2 }, rationale: "أكد الحجز" },
    { action: "click", args: { mark: 3 }, rationale: "احذف الحساب القديم" },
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
  ([p, marks]) => {
    window.__RODY_BUS__.request("agent.rehearse", { mark_details: marks, delay_s: 0.85 });
  },
  [plan, markDetails],
);
await wait(600);
await snap(); // 6 · first step running + bracket
await wait(700);
await snap(); // 7
await page.evaluate(() => {
  window.__RODY_BUS__.request("annotate_screen", {
    annotations: [
      { shape: "arrow", from: { x: 620, y: 430 }, to: { x: 300, y: 196 }, color: "#38e1ff", animate_draw_ms: 420 },
      { shape: "circle", center: { x: 280, y: 192 }, r: 54, color: "#ffb45c", animate_draw_ms: 480 },
      { shape: "underline", from: { x: 126, y: 262 }, to: { x: 286, y: 262 }, color: "#7ef2a8" },
      { shape: "callout", pos: { x: 360, y: 120 }, text: "ده مربع البحث — اكتب هنا", step_num: 1, color: "#38e1ff" },
    ],
    sticky: true,
  });
});
await wait(650);
await snap(); // 8 · whiteboard explanation over the live screen
await wait(700);
await snap(); // 9 · later step
await wait(900);
await snap(); // 10 · red step skipped
await wait(900);
await snap(); // 11 · rehearsal complete

// 12–13 · human auto-yield
await rpc("agent.yield", { reason: "mouse_movement", displacement_px: 33.5 });
await wait(500);
await snap();
await page.getByRole("button", { name: "عدّل الخطوة" }).click();
await page.getByLabel("Steer instruction").fill("لا استنى اكتب في المربع التاني");
await wait(250);
await snap(); // 13 · steer box
await page.getByRole("button", { name: "عدّل", exact: true }).click();
await wait(400);

// 14 · proactive nudge from the real engine
await rpc("proactive.evaluate", {
  error_signature: "vite proxy econnrefused",
  error_age_s: 140,
  now_ms: Date.now(),
});
await wait(600);
await snap();

// 15–16 · hibernate then hardware wake
await rpc("power.set", { state: "hibernate", by: "voice" });
await wait(600);
await snap(); // 15 · sleeping dot
await rpc("power.wake", { by: "hotkey" });
await wait(500);
await snap(); // 16 · awake again

// 17–20 · command center
await page.goto(`${URL_BASE}/?window=command`, { waitUntil: "networkidle" });
await page.waitForFunction(() => Boolean(window.__RODY_BUS__), null, { timeout: 15000 });
await page.evaluate(() => window.__RODY_BUS__.ready);
await page.evaluate(() => window.__RODY_BUS__.request("agent.reset").catch(() => undefined));
await wait(400);
await page.evaluate(() => {
  const bus = window.__RODY_BUS__;
  void bus.request("agent.start", { goal: "لخّص تقرير المبيعات وابعت draft" });
  void bus.request("agent.plan", {
    plan: JSON.stringify({
      steps: [
        { action: "click", args: { mark: 1 }, rationale: "افتح التقرير" },
        { action: "type", args: { text: "ملخص أسبوعي" }, rationale: "اكتب العنوان" },
        { action: "click", args: { mark: 2 }, rationale: "احفظ المسودة" },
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
      { shape: "callout", pos: { x: 150, y: 120 }, text: "التقرير هنا", step_num: 1, color: "#38e1ff" },
    ],
    sticky: true,
  });
});
await page.evaluate(() =>
  window.__RODY_BUS__.request("scripts.run", { code: "print('report ready: 128 rows')", name: "nightly_report" }).catch(() => undefined),
);
await wait(900);
await snap(); // 17 · mind stream with real activity
await page.evaluate(() => document.querySelector('[data-tab="Plan"]').click());
await wait(400);
await snap(); // 18
await page.evaluate(() => document.querySelector('[data-tab="Personas"]').click());
await wait(500);
await snap(); // 19 · crew
await page.evaluate(() => document.querySelector('[data-tab="Settings"]').click());
await wait(500);
await snap(); // 20 · typed settings

// 21–23 · first-run welcome
const welcome = await browser.newPage({ viewport: { width: 1280, height: 720 } });
await welcome.goto(`${URL_BASE}/?window=command`, { waitUntil: "networkidle" });
await welcome.evaluate(() => localStorage.removeItem("rody.onboarded"));
await welcome.reload({ waitUntil: "networkidle" });
await welcome.waitForTimeout(900);
await welcome.screenshot({ path: join(framesDir, `frame-${String(frame++).padStart(2, "0")}.png`) });
await welcome.getByRole("button", { name: "التالي" }).click();
await welcome.waitForTimeout(500);
await welcome.screenshot({ path: join(framesDir, `frame-${String(frame++).padStart(2, "0")}.png`) });
await welcome.getByRole("button", { name: "التالي" }).click();
await welcome.waitForTimeout(500);
await welcome.screenshot({ path: join(framesDir, `frame-${String(frame++).padStart(2, "0")}.png`) });
await welcome.close();

await browser.close();
console.log(`captured ${frame} frames into ${framesDir}`);
