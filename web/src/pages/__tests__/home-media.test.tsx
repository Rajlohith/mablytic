import { render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "@/context/AuthContext";
import HomePage from "@/pages/HomePage";
import type { ArticleCard } from "@/types";

const api = vi.hoisted(() => ({
  list: vi.fn(),
  sections: vi.fn(),
  publicAdsBatch: vi.fn(),
  personalizedBatch: vi.fn(),
  recordImpression: vi.fn(),
  recordClick: vi.fn(),
  logInteraction: vi.fn(),
}));
vi.mock("@/api/services", () => ({
  articlesApi: { list: api.list, sections: api.sections },
  adsApi: { publicAdsBatch: api.publicAdsBatch, personalizedBatch: api.personalizedBatch, recordImpression: api.recordImpression, recordClick: api.recordClick, logInteraction: api.logInteraction },
}));
vi.stubGlobal("IntersectionObserver", class { observe = vi.fn(); unobserve = vi.fn(); disconnect = vi.fn(); takeRecords = vi.fn(() => []); });

let n = 0;
const make = (title: string, extra: Partial<ArticleCard>): ArticleCard => ({
  id: ++n, slug: `s-${n}`, title, summary: `${title} summary.`, category: "World", author: "Desk", image_url: "", image_alt: "", image_credit: "",
  read_minutes: 3, is_featured: false, is_demo: false, is_external: true, source_name: "Wire", source_url: "https://example.com", status: "published",
  published_at: "2026-12-10T10:00:00Z", ...extra,
});
const IMG = "https://img.example.com/a.jpg";
const image = [make("Image story one", { image_url: IMG }), make("Image story two", { image_url: IMG })];
const video = [make("Video story one", { video_url: "https://cdn.example.com/a.mp4", video_thumbnail_url: "https://img.example.com/t.jpg" }),
               make("Video story two", { video_url: "https://cdn.example.com/b.mp4", image_url: IMG })];
const text = [make("Text only story one", {}), make("Text only story two", {})];
const page = (items: ArticleCard[]) => ({ items, total: items.length, page: 1, page_size: 12 });

beforeEach(() => {
  vi.resetAllMocks();
  api.publicAdsBatch.mockResolvedValue({ placements: {} });
  api.personalizedBatch.mockResolvedValue({ placements: {} });
  api.sections.mockResolvedValue([{ name: "World", count: 2, items: image }]);
  api.list.mockImplementation(async (q: { featured?: boolean; media?: string }) => {
    if (q.featured) return page([...image, ...video]); // a featured video article must not stay in the image lead
    if (q.media === "video") return page(video);
    if (q.media === "text") return page(text);
    return page(image);
  });
});

const mount = () => render(<MemoryRouter><AuthProvider><HomePage /></AuthProvider></MemoryRouter>);

describe("homepage media sections", () => {
  it("shows image, video and text-only stories in their own sections", async () => {
    mount();
    const videoSection = await screen.findByTestId("video-stories");
    const textSection = await screen.findByTestId("text-stories");
    expect(within(videoSection).getByRole("heading", { name: "Video stories" })).toBeInTheDocument();
    expect(within(textSection).getByRole("heading", { name: "More stories" })).toBeInTheDocument();
    expect(within(videoSection).getAllByTestId("video-play-overlay")).toHaveLength(2);
    expect(within(textSection).getAllByTestId("text-card")).toHaveLength(2);
  });

  it("each story appears under exactly one presentation: no duplicate headlines across sections", async () => {
    const { container } = mount();
    await screen.findByTestId("text-stories");
    await waitFor(() => expect(screen.getAllByText("Image story one").length).toBeGreaterThan(0));
    const videoSection = screen.getByTestId("video-stories");
    const textSection = screen.getByTestId("text-stories");
    expect(within(videoSection).queryByText("Image story one")).toBeNull();
    expect(within(textSection).queryByText("Image story one")).toBeNull();
    expect(within(textSection).queryByText("Video story one")).toBeNull();
    // A video story is never rendered outside the Video stories section (the featured list is filtered to images).
    const all = Array.from(container.querySelectorAll("article")).filter((a) => a.textContent?.includes("Video story one"));
    expect(all).toHaveLength(1);
    expect(videoSection.contains(all[0]!)).toBe(true);
  });

  it("listings never contain a video player, controls or autoplay", async () => {
    const { container } = mount();
    await screen.findByTestId("video-stories");
    expect(container.querySelector("video, iframe, source, [controls], [autoplay]")).toBeNull();
  });

  it("asks the API for each media category separately", async () => {
    mount();
    await screen.findByTestId("text-stories");
    const medias = api.list.mock.calls.map(([q]) => (q as { media?: string }).media).filter(Boolean);
    expect(medias).toEqual(expect.arrayContaining(["video", "text", "image"]));
    expect(api.sections).toHaveBeenCalledWith(5, expect.anything(), "image");
  });

  it("omits the video and text sections entirely when a category is empty", async () => {
    api.list.mockImplementation(async (q: { featured?: boolean; media?: string }) =>
      q.media === "video" || q.media === "text" ? page([]) : page(image));
    mount();
    await waitFor(() => expect(api.list).toHaveBeenCalled());
    await screen.findAllByText("Image story one");
    expect(screen.queryByTestId("video-stories")).toBeNull();
    expect(screen.queryByTestId("text-stories")).toBeNull();
  });
});
