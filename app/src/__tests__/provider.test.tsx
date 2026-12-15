import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ProviderStudio } from "../ProviderStudio";

const baseRows = [
  { id: "pollinations", name: "Pollinations (free)", auth: "none", local: false, connected: true, base_url: "https://text.pollinations.ai/openai", masked_hint: "No key needed" },
  { id: "groq", name: "Groq", auth: "bearer", local: false, connected: false, base_url: "https://api.groq.com/openai/v1", masked_hint: "Not connected" },
  { id: "openai_api", name: "OpenAI API", auth: "bearer", local: false, connected: false, base_url: "https://api.openai.com/v1", masked_hint: "Not connected" },
  { id: "anthropic", name: "Anthropic", auth: "x-api-key", local: false, connected: false, base_url: "https://api.anthropic.com/v1", masked_hint: "Not connected" },
  { id: "gemini", name: "Gemini", auth: "bearer", local: false, connected: false, base_url: "https://generativelanguage.googleapis.com/v1beta/", masked_hint: "Not connected" },
  { id: "ollama", name: "Ollama", auth: "none", local: true, connected: true, base_url: "http://localhost:11434", masked_hint: "Local endpoint" },
];
const rows = [
  ...baseRows,
  ...Array.from({ length: 58 }, (_, index) => ({
    id: `provider-${index}`,
    name: `Extra Provider ${index}`,
    auth: "bearer",
    local: false,
    connected: false,
    base_url: `https://provider-${index}.example/v1`,
    masked_hint: "Not connected",
  })),
];

function fakeSend() {
  const calls: Array<{ method: string; params: Record<string, unknown> }> = [];
  const send = vi.fn(async (method: string, params: Record<string, unknown> = {}) => {
    calls.push({ method, params });
    if (method === "providers.list") return { providers: rows, count: rows.length };
    if (method === "routes.get") {
      return {
        routes: { chat: ["pollinations:openai"], vision: [], planner: [] },
        roles: ["chat", "fast_voice", "deep_worker", "vision", "planner", "summariser", "council"],
      };
    }
    if (method === "providers.models") {
      return {
        models: [
          { id: "llama-3.3-70b-versatile", label: "Llama 3.3 70B", source: "live" },
          { id: "llama-3.1-8b-instant", label: "Llama 3.1 8B", source: "live" },
        ],
        live: true,
        error: null,
      };
    }
    if (method === "provider.set_key") return { provider: params["provider"], saved: true };
    if (method === "routes.set") return { saved: true, routes: params["routes"] ?? {} };
    return {};
  });
  return { send, calls };
}

describe("ProviderStudio", () => {
  it("loads all providers and filters by search and free/local", async () => {
    const { send } = fakeSend();
    render(<ProviderStudio send={send} />);
    await waitFor(() => expect(screen.getAllByText("Extra Provider 57").length).toBeGreaterThan(0));

    const search = screen.getByLabelText("Search all providers");
    await userEvent.type(search, "groq");
    const catalog = () => within(screen.getByRole("listbox", { name: "Provider catalog" }));
    expect(catalog().getByRole("option", { name: /Groq/ })).toBeInTheDocument();
    expect(catalog().queryByRole("option", { name: /OpenAI API/ })).toBeNull();

    await userEvent.clear(search);
    await userEvent.selectOptions(screen.getByLabelText("Provider filter"), "free");
    expect(catalog().getByRole("option", { name: /Pollinations/ })).toBeInTheDocument();
    expect(catalog().getByRole("option", { name: /Ollama/ })).toBeInTheDocument();
    expect(catalog().queryByRole("option", { name: /Groq/ })).toBeNull();
  });

  it("discovers models, accepts a custom ID and saves the chain", async () => {
    const { send, calls } = fakeSend();
    render(<ProviderStudio send={send} />);
    await waitFor(() => expect(screen.getAllByText("Extra Provider 57").length).toBeGreaterThan(0));
    await userEvent.click(within(screen.getByRole("listbox", { name: "Provider catalog" })).getByRole("option", { name: /Groq/ }));
    await userEvent.type(screen.getByLabelText("API key"), "gsk-test-value");
    await userEvent.click(screen.getByRole("button", { name: "Discover models" }));
    await screen.findByRole("option", { name: /Llama 3.3 70B/ });

    const custom = screen.getByLabelText("Or type a custom model ID");
    await userEvent.type(custom, "my-custom-model");
    expect(custom).toHaveValue("my-custom-model");
    await userEvent.click(screen.getByRole("button", { name: "Save provider" }));
    await waitFor(() => expect(calls.some((call) => call.method === "routes.set")).toBe(true));
    const routing = calls.find((call) => call.method === "routes.set")!;
    expect(JSON.stringify(routing.params)).toContain("groq:my-custom-model");
  });

  it("adds and reorders a fallback chain, then saves it", async () => {
    const { send, calls } = fakeSend();
    render(<ProviderStudio send={send} />);
    await waitFor(() => expect(screen.getAllByText("Extra Provider 57").length).toBeGreaterThan(0));
    await screen.findByText("pollinations:openai");
    await userEvent.click(screen.getByText("Add backup / fallback models (optional)"));
    await userEvent.selectOptions(screen.getByLabelText("Fallback provider"), "groq");
    await userEvent.type(screen.getByLabelText("Fallback model ID"), "llama-3.3-70b-versatile");
    await userEvent.click(screen.getByRole("button", { name: "Add fallback" }));
    await screen.findByText("groq:llama-3.3-70b-versatile");

    await userEvent.click(screen.getAllByRole("button", { name: "Move up" })[1]);
    await userEvent.click(screen.getByRole("button", { name: "Save routing" }));
    await waitFor(() => expect(calls.some((call) => call.method === "routes.set")).toBe(true));
    const saved = calls.filter((call) => call.method === "routes.set").at(-1)!;
    const chain = saved.params["apply_all_chain"] as string[];
    expect(chain[0]).toBe("groq:llama-3.3-70b-versatile");
  });
});
