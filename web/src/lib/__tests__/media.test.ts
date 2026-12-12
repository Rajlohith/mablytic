import { describe, expect, it } from "vitest";
import { classifyMedia, embedFor, resolveVideo, usableUrl, videoPoster } from "@/lib/media";

const IMG = "https://i.example.com/a.jpg";
const VID = "https://v.example.com/a.mp4";

describe("classifyMedia", () => {
  it("image only, video only, both and neither", () => {
    expect(classifyMedia({ image_url: IMG })).toBe("image");
    expect(classifyMedia({ video_url: VID })).toBe("video");
    expect(classifyMedia({ image_url: IMG, video_url: VID })).toBe("video");
    expect(classifyMedia({})).toBe("text");
    expect(classifyMedia({ image_url: null, video_url: null })).toBe("text");
  });
  it("treats blank, whitespace-only and invalid URLs as unavailable", () => {
    expect(classifyMedia({ image_url: "   ", video_url: "\n" })).toBe("text");
    expect(classifyMedia({ image_url: "javascript:alert(1)", video_url: "data:video/mp4;base64,AA" })).toBe("text");
    expect(classifyMedia({ image_url: "not a url" })).toBe("text");
  });
  it("accepts site-relative image paths (bundled demo art)", () => {
    expect(classifyMedia({ image_url: "/art/articles/x.svg" })).toBe("image");
    expect(usableUrl("//evil.example/x", false)).toBe("https://evil.example/x");
    expect(usableUrl("/x", false)).toBe("");
  });
});

describe("videoPoster", () => {
  it("prefers the video thumbnail, then the article image, then nothing", () => {
    expect(videoPoster({ image_url: IMG, video_thumbnail_url: "https://i.example.com/t.jpg" })).toBe("https://i.example.com/t.jpg");
    expect(videoPoster({ image_url: IMG, video_thumbnail_url: " " })).toBe(IMG);
    expect(videoPoster({ video_url: VID })).toBe("");
  });
});

describe("resolveVideo", () => {
  it("plays direct files natively", () => {
    expect(resolveVideo({ video_url: VID })).toEqual({ kind: "file", src: VID, mime: "video/mp4" });
    expect(resolveVideo({ video_url: "https://v.example.com/a.webm" })).toMatchObject({ kind: "file", mime: "video/webm" });
    expect(resolveVideo({ video_url: "https://v.example.com/stream/1", video_mime_type: "video/mp4" })).toMatchObject({ kind: "file" });
  });
  it("embeds only allow-listed platforms, rebuilding the URL from a validated id", () => {
    expect(resolveVideo({ video_url: "https://www.youtube.com/watch?v=dQw4w9WgXcQ" })).toMatchObject({ kind: "embed", src: "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ" });
    expect(resolveVideo({ video_url: "https://youtu.be/dQw4w9WgXcQ" })).toMatchObject({ kind: "embed", provider: "youtube" });
    expect(resolveVideo({ video_url: "https://vimeo.com/123456789" })).toMatchObject({ kind: "embed", src: "https://player.vimeo.com/video/123456789" });
    expect(embedFor("https://www.youtube.com/watch?v=<script>")).toBeNull();
  });
  it("never iframes unknown hosts or unsupported formats: external link instead", () => {
    expect(resolveVideo({ video_url: "https://evil.example.com/embed/dQw4w9WgXcQ" })).toMatchObject({ kind: "external" });
    expect(resolveVideo({ video_url: "https://cdn.example.com/live.m3u8" })).toMatchObject({ kind: "external" });
    expect(resolveVideo({ video_url: "javascript:alert(1)" })).toBeNull();
    expect(resolveVideo({})).toBeNull();
  });
});
