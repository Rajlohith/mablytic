import { describe, expect, it } from "vitest";
import { adLifecycle, destinationProblem } from "@/lib/adLifecycle";
import { AD_PLACEMENTS_BY_PAGE } from "@/lib/adPlacements";

const NOW = new Date("2026-12-11T12:00:00Z").getTime();

describe("adLifecycle", () => {
  it("separates active, scheduled, expired, paused and draft", () => {
    expect(adLifecycle({ status: "active", start_date: null, end_date: null }, NOW)).toBe("active");
    expect(adLifecycle({ status: "active", start_date: "2026-12-20T00:00:00Z", end_date: null }, NOW)).toBe("scheduled");
    expect(adLifecycle({ status: "active", start_date: null, end_date: "2026-12-01T00:00:00Z" }, NOW)).toBe("expired");
    expect(adLifecycle({ status: "paused", start_date: null, end_date: null }, NOW)).toBe("paused");
    expect(adLifecycle({ status: "draft", start_date: null, end_date: null }, NOW)).toBe("draft");
  });
});

describe("destinationProblem", () => {
  it("accepts landing pages and an empty value", () => {
    expect(destinationProblem("", "", "")).toBeNull();
    expect(destinationProblem("https://example.com/offer", "https://cdn.example.com/a.mp4", "/art/x.svg")).toBeNull();
  });
  it("rejects unsafe schemes, media files and the creative's own media", () => {
    expect(destinationProblem("javascript:alert(1)", "", "")).not.toBeNull();
    expect(destinationProblem("https://cdn.example.com/a.mp4", "", "")).not.toBeNull();
    expect(destinationProblem("https://cdn.example.com/a.gif", "", "")).not.toBeNull();
    expect(destinationProblem("https://cdn.example.com/watch", "https://cdn.example.com/watch", "")).not.toBeNull();
  });
});

describe("advertisement placement inventory", () => {
  it("every public page that shows ads asks for several slots, and none is home-only", () => {
    const pages = Object.keys(AD_PLACEMENTS_BY_PAGE);
    expect(pages).toEqual(expect.arrayContaining(["home", "section", "article", "search", "accountFeed"]));
    for (const page of pages) {
      const total = Object.values(AD_PLACEMENTS_BY_PAGE[page as keyof typeof AD_PLACEMENTS_BY_PAGE].counts).reduce((a, b) => a + b, 0);
      expect(total, page).toBeGreaterThanOrEqual(3);
    }
    const nonHome = pages.filter((p) => p !== "home");
    expect(nonHome.length).toBeGreaterThanOrEqual(4);
  });
  it("context matches the page type", () => {
    expect(AD_PLACEMENTS_BY_PAGE.article.context).toBe("article");
    expect(AD_PLACEMENTS_BY_PAGE.section.context).toBe("section");
  });
});
