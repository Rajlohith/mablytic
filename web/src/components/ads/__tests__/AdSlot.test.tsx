import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/api/client";
import { AdSlot, resetAdTracking } from "@/components/ads/AdSlot";
import { AuthProvider } from "@/context/AuthContext";
import type { Ad } from "@/types";

const api = vi.hoisted(() => ({
  recordImpression: vi.fn(),
  recordClick: vi.fn(),
  logInteraction: vi.fn(),
}));
vi.mock("@/api/services", () => ({ adsApi: api }));

class MockIntersectionObserver {
  static instances: MockIntersectionObserver[] = [];
  callback: IntersectionObserverCallback;
  disconnect = vi.fn();
  constructor(callback: IntersectionObserverCallback) {
    this.callback = callback;
    MockIntersectionObserver.instances.push(this);
  }
  observe = vi.fn();
  unobserve = vi.fn();
  takeRecords = vi.fn(() => []);
  trigger(): void {
    this.callback([{ isIntersecting: true } as IntersectionObserverEntry], this as unknown as IntersectionObserver);
  }
}

vi.stubGlobal("IntersectionObserver", MockIntersectionObserver);

const ad: Ad = {
  id: 1, title: "A better cup", content: "Small-lot beans.", category: "food", variant: "A", image_url: "/art/ads/x.svg",
  advertiser: "Harrow Roasters", destination_url: "https://example.com/x", placement: "feed", status: "active",
  start_date: null, end_date: null, campaign_id: null,
};
const trackedAd = { ...ad, decision_id: "decision-1" };
const wrap = (ui: React.ReactElement) => render(<MemoryRouter><AuthProvider>{ui}</AuthProvider></MemoryRouter>);

afterEach(() => {
  resetAdTracking();
  MockIntersectionObserver.instances = [];
  vi.resetAllMocks();
  vi.useRealTimers();
});

