import { useState } from "react";
import { Link } from "react-router-dom";
import { categorySlug, formatDate } from "@/lib/format";
import { classifyMedia, videoPoster, type MediaKind } from "@/lib/media";
import type { ArticleCard as Card } from "@/types";

export const articlePath = (a: Pick<Card, "slug">) => `/article/${a.slug}`;

type Attribution = Pick<Card, "is_external" | "source_name" | "author" | "read_minutes">;

/** Feed articles show their publisher; hand-written ones show reading time. */
export const metaTail = (a: Attribution) =>
  a.is_external && a.source_name ? a.source_name : `${a.read_minutes} min read`;

export const cardByline = (a: Attribution) =>
  a.is_external && a.source_name
    ? a.author && a.author !== a.source_name
      ? `By ${a.author} · ${a.source_name}`
      : a.source_name
    : `By ${a.author} · ${a.read_minutes} min read`;

interface ImgProps {
  article: Card;
  ratio?: string;
  eager?: boolean;
  credit?: boolean;
  className?: string;
  /** Called once when the image fails to load, so the caller can switch to a text-only presentation. */
  onFail?: () => void;
}

export function ArticleImage({ article, ratio = "aspect-[3/2]", eager, credit, className = "", onFail }: ImgProps) {
  // Publisher images are hot-linked. A failed one never leaves a broken icon or an empty box: it renders
  // nothing (callers that can, switch to the text-only layout via onFail). The stored URL is never changed.
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  if (!article.image_url?.trim() || failedUrl === article.image_url) return null;
  return (
    <figure className={className}>
      <div className={`${ratio} overflow-hidden bg-wash`}>
        <img
          src={article.image_url}
          // BBC's image host serves any listed width, so let the browser pick the smallest that fits.
          srcSet={/ichef\.bbci\.co\.uk\/.*\/standard\/800\//.test(article.image_url)
            ? [240, 480, 800].map((w) => `${article.image_url.replace("/standard/800/", `/standard/${w}/`)} ${w}w`).join(", ")
            : undefined}
          sizes={eager ? "(max-width: 800px) 100vw, 800px" : "(max-width: 640px) 100vw, 400px"}
          alt={article.image_alt}
          loading={eager ? "eager" : "lazy"}
          decoding="async"
          referrerPolicy="no-referrer"
          onError={() => {
            setFailedUrl(article.image_url);
            onFail?.();
          }}
          className="h-full w-full object-cover"
        />
      </div>
      {credit && article.image_credit && (
        <figcaption className="mt-1.5 text-right font-sans text-meta text-muted">{article.image_credit}</figcaption>
      )}
    </figure>
  );
}

const PlayIcon = ({ size = 56 }: { size?: number }) => (
  <svg aria-hidden viewBox="0 0 56 56" width={size} height={size} className="drop-shadow">
    <circle cx="28" cy="28" r="26" fill="rgba(0,0,0,0.72)" stroke="#fff" strokeWidth="2.5" />
    <path d="M22 17.5v21l18-10.5z" fill="#fff" />
  </svg>
);

interface VideoThumbProps {
  article: Card;
  ratio?: string;
  className?: string;
  eager?: boolean;
}

/**
 * Static video preview for listings: the supplied thumbnail, else the article image, else a designed
 * placeholder. It is only ever an <img>: no <video> element, no controls, no autoplay and no video download
 * until the reader opens the article. A failed poster is not retried; the placeholder keeps the video label.
 */
export function VideoThumb({ article, ratio = "aspect-video", className = "", eager }: VideoThumbProps) {
  const poster = videoPoster(article);
  const [failed, setFailed] = useState<string | null>(null);
  const showImage = poster !== "" && failed !== poster;
  return (
    <Link
      to={articlePath(article)}
      tabIndex={-1}
      aria-hidden
      data-testid="video-thumb"
      className={`relative block overflow-hidden bg-neutral-900 ${ratio} ${className}`}
    >
      {showImage ? (
        <img
          src={poster}
          alt=""
          loading={eager ? "eager" : "lazy"}
          decoding="async"
          referrerPolicy="no-referrer"
          onError={() => setFailed(poster)}
          className="h-full w-full object-cover"
        />
      ) : (
        <div data-testid="video-placeholder" className="flex h-full w-full items-end bg-gradient-to-br from-neutral-900 via-neutral-700 to-neutral-900 p-3">
          <span className="font-sans text-meta font-bold uppercase tracking-widest text-neutral-200">MABlytic Video</span>
        </div>
      )}
      <span className="pointer-events-none absolute inset-0 flex items-center justify-center bg-black/10">
        <span data-testid="video-play-overlay"><PlayIcon /></span>
      </span>
      <span className="absolute left-2 top-2 rounded bg-black/80 px-1.5 py-0.5 font-sans text-meta font-bold uppercase tracking-wide text-neutral-50">
        Video
      </span>
    </Link>
  );
}

const shortDate = (a: Card) => formatDate(a.published_at, { month: "short", day: "numeric", year: "numeric" });

/** Compact editorial row for articles with neither a usable image nor a video: no empty media box. */
export function TextCard({ article: a, showCategory = true }: { article: Card; showCategory?: boolean }) {
  const publisher = a.is_external && a.source_name ? a.source_name : a.author;
  return (
    <article data-testid="text-card" className="border-l-2 border-ink pl-4">
      {showCategory && <p className="font-sans text-meta font-bold uppercase tracking-wider text-ink">{a.category}</p>}
      <Title a={a} className="mt-1 text-xl font-bold leading-snug" />
      {a.summary && <p className="mt-1.5 font-serif text-small text-muted">{a.summary}</p>}
      <p className="mt-2 font-sans text-meta uppercase tracking-wide text-muted">
        {[publisher, shortDate(a)].filter(Boolean).join(" · ")}
      </p>
      <Link to={articlePath(a)} className="mt-1 inline-block font-sans text-small font-semibold text-ink underline underline-offset-2">
        Read story<span className="sr-only">: {a.title}</span>
      </Link>
    </article>
  );
}

