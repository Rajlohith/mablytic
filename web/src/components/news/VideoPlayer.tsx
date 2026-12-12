import { useState } from "react";
import { resolveVideo, videoPoster, type MediaFields } from "@/lib/media";

interface Props {
  article: MediaFields & { title: string };
}

const frame = "relative aspect-video w-full overflow-hidden bg-neutral-900";

/**
 * Article-page video. Nothing plays or loads until the reader asks:
 *  - direct files get a native <video controls preload="none"> with the supplied poster (no autoplay);
 *  - allow-listed platforms (YouTube, Vimeo) show the poster and only create the iframe after a click;
 *  - everything else, and anything that fails, becomes a plain "Watch Video" link.
 * The article text is rendered by the page around this component and never depends on it.
 */
export function VideoPlayer({ article }: Props) {
  const source = resolveVideo(article);
  const poster = videoPoster(article);
  const [failed, setFailed] = useState(false);
  const [posterFailed, setPosterFailed] = useState(false);
  const [embedOpen, setEmbedOpen] = useState(false);
  if (!source) return null;

  const posterImg =
    poster && !posterFailed ? (
      <img src={poster} alt="" referrerPolicy="no-referrer" onError={() => setPosterFailed(true)} className="h-full w-full object-cover" />
    ) : null;

  if (source.kind === "external" || failed) {
    const href = source.kind === "external" ? source.href : source.kind === "file" ? source.src : "";
    return (
      <div data-testid="video-fallback" className="mt-6 border border-rule bg-wash p-4 font-sans">
        <p className="text-small text-muted">
          {failed ? "This video could not be loaded here." : "This video can't be played on this page."}
        </p>
        {href && (
          <a href={href} target="_blank" rel="noopener noreferrer" className="mt-2 inline-block text-small font-semibold text-ink underline underline-offset-2">
            Watch Video<span className="sr-only"> (opens in a new tab)</span>
          </a>
        )}
      </div>
    );
  }

  if (source.kind === "embed") {
    return (
      <div className={`mt-6 ${frame}`} data-testid="video-embed-frame">
        {embedOpen ? (
          <iframe
            src={`${source.src}?autoplay=1&rel=0`}
            title={`Video: ${article.title}`}
            loading="lazy"
            allow="autoplay; fullscreen; picture-in-picture"
            allowFullScreen
            referrerPolicy="strict-origin-when-cross-origin"
            sandbox="allow-scripts allow-same-origin allow-presentation allow-popups"
            className="h-full w-full border-0"
          />
        ) : (
          <button type="button" onClick={() => setEmbedOpen(true)} aria-label={`Play video: ${article.title}`} className="group absolute inset-0 block h-full w-full">
            {posterImg}
            <span className="absolute inset-0 flex items-center justify-center bg-black/20">
              <svg aria-hidden viewBox="0 0 56 56" width="72" height="72">
                <circle cx="28" cy="28" r="26" fill="rgba(0,0,0,0.75)" stroke="#fff" strokeWidth="2.5" />
                <path d="M22 17.5v21l18-10.5z" fill="#fff" />
              </svg>
            </span>
          </button>
        )}
      </div>
    );
  }

  return (
    <figure className="mt-6" data-testid="video-player">
      <video
        controls
        preload="none"
        playsInline
        poster={poster && !posterFailed ? poster : undefined}
        aria-label={`Video: ${article.title}`}
        onError={() => setFailed(true)}
        className="aspect-video w-full bg-neutral-900"
      >
        <source src={source.src} type={source.mime} onError={() => setFailed(true)} />
      </video>
    </figure>
  );
}
