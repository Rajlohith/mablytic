import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { ArticleCard } from "@/components/news/ArticleCard";
import type { ArticleCard as Card } from "@/types";

const base: Card = {
  id: 1, slug: "story-one", title: "Story one headline", summary: "A short summary.", category: "World", author: "Reporter", image_url: "",
  image_alt: "", image_credit: "", read_minutes: 3, is_featured: false, is_demo: false, is_external: true, source_name: "Example Wire",
  source_url: "https://example.com/s", status: "published", published_at: "2026-12-10T10:00:00Z",
};
const IMG = "https://img.example.com/a.jpg";
const THUMB = "https://img.example.com/t.jpg";
const VID = "https://cdn.example.com/clip.mp4";
const mount = (a: Partial<Card>, variant: "stacked" | "list" | "lead" | "row" | "video" = "stacked") =>
  render(<MemoryRouter><ArticleCard article={{ ...base, ...a }} variant={variant} /></MemoryRouter>);

describe("ArticleCard presentations", () => {
  it("image articles keep the image layout", () => {
    const { container } = mount({ image_url: IMG });
    expect(container.querySelector("img")?.getAttribute("src")).toBe(IMG);
    expect(screen.queryByTestId("video-play-overlay")).toBeNull();
    expect(screen.queryByTestId("text-card")).toBeNull();
  });

  it.each(["stacked", "list", "lead", "row", "video"] as const)("video articles show thumbnail + play overlay in the %s layout", (variant) => {
    const { container } = mount({ video_url: VID, video_thumbnail_url: THUMB, image_url: IMG }, variant);
    expect(container.querySelector("img")?.getAttribute("src")).toBe(THUMB);
    expect(screen.getByTestId("video-play-overlay")).toBeInTheDocument();
    expect(screen.getByText("Video")).toBeInTheDocument();
    // Static in listings: no player, no controls, no autoplay, nothing to download.
    expect(container.querySelector("video, iframe, source")).toBeNull();
    expect(container.querySelector("[controls], [autoplay]")).toBeNull();
  });

  it("video card links to the internal article page, never the raw file", () => {
    const { container } = mount({ video_url: VID, video_thumbnail_url: THUMB });
    const hrefs = Array.from(container.querySelectorAll("a")).map((a) => a.getAttribute("href"));
    expect(hrefs.length).toBeGreaterThan(0);
    expect(hrefs.every((h) => h === "/article/story-one")).toBe(true);
    expect(container.innerHTML).not.toContain(`href="${VID}"`);
  });

  it("falls back to the article image, then to a designed placeholder", () => {
    const first = mount({ video_url: VID, image_url: IMG });
    expect(first.container.querySelector("img")?.getAttribute("src")).toBe(IMG);
    first.unmount();
    mount({ video_url: VID });
    expect(screen.getByTestId("video-placeholder")).toBeInTheDocument();
    expect(screen.getByTestId("video-play-overlay")).toBeInTheDocument();
  });

  it("a failed thumbnail keeps a video-labelled card with the headline and summary", () => {
    const { container } = mount({ video_url: VID, video_thumbnail_url: THUMB });
    fireEvent.error(container.querySelector("img")!);
    expect(container.querySelector("img")).toBeNull(); // not retried, no broken icon
    expect(screen.getByTestId("video-placeholder")).toBeInTheDocument();
    expect(screen.getByText("Video")).toBeInTheDocument();
    expect(screen.getByText("Story one headline")).toBeInTheDocument();
    expect(screen.getByText("A short summary.")).toBeInTheDocument();
  });

  it("articles with neither image nor video render a text row without a media box", () => {
    const { container } = mount({});
    const card = screen.getByTestId("text-card");
    expect(container.querySelector("img, video, [data-testid=video-thumb]")).toBeNull();
    // The headline also appears in the "Read story" link's screen-reader-only text, so check it by role.
    expect(within(card).getByRole("heading", { name: "Story one headline" })).toBeInTheDocument();
    for (const text of ["World", "A short summary.", "Example Wire"]) expect(within(card).getByText(new RegExp(text))).toBeInTheDocument();
    expect(within(card).getByRole("link", { name: /Read story/ })).toHaveAttribute("href", "/article/story-one");
  });

  it("whitespace-only media counts as missing", () => {
    mount({ image_url: "   ", video_url: "  " });
    expect(screen.getByTestId("text-card")).toBeInTheDocument();
  });

  it("a failed image switches to the text presentation and keeps the article text", () => {
    const { container } = mount({ image_url: IMG });
    fireEvent.error(container.querySelector("img")!);
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByTestId("text-card")).toBeInTheDocument();
    expect(screen.getByText("Story one headline")).toBeInTheDocument();
  });
});
