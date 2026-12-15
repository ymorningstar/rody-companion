import { useCallback, useEffect, useMemo, useState } from "react";
import { t, type Lang } from "./i18n";

type Send = (method: string, params?: Record<string, unknown>) => Promise<unknown>;
type Row = Record<string, unknown>;

const QUICK_IDS = ["pollinations", "groq", "openai_api", "anthropic", "gemini", "ollama"];

const FALLBACK_ROWS: Row[] = [
  { id: "pollinations", name: "Pollinations (free)", auth: "none", local: false, connected: true, base_url: "https://text.pollinations.ai/openai", masked_hint: "No key needed" },
  { id: "groq", name: "Groq", auth: "bearer", local: false, connected: false, base_url: "https://api.groq.com/openai/v1", masked_hint: "Not connected" },
  { id: "openai_api", name: "OpenAI API", auth: "bearer", local: false, connected: false, base_url: "https://api.openai.com/v1", masked_hint: "Not connected" },
  { id: "anthropic", name: "Anthropic", auth: "x-api-key", local: false, connected: false, base_url: "https://api.anthropic.com/v1", masked_hint: "Not connected" },
  { id: "gemini", name: "Gemini", auth: "bearer", local: false, connected: false, base_url: "https://generativelanguage.googleapis.com/v1beta/", masked_hint: "Not connected" },
  { id: "ollama", name: "Ollama", auth: "none", local: true, connected: true, base_url: "http://localhost:11434", masked_hint: "Local endpoint" },
];

