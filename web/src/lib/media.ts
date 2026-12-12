/**
 * Article media classification and safe video-source resolution.
 *
 * One rule shared by every listing and the detail page (mirrors backend article_media.classify):
 *   video - a usable http(s) video URL exists
 *   image - a usable image and no video
 *   text  - neither
 * Pure functions, no DOM and no imports, so the rules are unit-testable on their own.
 */

export type MediaKind = "image" | "video" | "text";

export interface MediaFields {
  image_url?: string | null;
  video_url?: string | null;
  video_thumbnail_url?: string | null;
  video_mime_type?: string | null;
}

/** Trimmed http(s) URL (or a site-relative path when allowed); "" for blank, whitespace-only or invalid values. */
export function usableUrl(value: unknown, allowRelative = false): string {
  if (typeof value !== "string") return "";
  const url = value.trim();
  if (!url || /\s/.test(url)) return "";
  if (allowRelative && url.startsWith("/") && !url.startsWith("//")) return url;
  try {
    const parsed = new URL(url.startsWith("//") ? `https:${url}` : url);
    return parsed.protocol === "https:" || parsed.protocol === "http:" ? parsed.toString() : "";
  } catch {
    return "";
  }
}

export function classifyMedia(a: MediaFields): MediaKind {
  if (usableUrl(a.video_url)) return "video";
  return usableUrl(a.image_url, true) ? "image" : "text";
}

/** Poster for a video card: its own thumbnail, else the article image, else "" (a designed placeholder is shown). */
export function videoPoster(a: MediaFields): string {
  return usableUrl(a.video_thumbnail_url) || usableUrl(a.image_url, true);
}

export type VideoSource =
  | { kind: "file"; src: string; mime: string }
  | { kind: "embed"; src: string; provider: "youtube" | "vimeo"; title: string }
  | { kind: "external"; href: string };

const FILE_MIME: Record<string, string> = { ".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".ogv": "video/ogg", ".mov": "video/mp4" };
const PLAYABLE_MIME = new Set(["video/mp4", "video/webm", "video/ogg"]);
const YT_HOSTS = new Set(["youtube.com", "www.youtube.com", "m.youtube.com", "youtube-nocookie.com", "www.youtube-nocookie.com"]);
const VIMEO_HOSTS = new Set(["vimeo.com", "www.vimeo.com", "player.vimeo.com"]);

/** Only allow-listed hosts are ever placed in an iframe; the embed URL is rebuilt from a validated ID, never copied. */
export function embedFor(url: string): { src: string; provider: "youtube" | "vimeo" } | null {
  let u: URL;
  try { u = new URL(url); } catch { return null; }
  const host = u.hostname.toLowerCase();
  const id = (re: RegExp, text: string) => re.exec(text)?.[1] ?? "";
  if (host === "youtu.be") {
    const v = id(/^\/([\w-]{11})(?:\/|$)/, u.pathname);
    return v ? { src: `https://www.youtube-nocookie.com/embed/${v}`, provider: "youtube" } : null;
  }
  if (YT_HOSTS.has(host)) {
    const v = u.searchParams.get("v") ?? id(/^\/(?:embed|shorts|live)\/([\w-]{11})(?:\/|$)/, u.pathname);
    return /^[\w-]{11}$/.test(v) ? { src: `https://www.youtube-nocookie.com/embed/${v}`, provider: "youtube" } : null;
  }
  if (VIMEO_HOSTS.has(host)) {
    const v = id(/^\/(?:video\/)?(\d{5,12})(?:\/|$)/, u.pathname);
    return v ? { src: `https://player.vimeo.com/video/${v}`, provider: "vimeo" } : null;
  }
  return null;
}

export function resolveVideo(a: MediaFields): VideoSource | null {
  const url = usableUrl(a.video_url);
  if (!url) return null;
  const embed = embedFor(url);
  if (embed) return { kind: "embed", ...embed, title: "Embedded video" };
  const ext = Object.keys(FILE_MIME).find((e) => new URL(url).pathname.toLowerCase().endsWith(e));
  const declared = (a.video_mime_type ?? "").trim().toLowerCase();
  if (ext) return { kind: "file", src: url, mime: PLAYABLE_MIME.has(declared) ? declared : FILE_MIME[ext]! };
  if (PLAYABLE_MIME.has(declared)) return { kind: "file", src: url, mime: declared };
  return { kind: "external", href: url }; // unknown host / unsupported format: a plain Watch Video link
}