describe("AdSlot", () => {
  it.each(["feed", "sidebar", "inline", "banner"] as const)("labels the %s layout 'Advertisement'", (layout) => {
    const { container } = wrap(<AdSlot ad={ad} layout={layout} />);
    expect(screen.getByText("Advertisement")).toBeInTheDocument();
    expect(container.textContent?.toLowerCase()).not.toContain("sponsor");
  });

  it("links out safely in a new tab", () => {
    wrap(<AdSlot ad={ad} layout="feed" />);
    const link = screen.getByRole("link");
    expect(link).toHaveAttribute("href", "https://example.com/x");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
  });

  it("never renders a javascript: destination as a link", () => {
    wrap(<AdSlot ad={{ ...ad, destination_url: "javascript:alert(1)" }} layout="feed" />);
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByText("A better cup")).toBeInTheDocument();
  });

  it("is not clickable without a destination", () => {
    wrap(<AdSlot ad={{ ...ad, destination_url: "" }} layout="inline" />);
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("shows a labelled fallback when no ad is available", () => {
    wrap(<AdSlot ad={null} layout="sidebar" />);
    expect(screen.getByText("Advertisement")).toBeInTheDocument();
    expect(screen.getByText(/No advertisement is available/)).toBeInTheDocument();
  });

  it("renders nothing for a repeating slot with no ad", () => {
    const { container } = wrap(<AdSlot ad={null} layout="feed" quiet />);
    expect(container.querySelector("[data-ad-layout]")).toBeNull();
  });

  it("records a successful impression after the visibility threshold", async () => {
    api.recordImpression.mockResolvedValue({ impression_id: "impression-1" });
    wrap(<AdSlot ad={trackedAd} layout="feed" />);
    MockIntersectionObserver.instances.at(-1)?.trigger();

    await waitFor(() => expect(api.recordImpression).toHaveBeenCalledWith("decision-1", 1, expect.any(AbortSignal)));
    expect(api.recordImpression).toHaveBeenCalledTimes(1);
  });

  it("retries transient impression failures at most twice", async () => {
    vi.useFakeTimers();
    api.recordImpression
      .mockRejectedValueOnce(new ApiError(503, "temporary"))
      .mockRejectedValueOnce(new ApiError(429, "temporary"))
      .mockResolvedValueOnce({ impression_id: "impression-1" });
    wrap(<AdSlot ad={trackedAd} layout="feed" />);
    MockIntersectionObserver.instances.at(-1)?.trigger();

    await act(async () => {
      await vi.runAllTimersAsync();
    });
    expect(api.recordImpression).toHaveBeenCalledTimes(3);
    expect(api.recordImpression).toHaveBeenLastCalledWith("decision-1", 1, expect.any(AbortSignal));
  });

  it("does not retry permanent impression failures", async () => {
    api.recordImpression.mockRejectedValue(new ApiError(403, "forbidden"));
    wrap(<AdSlot ad={trackedAd} layout="feed" />);
    MockIntersectionObserver.instances.at(-1)?.trigger();

    await waitFor(() => expect(api.recordImpression).toHaveBeenCalledTimes(1));
  });

  it.each([401, 404, 422])("does not retry HTTP %s impression failures", async (status) => {
    api.recordImpression.mockRejectedValue(new ApiError(status, "permanent"));
    wrap(<AdSlot ad={trackedAd} layout="feed" />);
    MockIntersectionObserver.instances.at(-1)?.trigger();
    await waitFor(() => expect(api.recordImpression).toHaveBeenCalledTimes(1));
  });

  it("retries HTTP 408 and network failures", async () => {
    vi.useFakeTimers();
    api.recordImpression
      .mockRejectedValueOnce(new ApiError(408, "timeout"))
      .mockRejectedValueOnce(new TypeError("network unavailable"))
      .mockResolvedValueOnce({ impression_id: "impression-1" });
    wrap(<AdSlot ad={trackedAd} layout="feed" />);
    MockIntersectionObserver.instances.at(-1)?.trigger();
    await act(async () => { await vi.runAllTimersAsync(); });
    expect(api.recordImpression).toHaveBeenCalledTimes(3);
  });

  it("cancels retry delay and request work when unmounted", async () => {
    vi.useFakeTimers();
    api.recordImpression.mockRejectedValue(new ApiError(503, "temporary"));
    const view = wrap(<AdSlot ad={trackedAd} layout="feed" />);
    MockIntersectionObserver.instances.at(-1)?.trigger();
    await act(async () => { await Promise.resolve(); });
    view.unmount();
    await act(async () => { await vi.runAllTimersAsync(); });
    expect(api.recordImpression).toHaveBeenCalledTimes(1);
  });

  it("waits for an in-flight impression before recording a click", async () => {
    let resolveImpression!: (value: { impression_id: string }) => void;
    api.recordImpression.mockImplementation(() => new Promise((resolve) => { resolveImpression = resolve; }));
    api.recordClick.mockResolvedValue({ click_id: 1 });
    wrap(<AdSlot ad={trackedAd} layout="feed" />);
    MockIntersectionObserver.instances.at(-1)?.trigger();
    fireEvent.click(screen.getByRole("link"));
    expect(api.recordClick).not.toHaveBeenCalled();

    resolveImpression({ impression_id: "impression-1" });
    await waitFor(() => expect(api.recordClick).toHaveBeenCalledWith("impression-1", 1, expect.any(AbortSignal)));
  });

  it("suppresses duplicate click and aux-click submissions", async () => {
    api.recordImpression.mockResolvedValue({ impression_id: "impression-1" });
    api.recordClick.mockResolvedValue({ click_id: 1 });
    wrap(<AdSlot ad={trackedAd} layout="feed" />);
    MockIntersectionObserver.instances.at(-1)?.trigger();
    await waitFor(() => expect(api.recordImpression).toHaveBeenCalledTimes(1));

    const link = screen.getByRole("link");
    fireEvent.click(link);
    fireEvent(link, new MouseEvent("auxclick", { bubbles: true, button: 1 }));
    fireEvent.click(link);
    await waitFor(() => expect(api.recordClick).toHaveBeenCalledTimes(1));
  });

  it("retries transient click failures without delaying navigation", async () => {
    vi.useFakeTimers();
    api.recordImpression.mockResolvedValue({ impression_id: "impression-1" });
    api.recordClick
      .mockRejectedValueOnce(new ApiError(503, "temporary"))
      .mockResolvedValueOnce({ click_id: 1 });
    wrap(<AdSlot ad={trackedAd} layout="feed" />);
    MockIntersectionObserver.instances.at(-1)?.trigger();
    await act(async () => { await Promise.resolve(); });

    fireEvent.click(screen.getByRole("link"));
    await act(async () => { await vi.runAllTimersAsync(); });
    expect(api.recordClick).toHaveBeenCalledTimes(2);
  });

  it("does not associate a late impression response with a replacement ad", async () => {
    let resolveOld!: (value: { impression_id: string }) => void;
    api.recordImpression.mockImplementationOnce(() => new Promise((resolve) => { resolveOld = resolve; }));
    api.recordImpression.mockResolvedValueOnce({ impression_id: "impression-2" });
    api.recordClick.mockResolvedValue({ click_id: 2 });
    const view = wrap(<AdSlot ad={trackedAd} layout="feed" />);
    MockIntersectionObserver.instances.at(-1)?.trigger();

    const replacement = { ...trackedAd, id: 2, decision_id: "decision-2" };
    view.rerender(<MemoryRouter><AuthProvider><AdSlot ad={replacement} layout="feed" /></AuthProvider></MemoryRouter>);
    MockIntersectionObserver.instances.at(-1)?.trigger();
    resolveOld({ impression_id: "impression-1" });

    await waitFor(() => expect(api.recordImpression).toHaveBeenCalledWith("decision-2", 2, expect.any(AbortSignal)));
    fireEvent.click(screen.getByRole("link"));
    await waitFor(() => expect(api.recordClick).toHaveBeenCalledWith("impression-2", 2, expect.any(AbortSignal)));
    expect(api.recordClick).not.toHaveBeenCalledWith("impression-1", 2);
  });
});
