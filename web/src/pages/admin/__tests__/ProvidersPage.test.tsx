import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import ProvidersPage from "../ProvidersPage";

const names = ["GNews", "Mediastack", "NewsAPI", "WorldNewsAPI", "NewsData.io", "GDELT"];
const base = { configured: true, interval_hours: 72, last_attempt_at: null, last_success_at: null, last_added: null, last_error: null };
const rows = names.map((provider) => provider === "GDELT"
  ? { ...base, provider, requires_api_key: false, auth_label: "Public API - No API key required", enabled: true, requests_24h: 0, requests_30d: 1,
      quota_status: "Rate-limited; no fixed daily/monthly allowance published", rate_limit_note: "At least 5 seconds between API requests", max_articles_per_request: 10 }
  : { ...base, provider, configured: false, enabled: false, disabled_reason: "No API key configured.", auth_label: "API key missing" });

afterEach(() => vi.restoreAllMocks());

describe("ProvidersPage", () => {
  it("shows all six providers including GDELT from the backend response and makes only the one read call", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(rows), { status: 200, headers: { "Content-Type": "application/json" } }));
    vi.stubGlobal("fetch", fetchMock);
    render(<ProvidersPage />);
    for (const n of names) expect(await screen.findByRole("rowheader", { name: n })).toBeInTheDocument();
    expect(screen.getByText("Public API - No API key required")).toBeInTheDocument();
    expect(screen.getByText(/At least 5 seconds between API requests/)).toBeInTheDocument();
    expect(screen.getByText(/no fixed daily\/monthly allowance published/)).toBeInTheDocument();
    expect(screen.getAllByText("72 h")).toHaveLength(6);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String((fetchMock.mock.calls[0] as unknown[])[0])).toContain("/admin/news/providers");
  });
});