const Meta = ({ a, showCategory }: { a: Card; showCategory?: boolean }) => (
  <p className="mt-1.5 font-sans text-meta uppercase tracking-wide text-muted">
    {showCategory && (
      <>
        <span className="font-semibold text-ink">{a.category}</span>
        <span aria-hidden> · </span>
      </>
    )}
    {metaTail(a)}
  </p>
);

const Title = ({ a, className }: { a: Card; className: string }) => (
  <h3 className={`font-headline text-ink ${className}`}>
    <Link to={articlePath(a)} className="hover:underline decoration-1 underline-offset-2">
      {a.title}
    </Link>
  </h3>
);

export type CardVariant = "lead" | "stacked" | "compact" | "row" | "list" | "video";

interface Props {
  article: Card;
  variant?: CardVariant;
  showCategory?: boolean;
  eager?: boolean;
}

/**
 * One article card in several editorial arrangements. The presentation follows the article's media:
 * image articles keep the editorial image layouts, video articles show a static thumbnail with a play overlay,
 * and articles with neither (or whose image failed to load) use the text-only row.
 */
export function ArticleCard({ article: a, variant = "stacked", showCategory, eager }: Props) {
  const [imageFailed, setImageFailed] = useState(false);
  const kind: MediaKind = classifyMedia(a) === "image" && imageFailed ? "text" : classifyMedia(a);

  if (kind === "text") return <TextCard article={a} showCategory={variant !== "compact" || showCategory === true} />;

  const media = (ratio: string, extra = "", credit = false) =>
    kind === "video" ? (
      <VideoThumb article={a} ratio={ratio} className={extra} eager={eager ?? false} />
    ) : (
      <ArticleImage article={a} ratio={ratio} eager={eager ?? variant === "lead"} credit={credit} className={extra} onFail={() => setImageFailed(true)} />
    );

  switch (variant) {
    case "video":
      return (
        <article data-testid="video-card">
          {media("aspect-video")}
          <p className="mt-3 font-sans text-meta font-bold uppercase tracking-wider text-ink">{a.category}</p>
          <Title a={a} className="mt-1 text-xl font-bold leading-snug" />
          <p className="mt-1.5 font-serif text-small text-muted">{a.summary}</p>
          <p className="mt-2 font-sans text-meta uppercase tracking-wide text-muted">
            {[a.is_external && a.source_name ? a.source_name : a.author, shortDate(a)].filter(Boolean).join(" · ")}
          </p>
        </article>
      );
    case "lead":
      return (
        <article className="grid gap-5 lg:grid-cols-[minmax(0,5fr)_minmax(0,8fr)] lg:items-start">
          <div className="order-2 lg:order-1">
            <Link to={`/section/${categorySlug(a.category)}`} className="font-sans text-meta font-bold uppercase tracking-wider text-ink hover:underline">
              {a.category}
            </Link>
            <Title a={a} className="mt-2 text-3xl font-bold leading-[1.12] sm:text-4xl" />
            <p className="mt-3 font-serif text-deck text-muted">{a.summary}</p>
            <Meta a={a} />
          </div>
          {media("aspect-[3/2]", "order-1 lg:order-2", true)}
        </article>
      );
    case "row":
      return (
        <article className="grid grid-cols-[minmax(0,1fr)_7rem] gap-4 sm:grid-cols-[minmax(0,1fr)_9rem]">
          <div>
            {showCategory && <p className="font-sans text-meta font-bold uppercase tracking-wider text-ink">{a.category}</p>}
            <Title a={a} className="text-lg font-bold leading-snug" />
            <Meta a={a} />
          </div>
          {media("aspect-square")}
        </article>
      );
    case "compact":
      return (
        <article>
          {showCategory && <p className="font-sans text-meta font-bold uppercase tracking-wider text-muted">{a.category}</p>}
          <Title a={a} className="text-lg font-bold leading-snug" />
          <Meta a={a} />
        </article>
      );
    case "list":
      return (
        <article className="grid gap-4 py-6 sm:grid-cols-[8rem_minmax(0,1fr)_12rem] sm:gap-6">
          <p className="hidden font-sans text-small text-muted sm:block">{formatDate(a.published_at, { month: "short", day: "numeric", year: "numeric" })}</p>
          <div>
            <p className="font-sans text-meta font-bold uppercase tracking-wider text-ink">{a.category}</p>
            <Title a={a} className="mt-1 text-2xl font-bold leading-tight" />
            <p className="mt-2 font-serif text-deck text-muted">{a.summary}</p>
            <p className="mt-2 font-sans text-meta uppercase text-muted">{cardByline(a)}</p>
          </div>
          {media("aspect-[4/3]", "sm:order-last")}
        </article>
      );
    default:
      return (
        <article>
          {media("aspect-[3/2]")}
          <Title a={a} className="mt-3 text-xl font-bold leading-snug" />
          <p className="mt-1.5 font-serif text-small text-muted">{a.summary}</p>
          <Meta a={a} showCategory={showCategory ?? false} />
        </article>
      );
  }
}
