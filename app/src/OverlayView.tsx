import { useEffect, useState } from "react";
import { CouncilBubbles, HudCards, Orb, PowerMenu, Spotlight, StepStrip, Whiteboard } from "./components";
import { QuickCommand } from "./QuickCommand";
import { t, type Lang } from "./i18n";
import { openCommandCenter } from "./windows";
import type { Action } from "./state";
import type { CardAction, HudCard, RodyState } from "./types";

type Send = (method: string, params?: Record<string, unknown>) => Promise<unknown>;

export function OverlayView({
  state,
  config,
  lang,
  send,
  dispatch,
  act,
}: {
  state: RodyState;
  config: Record<string, unknown>;
  lang: Lang;
  send: Send;
  dispatch: (action: Action) => void;
  act: (action: CardAction, card: HudCard) => Promise<void>;
}) {
  const [menu, setMenu] = useState(false);
  const [steering, setSteering] = useState<string | null>(null);
  const [drawing, setDrawing] = useState(false);
  const [stroke, setStroke] = useState<Array<{ x: number; y: number }>>([]);
  const [quick, setQuick] = useState(false);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.ctrlKey && event.shiftKey && event.key.toLowerCase() === "d") {
        event.preventDefault();
        setDrawing((value) => !value);
        setStroke([]);
      }
      if (event.ctrlKey && event.shiftKey && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setQuick((value) => !value);
      }
      if (event.key === "Escape") setQuick(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const report = (error: unknown) => dispatch({ type: "local", text: String(error) });

  return (
    <div className={`overlay power-${state.power} ${state.connected ? "" : "disconnected"}`} data-testid="overlay">
      <Whiteboard annotations={state.annotations} />
      <Spotlight marks={state.marks} ghost={state.orb === "acting"} />
      <QuickCommand open={quick} onClose={() => setQuick(false)} send={send} lang={lang} />
      {drawing && (
        <svg
          className="draw-layer"
          aria-label={t(lang, "board.label")}
          onPointerDown={(event) => setStroke([{ x: event.clientX, y: event.clientY }])}
          onPointerMove={(event) => {
            if (event.buttons === 1 && stroke.length > 0) {
              setStroke((points) => [...points, { x: event.clientX, y: event.clientY }]);
            }
          }}
          onPointerUp={() => {
            if (stroke.length >= 3) {
              const xs = stroke.map((point) => point.x);
              const ys = stroke.map((point) => point.y);
              const width = window.innerWidth || 1;
              const height = window.innerHeight || 1;
              const bbox = [
                Math.min(...xs) / width,
                Math.min(...ys) / height,
                (Math.max(...xs) - Math.min(...xs)) / width,
                (Math.max(...ys) - Math.min(...ys)) / height,
              ];
              void send("vision.region", {
                question: t(lang, "board.question"),
                points: stroke.map((point) => ({ x: point.x / width, y: point.y / height })),
                bbox,
              })
                .then(() => dispatch({ type: "local", text: t(lang, "board.sent") }))
                .catch((error) => dispatch({ type: "local", text: `draw-to-ask: ${String(error)}` }));
            }
            setStroke([]);
            setDrawing(false);
          }}
        >
          {stroke.length > 1 && (
            <path d={stroke.map((point, index) => `${index === 0 ? "M" : "L"}${point.x} ${point.y}`).join(" ")} className="draw-stroke" />
          )}
        </svg>
      )}
      {drawing && <div className="draw-hint">{t(lang, "board.hint")}</div>}
      <div className="orb-dock">
        <PowerMenu
          open={menu}
          power={state.power}
          listening={state.listening}
          lang={lang}
          onSetPower={(power) => send("power.set", { state: power, by: "orb" }).catch(report)}
          onWake={() => send("power.wake", { by: "tray" }).catch(report)}
          onListening={(mode) => send("listening.set", { mode }).catch(report)}
          onSnooze={(minutes) => send("listening.snooze", { minutes }).catch(report)}
          onOpenCenter={() => {
            setMenu(false);
            openCommandCenter("overlay");
          }}
        />
        <button type="button" className="board-button" aria-label={t(lang, "board.label")} onClick={() => setDrawing((value) => !value)}>
          ✎
        </button>
        <Orb
          state={state.orb}
          size={Number(config["orb_size"] ?? 60)}
          power={state.power}
          note={state.note}
          lang={lang}
          onClick={() => setMenu((open) => !open)}
        />
      </div>
      <HudCards cards={state.cards} onAction={act} lang={lang} />
      <StepStrip
        steps={state.steps}
        runState={state.runState}
        lang={lang}
        onPause={() => send("agent.steer", { text: "wait" }).catch(report)}
        onSteer={() => setSteering("strip")}
        onAbort={() => send("agent.abort", { reason: "user abort" }).catch(report)}
      />
      {steering && (
        <form
          className="steer-box"
          onSubmit={async (event) => {
            event.preventDefault();
            const input = new FormData(event.currentTarget).get("steer");
            if (typeof input === "string" && input.trim()) {
              await send("agent.steer", { text: input }).catch(report);
              dispatch({ type: "local", text: `steered: ${input}` });
            }
            setSteering(null);
          }}
        >
          <input name="steer" placeholder={t(lang, "step.steerPlaceholder")} autoFocus aria-label="Steer instruction" />
          <button type="submit">{t(lang, "step.steerApply")}</button>
          <button type="button" onClick={() => setSteering(null)}>{t(lang, "step.cancel")}</button>
        </form>
      )}
      <CouncilBubbles turns={state.council} active={state.councilActive} lang={lang} />
    </div>
  );
}
