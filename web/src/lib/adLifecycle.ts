import type { Ad } from "@/types";

export type AdLifecycle = "active" | "paused" | "draft" | "scheduled" | "expired";

/** Where an advertisement is in its life: its status, then its own schedule (mirrors the backend report). */
export function adLifecycle(ad: Pick<Ad, "status" | "start_date" | "end_date">, now: number = Date.now()): AdLifecycle {
  const status = ad.status ?? "active";
  if (status !== "active") return status === "draft" ? "draft" : "paused";
  if (ad.start_date && new Date(ad.start_date).getTime() > now) return "scheduled";
  if (ad.end_date && new Date(ad.end_date).getTime() < now) return "expired";
  return "active";
}

/** Destination URLs must be landing pages: never a media file and never the creative's own media/image. */
export function destinationProblem(destination: string, mediaUrl: string, imageUrl: string): string | null {
  const dest = destination.trim();
  if (!dest) return null;
  let url: URL;
  try { url = new URL(dest); } catch { return "Use a full http(s) address, like https://example.com."; }
  if (url.protocol !== "http:" && url.protocol !== "https:") return "Use a full http(s) address, like https://example.com.";
  if (/\.(mp4|webm|m4v|mov|ogv|gif|jpe?g|png|webp|avif|svg)$/i.test(url.pathname)) return "This looks like a media file. Enter the advertiser's landing page instead.";
  if ([mediaUrl, imageUrl].some((m) => m.trim() !== "" && m.trim() === dest)) return "The destination must differ from the image or video address.";
  return null;
}
