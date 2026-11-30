import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AuthProvider } from "@/context/AuthContext";
import { useAdPool } from "@/hooks/useAdPool";
import type { Ad } from "@/types";

const ad = (id: number, placement: Ad["placement"]): Ad => ({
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
});

function Probe() {
  const pool = useAdPool({ banner: 4, sidebar: 4, feed: 9 }, "batch-test");
  return <output data-testid="pool">{pool.loading ? "loading" : JSON.stringify({
    banner: pool.get("banner", 0)?.id ?? null,
    sidebar: pool.get("sidebar", 0)?.id ?? null,
    feed: pool.get("feed", 0)?.id ?? null,
  })}</output>;
}

describe("useAdPool batch retrieval", () => {
  it("uses one request and preserves banner/sidebar/feed deduplication order", async () => {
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
    expect(JSON.parse(String(options.body))).toEqual({
      placements: {
        banner: { count: 4, exclude_ids: [] },
        sidebar: { count: 4, exclude_ids: [] },
        feed: { count: 9, exclude_ids: [] },
      },
    });
  });
});
