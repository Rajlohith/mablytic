import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { VideoPlayer } from "@/components/news/VideoPlayer";

const article = (extra: object) => ({ title: "A video story", image_url: "", video_url: "", ...extra });

describe("VideoPlayer", () => {
  it("direct files: native controls, supplied poster, no autoplay, conservative preload", () => {
    const { container } = render(<VideoPlayer article={article({ video_url: "https://cdn.example.com/c.mp4", video_thumbnail_url: "https://img.example.com/p.jpg" })} />);
    const video = container.querySelector("video")!;
    expect(video).toHaveAttribute("controls");
    expect(video).toHaveAttribute("poster", "https://img.example.com/p.jpg");
    expect(video.getAttribute("preload")).toBe("none");
    expect(video).not.toHaveAttribute("autoplay");
    expect(video.hasAttribute("playsinline") || (video as HTMLVideoElement).playsInline).toBe(true);
    expect(container.querySelector("source")).toHaveAttribute("type", "video/mp4");
  });

  it("uses the article image as the poster when there is no thumbnail", () => {
    const { container } = render(<VideoPlayer article={article({ video_url: "https://cdn.example.com/c.webm", image_url: "https://img.example.com/a.jpg" })} />);
    expect(container.querySelector("video")).toHaveAttribute("poster", "https://img.example.com/a.jpg");
  });

  it("allow-listed platforms load nothing until the reader clicks, then a sandboxed nocookie iframe", () => {
    const { container } = render(<VideoPlayer article={article({ video_url: "https://www.youtube.com/watch?v=dQw4w9WgXcQ", image_url: "https://img.example.com/a.jpg" })} />);
    expect(container.querySelector("iframe")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Play video/ }));
    const frame = container.querySelector("iframe")!;
    expect(frame.getAttribute("src")).toMatch(/^https:\/\/www\.youtube-nocookie\.com\/embed\/dQw4w9WgXcQ/);
    expect(frame.getAttribute("sandbox")).toBeTruthy();
  });

  it("unknown hosts are never iframed: a Watch Video link instead", () => {
    const { container } = render(<VideoPlayer article={article({ video_url: "https://evil.example.com/embed/x" })} />);
    expect(container.querySelector("iframe, video")).toBeNull();
    const link = screen.getByRole("link", { name: /Watch Video/ });
    expect(link).toHaveAttribute("href", "https://evil.example.com/embed/x");
    expect(link.getAttribute("rel")).toContain("noopener");
  });

  it("falls back gracefully when playback fails", () => {
    const { container } = render(<VideoPlayer article={article({ video_url: "https://cdn.example.com/c.mp4" })} />);
    fireEvent.error(container.querySelector("source")!);
    expect(screen.getByTestId("video-fallback")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Watch Video/ })).toHaveAttribute("href", "https://cdn.example.com/c.mp4");
  });

  it("renders nothing without a usable video", () => {
    const { container } = render(<VideoPlayer article={article({ video_url: "   " })} />);
    expect(container).toBeEmptyDOMElement();
  });
});
