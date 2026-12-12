import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AdSlot, DEFAULT_CTA, resetAdTracking } from "@/components/ads/AdSlot";
import { AuthProvider } from "@/context/AuthContext";
import type { Ad } from "@/types";

const api = vi.hoisted(() => ({ recordImpression: vi.fn(), recordClick: vi.fn(), logInteraction: vi.fn() }));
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

const LANDING = "https://advertiser.example.com/landing";
const ad: Ad = {
  id: 7, title: "Quillstack", content: "Commit messages.", category: "tech", variant: "A", image_url: "/art/ads/q.svg",
  media_url: "https://demo-media.example.com/ads/q.mp4", media_type: "video", advertiser: "Quillstack", destination_url: LANDING,
  call_to_action: "Try the commit helper", placement: "feed", status: "active", start_date: null, end_date: null, campaign_id: null,
};
const tracked = { ...ad, decision_id: "decision-7" };
const wrap = (ui: React.ReactElement) => render(<MemoryRouter><AuthProvider>{ui}</AuthProvider></MemoryRouter>);

afterEach(() => {
  resetAdTracking();
  MockIntersectionObserver.instances = [];
  vi.resetAllMocks();
});

describe("advertisement call-to-action", () => {
  it.each(["feed", "sidebar", "inline", "banner"] as const)("shows a visible CTA button in the %s layout", (layout) => {
    const { container } = wrap(<AdSlot ad={ad} layout={layout} />);
    const cta = container.querySelector("[data-ad-cta]");
    expect(cta).not.toBeNull();
    expect(cta?.textContent).toBe("Try the commit helper");
  });

  it("falls back to Learn More when no label is configured (empty or whitespace)", () => {
    expect(DEFAULT_CTA).toBe("Learn More");
    const first = wrap(<AdSlot ad={{ ...ad, call_to_action: "" }} layout="feed" />);
    expect(first.container.querySelector("[data-ad-cta]")?.textContent).toBe("Learn More");
    first.unmount();
    const second = wrap(<AdSlot ad={{ ...ad, call_to_action: "   " }} layout="feed" />);
    expect(second.container.querySelector("[data-ad-cta]")?.textContent).toBe("Learn More");
  });

  it("renders a 60-character label in full", () => {
    const label = "x".repeat(60);
    const { container } = wrap(<AdSlot ad={{ ...ad, call_to_action: label }} layout="feed" />);
    expect(container.querySelector("[data-ad-cta]")?.textContent).toBe(label);
  });

  it("navigates to the advertiser destination, never the media URL", () => {
    wrap(<AdSlot ad={ad} layout="feed" />);
    const link = screen.getByRole("link");
    expect(link).toHaveAttribute("href", LANDING);
    expect(link.getAttribute("href")).not.toBe(ad.media_url);
    expect(link.getAttribute("href")).not.toBe(ad.image_url);
    expect(link.querySelector("[data-ad-cta]")).not.toBeNull(); // the button is the link's own content
  });

  it("shows no CTA when there is no safe destination", () => {
    for (const destination_url of ["", "javascript:alert(1)"]) {
      const { container, unmount } = wrap(<AdSlot ad={{ ...ad, destination_url }} layout="feed" />);
      expect(container.querySelector("[data-ad-cta]")).toBeNull();
      unmount();
    }
  });

  it("records exactly one click however many times the CTA is activated", async () => {
    api.recordImpression.mockResolvedValue({ impression_id: "impression-7" });
    api.recordClick.mockResolvedValue({ click_id: 1 });
    const { container } = wrap(<AdSlot ad={tracked} layout="feed" />);
    MockIntersectionObserver.instances.at(-1)?.trigger();
    await waitFor(() => expect(api.recordImpression).toHaveBeenCalledTimes(1));

    fireEvent.click(container.querySelector("[data-ad-cta]")!); // bubbles to the card's single handler
    fireEvent.click(screen.getByRole("link"));
    fireEvent(screen.getByRole("link"), new MouseEvent("auxclick", { bubbles: true, button: 1 }));
    await waitFor(() => expect(api.recordClick).toHaveBeenCalledTimes(1));
    expect(api.recordClick).toHaveBeenCalledWith("impression-7", 7, expect.any(AbortSignal));
    expect(api.recordImpression).toHaveBeenCalledTimes(1); // impression and click stay separate
  });

  it("a right-click is not a click interaction", async () => {
    api.recordImpression.mockResolvedValue({ impression_id: "impression-7" });
    wrap(<AdSlot ad={tracked} layout="feed" />);
    MockIntersectionObserver.instances.at(-1)?.trigger();
    await waitFor(() => expect(api.recordImpression).toHaveBeenCalled());
    fireEvent(screen.getByRole("link"), new MouseEvent("auxclick", { bubbles: true, button: 2 }));
    expect(api.recordClick).not.toHaveBeenCalled();
  });

  it("never blocks navigation: no preventDefault, no dialog, even when tracking fails", async () => {
    const alertSpy = vi.spyOn(window, "alert").mockImplementation(() => undefined);
    api.recordImpression.mockResolvedValue({ impression_id: "impression-7" });
    api.recordClick.mockRejectedValue(new TypeError("network down"));
    wrap(<AdSlot ad={tracked} layout="feed" />);
    MockIntersectionObserver.instances.at(-1)?.trigger();
    await waitFor(() => expect(api.recordImpression).toHaveBeenCalledTimes(1));

    const link = screen.getByRole("link");
    const event = new MouseEvent("click", { bubbles: true, cancelable: true });
    link.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(false); // the browser still follows the href
    await waitFor(() => expect(api.recordClick).toHaveBeenCalled());
    expect(alertSpy).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByText(/thank you/i)).toBeNull();
  });

  it("an impression is recorded only after the ad is actually in view", async () => {
    api.recordImpression.mockResolvedValue({ impression_id: "impression-7" });
    wrap(<AdSlot ad={tracked} layout="feed" />);
    expect(api.recordImpression).not.toHaveBeenCalled();
    MockIntersectionObserver.instances.at(-1)?.trigger();
    MockIntersectionObserver.instances.at(-1)?.trigger();
    await waitFor(() => expect(api.recordImpression).toHaveBeenCalledTimes(1));
  });
});
