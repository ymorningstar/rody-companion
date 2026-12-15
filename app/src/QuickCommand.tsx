import { useEffect, useRef, useState } from "react";
import { t, type Lang } from "./i18n";

type Send = (method: string, params?: Record<string, unknown>) => Promise<unknown>;

/** Ctrl+Shift+K anywhere: type or dictate a command without opening Mission Control. */
export function QuickCommand({
  open,
  onClose,
  send,
  lang = "en",
}: {
  open: boolean;
  onClose: () => void;
  send: Send;
  lang?: Lang;
}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [hint, setHint] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) inputRef.current?.focus();
  }, [open]);

  if (!open) return null;

  const submit = async () => {
    const value = text.trim();
    if (!value || busy) return;
    setBusy(true);
    try {
      const reflex = (await send("reflex.run", { text: value })) as { matched?: boolean };
      if (!reflex?.matched) {
        await send("chat.send", { text: value, role: "fast_voice" });
      }
      setText("");
      setHint(t(lang, "common.done"));
      onClose();
    } catch (error) {
      setHint(String(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="quick-command" role="dialog" aria-label={t(lang, "quick.title")}>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <label className="sr-only" htmlFor="quick-command-input">
          {t(lang, "quick.placeholder")}
        </label>
        <input
          id="quick-command-input"
          ref={inputRef}
          value={text}
          onChange={(event) => setText(event.target.value)}
          placeholder={t(lang, "quick.placeholder")}
          aria-label={t(lang, "quick.placeholder")}
          onKeyDown={(event) => {
            if (event.key === "Escape") onClose();
          }}
        />
        <button type="submit" className="primary" disabled={busy}>
          {t(lang, "remote.send")}
        </button>
      </form>
      <span className="quick-hint">{hint || t(lang, "quick.hint")}</span>
    </div>
  );
}