function str(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function isFree(row: Row): boolean {
  return str(row["auth"]) === "none" || Boolean(row["local"]);
}

export function ProviderStudio({
  send,
  lang = "en",
  compact = false,
  connected = true,
  onStatus,
}: {
  send: Send;
  lang?: Lang;
  compact?: boolean;
  connected?: boolean;
  onStatus?: (message: string) => void;
}) {
  const [rows, setRows] = useState<Row[]>(FALLBACK_ROWS);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<"all" | "free" | "connected">("all");
  const [selected, setSelected] = useState("pollinations");
  const [key, setKey] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [models, setModels] = useState<Row[]>([]);
  const [live, setLive] = useState(false);
  const [discoveryError, setDiscoveryError] = useState("");
  const [model, setModel] = useState("");
  const [manualModel, setManualModel] = useState("");
  const [fallbackProvider, setFallbackProvider] = useState("pollinations");
  const [fallbackModel, setFallbackModel] = useState("");
  const [chain, setChain] = useState<string[]>([]);
  const [roles, setRoles] = useState<string[]>([]);
  const [role, setRole] = useState("chat");
  const [routeMode, setRouteMode] = useState<"single" | "custom">("single");
  const [roleChains, setRoleChains] = useState<Record<string, string[]>>({});
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);

  const selectedRow = useMemo(
    () => rows.find((row) => row["id"] === selected) ?? rows[0] ?? FALLBACK_ROWS[0],
    [rows, selected],
  );
  const primaryModel = manualModel.trim() || model;
  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return rows.filter((row) => {
      if (filter === "free" && !isFree(row)) return false;
      if (filter === "connected" && !row["connected"]) return false;
      if (!needle) return true;
      return [row["id"], row["name"], row["base_url"], row["note"]]
        .map((value) => str(value).toLowerCase())
        .some((value) => value.includes(needle));
    });
  }, [rows, query, filter]);

  const announce = useCallback(
    (message: string) => {
      setStatus(message);
      onStatus?.(message);
    },
    [onStatus],
  );

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const payload = (await send("providers.list")) as { providers?: Row[] };
        if (!cancelled && payload?.providers?.length) setRows(payload.providers);
      } catch {
        /* offline onboarding keeps the built-in quick picks */
      }
      try {
        const payload = (await send("routes.get")) as { routes?: Record<string, string[]>; roles?: string[] };
        if (cancelled || !payload?.routes) return;
        setRoleChains(payload.routes);
        setRoles(payload.roles?.length ? payload.roles : Object.keys(payload.routes));
        const first = payload.routes.chat ?? Object.values(payload.routes)[0] ?? [];
        setChain(first);
      } catch {
        /* routing is optional while the daemon is down */
      }
    };
    void load();
    return () => {
      cancelled = true;
    };
  }, [send, connected]);

  useEffect(() => {
    setKey("");
    setModels([]);
    setLive(false);
    setDiscoveryError("");
    setModel("");
    setManualModel("");
    const row = rows.find((item) => item["id"] === selected);
    setBaseUrl(str(row?.["custom_base_url"]) || str(row?.["base_url"]));
    setShowAdvanced(Boolean(row?.["requires_base"]) || Boolean(row?.["local"]));
  }, [selected, rows]);

  const discover = useCallback(
    async (providerId = selected, keyValue = key, baseValue = baseUrl) => {
      setBusy(true);
      setDiscoveryError("");
      try {
        const result = (await send("providers.models", {
          provider: providerId,
          key: keyValue || undefined,
          base_url: baseValue || undefined,
        })) as { models?: Row[]; live?: boolean; error?: string };
        const found = result?.models ?? [];
        setModels(found);
        setLive(Boolean(result?.live));
        setDiscoveryError(str(result?.error));
        if (found.length && !model) setModel(str(found[0]["id"]));
        announce(
          result?.live
            ? t(lang, "providers.liveCount", { count: found.length })
            : t(lang, "providers.curatedCount", { count: found.length }),
        );
      } catch (error) {
        setModels([]);
        setDiscoveryError(String(error));
      } finally {
        setBusy(false);
      }
    },
    [selected, key, baseUrl, send, model, lang, announce],
  );

  const selectionEntry = () => (primaryModel ? `${selected}:${primaryModel}` : "");

  const saveProvider = async () => {
    setBusy(true);
    try {
      await send("provider.set_key", {
        provider: selected,
        key: key || undefined,
        base_url: baseUrl,
        test: false,
      });
      const entry = selectionEntry();
      const next = entry ? [entry, ...chain.filter((item) => item !== entry)] : chain;
      if (entry) {
        setChain(next);
        await send("routes.set", compact ? { apply_all_chain: next } : { routes: { [role]: next } });
        setRoleChains({ ...roleChains, [role]: next });
      }
      announce(t(lang, "providers.saved"));
      setRows((previous) =>
        previous.map((row) =>
          row["id"] === selected
            ? { ...row, connected: true, masked_hint: key ? key.slice(0, 4) + "…" : str(row["masked_hint"]) }
            : row,
        ),
      );
    } catch (error) {
      announce(String(error));
    } finally {
      setBusy(false);
    }
  };

  const addFallback = () => {
    const value = fallbackModel.trim();
    if (!value) return;
    const entry = `${fallbackProvider}:${value}`;
    if (!chain.includes(entry)) setChain([...chain, entry]);
    setFallbackModel("");
  };

  const addSelection = () => {
    const entry = selectionEntry();
    if (entry && !chain.includes(entry)) setChain([...chain, entry]);
  };

  const move = (index: number, delta: number) => {
    const target = index + delta;
    if (target < 0 || target >= chain.length) return;
    const next = [...chain];
    [next[index], next[target]] = [next[target], next[index]];
    setChain(next);
  };

  const remove = (index: number) => setChain(chain.filter((_, position) => position !== index));

  const saveRouting = async () => {
    setBusy(true);
    try {
      const nextChains = { ...roleChains, [role]: chain };
      setRoleChains(nextChains);
      await send("routes.set", routeMode === "single" ? { apply_all_chain: chain } : { routes: nextChains });
      announce(t(lang, "providers.routingSaved"));
    } catch (error) {
      announce(String(error));
    } finally {
      setBusy(false);
    }
  };

  const keyRequired = str(selectedRow?.["auth"]) !== "none";
  const baseVisible = Boolean(selectedRow?.["requires_base"]) || Boolean(selectedRow?.["local"]) || showAdvanced;
  const activeRoleChain = roleChains[role] ?? [];

  return (
    <section className={`provider-studio ${compact ? "compact" : ""}`}>
      <div className="provider-chips">
        {QUICK_IDS.map((id) => {
          const row = rows.find((item) => item["id"] === id);
          if (!row) return null;
          return (
            <button
              key={id}
              type="button"
              className={selected === id ? "primary" : ""}
              aria-pressed={selected === id}
              onClick={() => setSelected(id)}
            >
              {str(row["name"])}
            </button>
          );
        })}
      </div>

      <div className="provider-search">
        <label className="sr-only" htmlFor="provider-search-input">
          {t(lang, "providers.search")}
        </label>
        <input
          id="provider-search-input"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder={t(lang, "providers.search")}
          aria-label={t(lang, "providers.search")}
        />
        <select
          aria-label={t(lang, "providers.filter")}
          value={filter}
          onChange={(event) => setFilter(event.target.value as typeof filter)}
        >
          <option value="all">{t(lang, "providers.filterAll")}</option>
          <option value="free">{t(lang, "providers.filterFree")}</option>
          <option value="connected">{t(lang, "providers.filterConnected")}</option>
        </select>
      </div>

      <div className="provider-list" role="listbox" aria-label={t(lang, "providers.catalog")}>
        {filtered.map((row) => (
          <button
            key={str(row["id"])}
            type="button"
            role="option"
            aria-selected={selected === row["id"]}
            className={`provider-option ${selected === row["id"] ? "selected" : ""}`}
            onClick={() => setSelected(str(row["id"]))}
          >
            <strong>{str(row["name"])}</strong>
            <span>{row["connected"] ? t(lang, "providers.connected") : isFree(row) ? t(lang, "providers.free") : str(row["masked_hint"])}</span>
          </button>
        ))}
        {filtered.length === 0 && <p className="empty">{t(lang, "providers.none")}</p>}
      </div>

      <div className="provider-panel">
        <h4>{str(selectedRow?.["name"])}</h4>
        {selectedRow?.["note"] ? <p className="provider-note">{str(selectedRow["note"])}</p> : null}
        {keyRequired && (
          <label htmlFor="provider-key-input">
            <span>{t(lang, "providers.apiKey")}</span>
            <input
              id="provider-key-input"
              type="password"
              value={key}
              placeholder={str(selectedRow?.["masked_hint"])}
              onChange={(event) => setKey(event.target.value)}
              onBlur={() => {
                if (key.trim().length >= 8) void discover();
              }}
            />
          </label>
        )}
        {baseVisible && (
          <label htmlFor="provider-base-input">
            <span>{t(lang, "providers.baseUrl")}</span>
            <input
              id="provider-base-input"
              value={baseUrl}
              placeholder={selected === "ollama" ? "http://localhost:11434" : "https://…"}
              onChange={(event) => setBaseUrl(event.target.value)}
            />
          </label>
        )}
        {!baseVisible && (
          <button type="button" className="link-button" onClick={() => setShowAdvanced(true)}>
            {t(lang, "providers.customEndpoint")}
          </button>
        )}
        <div className="provider-actions">
          <button type="button" className="primary" onClick={() => discover()} disabled={busy}>
            {busy ? t(lang, "providers.discovering") : t(lang, "providers.discover")}
          </button>
          <button type="button" onClick={saveProvider} disabled={busy}>
            {t(lang, "providers.save")}
          </button>
        </div>
        {discoveryError && <p className="provider-warning">{discoveryError}</p>}
        {models.length > 0 && (
          <label htmlFor="provider-model-select">
            <span>{t(lang, "providers.model")}</span>
            <select id="provider-model-select" value={model} onChange={(event) => setModel(event.target.value)}>
              <option value="">{t(lang, "providers.chooseModel")}</option>
              {models.map((item) => (
                <option key={str(item["id"])} value={str(item["id"])}>
                  {str(item["label"], str(item["id"]))} · {str(item["source"])}
                </option>
              ))}
            </select>
          </label>
        )}
        <label htmlFor="provider-custom-model">
          <span>{t(lang, "providers.customModel")}</span>
          <input
            id="provider-custom-model"
            value={manualModel}
            placeholder={live ? "gpt-4.1" : "type any model ID"}
            onChange={(event) => setManualModel(event.target.value)}
          />
        </label>
        {!models.length && <p className="provider-hint">{t(lang, "providers.noModels")}</p>}

        <details className="provider-fallbacks">
          <summary>{t(lang, "providers.fallbacks")}</summary>
          <div className="fallback-add">
            <label className="sr-only" htmlFor="fallback-provider">{t(lang, "providers.fallbackProvider")}</label>
            <select id="fallback-provider" value={fallbackProvider} onChange={(event) => setFallbackProvider(event.target.value)}>
              {rows.map((row) => (
                <option key={str(row["id"])} value={str(row["id"])}>{str(row["name"])}</option>
              ))}
            </select>
            <label className="sr-only" htmlFor="fallback-model">{t(lang, "providers.fallbackModel")}</label>
            <input
              id="fallback-model"
              value={fallbackModel}
              onChange={(event) => setFallbackModel(event.target.value)}
              placeholder={t(lang, "providers.fallbackModel")}
            />
            <button type="button" onClick={addFallback} disabled={!fallbackModel.trim()}>
              {t(lang, "providers.addFallback")}
            </button>
          </div>
        </details>
      </div>

      {!compact && (
        <div className="routing-builder">
          <h4>{t(lang, "providers.routing")}</h4>
          <div className="routing-mode">
            <label>
              <input type="radio" name="route-mode" checked={routeMode === "single"} onChange={() => setRouteMode("single")} />
              <span>{t(lang, "providers.singleChain")}</span>
            </label>
            <label>
              <input type="radio" name="route-mode" checked={routeMode === "custom"} onChange={() => setRouteMode("custom")} />
              <span>{t(lang, "providers.customChain")}</span>
            </label>
          </div>
          {routeMode === "custom" && (
            <label htmlFor="route-role">
              <span>{t(lang, "providers.role")}</span>
              <select
                id="route-role"
                value={role}
                onChange={(event) => {
                  const nextRole = event.target.value;
                  setRoleChains({ ...roleChains, [role]: chain });
                  setRole(nextRole);
                  setChain(roleChains[nextRole] ?? []);
                }}
              >
                {(roles.length ? roles : ["chat"]).map((name) => (
                  <option key={name} value={name}>{name}</option>
                ))}
              </select>
            </label>
          )}
          <ol className="chain-list">
            {chain.map((entry, index) => (
              <li key={`${entry}-${index}`}>
                <span>{index === 0 ? t(lang, "providers.primary") : t(lang, "providers.fallbackN", { n: index })}</span>
                <code>{entry}</code>
                <button type="button" aria-label={t(lang, "providers.moveUp")} onClick={() => move(index, -1)} disabled={index === 0}>↑</button>
                <button type="button" aria-label={t(lang, "providers.moveDown")} onClick={() => move(index, 1)} disabled={index === chain.length - 1}>↓</button>
                <button type="button" aria-label={t(lang, "providers.remove")} onClick={() => remove(index)}>×</button>
              </li>
            ))}
            {chain.length === 0 && <li className="empty">{t(lang, "providers.noChain")}</li>}
          </ol>
          <div className="provider-actions">
            <button type="button" onClick={addSelection} disabled={!primaryModel}>{t(lang, "providers.addCurrent")}</button>
            <button type="button" className="primary" onClick={saveRouting} disabled={busy || chain.length === 0}>
              {t(lang, "providers.saveRouting")}
            </button>
          </div>
          {routeMode === "custom" && activeRoleChain.length === 0 && <p className="provider-hint">{t(lang, "providers.roleEmpty")}</p>}
        </div>
      )}

      {status && <p className="provider-status" role="status">{status}</p>}
    </section>
  );
}
