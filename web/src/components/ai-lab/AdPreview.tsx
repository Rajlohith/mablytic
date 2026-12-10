import { useState } from "react";
import type { Ad } from "@/types";

/** Compact creative preview: headline, copy, CTA and image/video/GIF from the ad's external URLs. */
export function AdPreview({ ad, label }: { ad: Pick<Ad, "title" | "content" | "call_to_action" | "image_url" | "media_url" | "media_type">; label?: string }) {
  const [broken, setBroken] = useState(false);
  const isVideo = !!ad.media_url && ad.media_type !== "gif" && !/\.gif(\?|$)/i.test(ad.media_url);
  const src = ad.media_url && !isVideo ? ad.media_url : ad.image_url;
  return (
    <article className="overflow-hidden rounded border border-rule bg-white font-sans">
      {isVideo ? (
        <video src={ad.media_url!} poster={ad.image_url ?? undefined} controls muted playsInline preload="metadata" className="aspect-video w-full bg-wash object-cover" aria-label={`${ad.title} video preview`} />
      ) : src && !broken ? (
        <img src={src} alt="" loading="lazy" onError={() => setBroken(true)} className="aspect-video w-full bg-wash object-cover" />
      ) : null}
      <div className="p-3">
        {label && <p className="text-meta font-semibold uppercase tracking-wide text-muted">{label}</p>}
        <h3 className="font-headline text-lg leading-snug text-ink">{ad.title}</h3>
        <p className="mt-1 text-small text-body">{ad.content}</p>
        <span className="mt-2 inline-block rounded border border-ink px-2.5 py-1 text-small font-semibold text-ink">{ad.call_to_action || "Learn more"}</span>
      </div>
    </article>
  );
}
