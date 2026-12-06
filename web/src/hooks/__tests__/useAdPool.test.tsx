import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AuthProvider } from "@/context/AuthContext";
import { useAdPool } from "@/hooks/useAdPool";
import type { Ad } from "@/types";

const ad = (id: number, placement: Ad["placement"], decision_id?: string): Ad => ({
  id,
  title: `Ad ${id}`,
  content: "content",
  category: "tech",
  variant: "A",
  image_url: null,
  advertiser: null,
  destination_url: null,
  placement,
  status: "active",
  start_date: null,
  end_date: null,
  campaign_id: null,
  decision_id,
});

function Probe({ poolKey = "batch-test" }: { poolKey?: string }) {
  const pool = useAdPool({ banner: 4, sidebar: 4, feed: 9 }, poolKey);
  const values = JSON.stringify({
    banner: pool.get("banner", 0)?.id ?? null,
    sidebar: pool.get("sidebar", 0)?.id ?? null,
    feed: pool.get("feed", 0)?.id ?? null,
  });
  return <output data-testid="pool">{pool.loading ? `loading:${values}` : values}</output>;
}

describe("useAdPool batch retrieval", () => {
  it("uses one request and preserves placement-local response order", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        placements: {
          banner: [ad(1, "any")],
          sidebar: [ad(1, "any"), ad(2, "any")],
          feed: [ad(2, "any"), ad(3, "any")],
        },
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<AuthProvider><Probe /></AuthProvider>);
    await waitFor(() => expect(screen.getByTestId("pool")).toHaveTextContent(
      JSON.stringify({ banner: 1, sidebar: 2, feed: 3 }),
    ));

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, options] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toContain("/public/ads/batch");
    expect(options.method).toBe("POST");
    expect(options.credentials).toBe("include");
    expect(JSON.parse(String(options.body))).toEqual({
      placements: {
        banner: { count: 4, exclude_ids: [] },
        sidebar: { count: 4, exclude_ids: [] },
        feed: { count: 9, exclude_ids: [] },
      },
    });
  });

  it("does not expose the previous pool while a new request is loading", async () => {
    const firstResponse = {
      placements: {
        banner: [ad(10, "banner")],
        sidebar: [],
        feed: [],
      },
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, json: async () => firstResponse })
      .mockImplementationOnce(() => new Promise(() => undefined));
    vi.stubGlobal("fetch", fetchMock);

    const view = render(<AuthProvider><Probe /></AuthProvider>);
    await waitFor(() => expect(screen.getByTestId("pool")).toHaveTextContent("10"));
    view.rerender(<AuthProvider><Probe poolKey="next-page" /></AuthProvider>);
    await waitFor(() => expect(screen.getByTestId("pool")).toHaveTextContent(
      `loading:${JSON.stringify({ banner: null, sidebar: null, feed: null })}`,
    ));
  });

  it("deduplicates by priority without changing retained decision IDs or inputs", async () => {
    const response = {
      placements: {
        banner: [ad(1, "banner", "banner-decision")],
        sidebar: [ad(1, "sidebar", "sidebar-decision"), ad(2, "sidebar", "sidebar-2")],
        inline: [ad(1, "inline", "inline-decision")],
        feed: [ad(2, "feed", "feed-2"), ad(3, "feed", "feed-3")],
      },
    };
    const original = structuredClone(response);
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => response });
    vi.stubGlobal("fetch", fetchMock);

    function DecisionProbe() {
      const pool = useAdPool({ banner: 1, sidebar: 2, inline: 1, feed: 2 }, "priority-test");
      return <output data-testid="decisions">{JSON.stringify({
        banner: pool.get("banner", 0)?.decision_id ?? null,
        sidebar: pool.get("sidebar", 0)?.decision_id ?? null,
        sidebar2: pool.get("sidebar", 1)?.decision_id ?? null,
        inline: pool.get("inline", 0)?.decision_id ?? null,
        feed: pool.get("feed", 0)?.decision_id ?? null,
        feed2: pool.get("feed", 1)?.decision_id ?? null,
      })}</output>;
    }

    render(<AuthProvider><DecisionProbe /></AuthProvider>);
    await waitFor(() => expect(screen.getByTestId("decisions")).toHaveTextContent(JSON.stringify({
      banner: "banner-decision",
      sidebar: "sidebar-2",
      sidebar2: null,
      inline: null,
      feed: "feed-3",
      feed2: null,
    })));
    expect(response).toEqual(original);
  });

  it("ignores an older response that resolves after the newer pool request", async () => {
    let resolveOld!: (value: unknown) => void;
    let resolveNew!: (value: unknown) => void;
    const fetchMock = vi.fn()
      .mockImplementationOnce(() => new Promise((resolve) => { resolveOld = resolve; }))
      .mockImplementationOnce(() => new Promise((resolve) => { resolveNew = resolve; }));
    vi.stubGlobal("fetch", fetchMock);
    const view = render(<AuthProvider><Probe /></AuthProvider>);
    view.rerender(<AuthProvider><Probe poolKey="new-request" /></AuthProvider>);
    resolveNew({ ok: true, json: async () => ({ placements: { banner: [ad(20, "banner")] } }) });
    await waitFor(() => expect(screen.getByTestId("pool")).toHaveTextContent(JSON.stringify({ banner: 20, sidebar: null, feed: null })));
    resolveOld({ ok: true, json: async () => ({ placements: { banner: [ad(10, "banner")] } }) });
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(screen.getByTestId("pool")).toHaveTextContent("20");
    expect(screen.getByTestId("pool")).not.toHaveTextContent("10");
  });
});
