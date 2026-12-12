import { AdMedia } from "./AdMedia";
import { useEffect, useRef } from "react";
import { adsApi } from "@/api/services";
import { ApiError } from "@/api/client";
import { useAuth } from "@/context/AuthContext";
import { safeHref } from "@/lib/format";
import type { Ad } from "@/types";

/** Label used when an advertisement has no call_to_action configured. */
export const DEFAULT_CTA = "Learn More";

export type AdLayout = "feed" | "sidebar" | "inline" | "banner";

interface Props {
  ad: Ad | null;
  layout: AdLayout;
  loading?: boolean;
  className?: string;
  /** Repeating slots render nothing when no ad is left (the first slot keeps the fallback). */
  quiet?: boolean;
  /** Optional one-line explanation shown under the label (e.g. why this ad was chosen). */
  note?: string | undefined;
}

// Impressions/clicks are recorded once per decision per page load.
const viewed = new Set<string>();
const MAX_TRACKING_RETRIES = 2;
const RETRY_DELAYS_MS = [100, 250] as const;

type TrackingEvent = "impression" | "click";

class StaleTrackingError extends Error {}

function errorStatus(error: unknown): number | undefined {
  return error instanceof ApiError ? error.status : undefined;
}

function retryableTrackingError(error: unknown): boolean {
  if (error instanceof StaleTrackingError || (error as Error)?.name === "AbortError") return false;
  const status = errorStatus(error);
  return error instanceof TypeError || status === 0 || status === 408 || status === 429 || (status !== undefined && status >= 500 && status <= 599);
}

function trackingDiagnostic(event: TrackingEvent, outcome: "success" | "failure", status: number | undefined, retries: number): void {
  if (import.meta.env.DEV) {
    console.debug("[ad-tracking]", { event, outcome, status, retries });
  }
}

async function withTrackingRetries<T>(
  event: TrackingEvent,
  operation: (signal: AbortSignal) => Promise<T>,
  isCurrent: () => boolean,
  signal: AbortSignal,
): Promise<T> {
  let retries = 0;
  while (true) {
    try {
      if (signal.aborted || !isCurrent()) throw new StaleTrackingError("Tracking belongs to an inactive decision.");
      const result = await operation(signal);
      if (isCurrent()) trackingDiagnostic(event, "success", undefined, retries);
      return result;
    } catch (error) {
      if (signal.aborted || !isCurrent()) throw new StaleTrackingError("Tracking belongs to an inactive decision.");
      const status = errorStatus(error);
      if (!retryableTrackingError(error) || retries >= MAX_TRACKING_RETRIES) {
        trackingDiagnostic(event, "failure", status, retries);
        throw error;
      }
      await new Promise<void>((resolve, reject) => {
        const timer = window.setTimeout(() => {
          signal.removeEventListener("abort", onAbort);
          resolve();
        }, RETRY_DELAYS_MS[retries]);
        const onAbort = () => {
          window.clearTimeout(timer);
          signal.removeEventListener("abort", onAbort);
          reject(new StaleTrackingError("Tracking belongs to an inactive decision."));
        };
        signal.addEventListener("abort", onAbort, { once: true });
        if (signal.aborted) onAbort();
      });
      if (signal.aborted || !isCurrent()) throw new StaleTrackingError("Tracking belongs to an inactive decision.");
      retries += 1;
    }
  }
}

export function resetAdTracking(): void {
  viewed.clear();
}

const label = (
  <p className="font-sans text-meta font-semibold uppercase tracking-wider text-muted">Advertisement</p>
);

const shell: Record<AdLayout, string> = {
  feed: "border-y border-rule bg-wash px-4 py-4 md:px-6",
  sidebar: "border-y border-rule bg-wash px-4 py-4",
  inline: "my-10 border-y border-rule bg-wash px-4 py-4 md:px-6",
  banner: "border-y border-rule bg-wash px-4 py-4 md:px-6",
};

export function AdSlot({ ad, layout, loading, className = "", quiet, note }: Props) {
  const { user } = useAuth();
  const ref = useRef<HTMLElement | null>(null);
  const userId = user && !user.is_admin ? user.id : null;
  const impressionId = useRef<string | null>(null);
  const impressionPromise = useRef<Promise<string> | null>(null);
  const activeKey = ad
    ? ad.decision_id
      ? `decision:${ad.decision_id}:ad:${ad.id}`
      : `legacy:${ad.id}`
    : null;
  const activeKeyRef = useRef<string | null>(activeKey);
  const impressionStarted = useRef<string | null>(null);
  const clickState = useRef<{ key: string | null; promise: Promise<void> | null; completed: boolean }>({
    key: null,
    promise: null,
    completed: false,
  });
  const lifecycleRef = useRef<{
    key: string | null;
    generation: number;
    controller: AbortController;
    impressionCompleted: boolean;
  } | null>(null);
  const generationRef = useRef(0);

  useEffect(() => {
    const lifecycle = {
      key: activeKey,
      generation: ++generationRef.current,
      controller: new AbortController(),
      impressionCompleted: false,
    };
    lifecycleRef.current?.controller.abort();
    lifecycleRef.current = lifecycle;
    activeKeyRef.current = activeKey;
    impressionId.current = null;
    impressionPromise.current = null;
    impressionStarted.current = null;
    clickState.current = { key: activeKey, promise: null, completed: false };
    return () => {
      if (lifecycleRef.current?.generation !== lifecycle.generation) return;
      lifecycle.controller.abort();
      if (!lifecycle.impressionCompleted && lifecycle.key) viewed.delete(lifecycle.key);
      lifecycleRef.current = null;
    };
  }, [activeKey]);

  // Record a view when at least half the creative is on screen.
  useEffect(() => {
    if (!ad || !activeKey || loading || viewed.has(activeKey) || !ref.current) return;
    if (typeof IntersectionObserver === "undefined") return;
    const decisionKey = activeKey;
    const lifecycle = lifecycleRef.current;
    if (!lifecycle) return;
    const el = ref.current;
    const io = new IntersectionObserver(
      (entries) => {
        if (
          entries.some((e) => e.isIntersecting)
          && activeKeyRef.current === decisionKey
          && impressionStarted.current !== decisionKey
          && !viewed.has(decisionKey)
        ) {
          impressionStarted.current = decisionKey;
          viewed.add(decisionKey);
          if (ad.decision_id) {
            const pending = withTrackingRetries(
              "impression",
              (signal) => adsApi.recordImpression(ad.decision_id!, ad.id, signal),
              () => activeKeyRef.current === decisionKey,
              lifecycle.controller.signal,
            ).then((result) => {
              if (activeKeyRef.current !== decisionKey) throw new StaleTrackingError("Impression belongs to an inactive decision.");
              impressionId.current = result.impression_id;
              lifecycle.impressionCompleted = true;
              return result.impression_id;
            });
            impressionPromise.current = pending;
            pending.catch(() => {
              if (activeKeyRef.current === decisionKey) {
                viewed.delete(decisionKey);
                impressionStarted.current = null;
                impressionPromise.current = null;
                impressionId.current = null;
              }
            });
          } else if (userId !== null) {
            withTrackingRetries(
              "impression",
              (signal) => adsApi.logInteraction(userId, ad.id, "view", signal),
              () => activeKeyRef.current === decisionKey,
              lifecycle.controller.signal,
            ).then(() => {
              lifecycle.impressionCompleted = true;
            }).catch(() => {
              if (activeKeyRef.current === decisionKey) {
                viewed.delete(decisionKey);
                impressionStarted.current = null;
              }
            });
          }
          io.disconnect();
        }
      },
      { threshold: 0.5 },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [ad, activeKey, loading, userId]);

  const wrap = (children: React.ReactNode, aria = "Advertisement") => (
    // A labelled group, not a landmark: a page can hold a dozen ads, and a dozen
    // identically named landmarks would clutter screen-reader navigation.
    <div ref={ref as React.RefObject<HTMLDivElement>} role="group" aria-label={aria} data-ad-layout={layout} className={`${shell[layout]} ${className}`}>
      {label}
      {note && ad && <p className="mt-0.5 font-sans text-meta text-muted">{note}</p>}
      {children}
    </div>
  );

  if (loading) {
    return wrap(
      <div aria-hidden className="mt-3 flex animate-pulse gap-4">
        <div className="aspect-[16/9] w-1/2 bg-rule/60" />
        <div className="flex-1 space-y-2"><div className="h-4 w-3/4 bg-rule/60" /><div className="h-3 w-full bg-rule/60" /></div>
      </div>,
    );
  }

  if (!ad && quiet) return null;

  if (!ad) {
    // Fallback when the backend has nothing deliverable for this slot.
    return wrap(
      <p className="mt-2 font-sans text-small text-muted">No advertisement is available in this space right now.</p>,
    );
  }

  const href = safeHref(ad.destination_url);
  const onClick = () => {
    if (!activeKey || activeKeyRef.current !== activeKey) return;
    const lifecycle = lifecycleRef.current;
    if (!lifecycle || lifecycle.key !== activeKey) return;
    if (clickState.current.key === activeKey && (clickState.current.completed || clickState.current.promise)) return;

    if (ad.decision_id) {
      const pending = impressionId.current
        ? Promise.resolve(impressionId.current)
        : impressionPromise.current;
      if (!pending) {
        trackingDiagnostic("click", "failure", undefined, 0);
        return;
      }
      const clickPromise = pending
        .then((id) => withTrackingRetries(
          "click",
          (signal) => adsApi.recordClick(id, ad.id, signal),
          () => activeKeyRef.current === activeKey,
          lifecycle.controller.signal,
        ))
        .then(() => {
          if (activeKeyRef.current === activeKey) clickState.current.completed = true;
        })
        .catch(() => {
          if (activeKeyRef.current === activeKey) clickState.current.promise = null;
        });
      clickState.current = { key: activeKey, promise: clickPromise, completed: false };
    } else if (userId !== null) {
      const clickPromise = withTrackingRetries(
        "click",
        (signal) => adsApi.logInteraction(userId, ad.id, "click", signal),
        () => activeKeyRef.current === activeKey,
        lifecycle.controller.signal,
      )
        .then(() => {
          if (activeKeyRef.current === activeKey) clickState.current.completed = true;
        })
        .catch(() => {
          if (activeKeyRef.current === activeKey) clickState.current.promise = null;
        });
      clickState.current = { key: activeKey, promise: clickPromise, completed: false };
    }
  };

  const image = ad.media_url ? (
    <AdMedia url={ad.media_url} type={ad.media_type ?? "image"} poster={ad.image_url} />
  ) : ad.image_url ? (
    <img
      src={ad.image_url}
      alt=""
      loading="lazy"
      className="h-full w-full object-cover"
      onError={(e) => ((e.currentTarget as HTMLImageElement).style.display = "none")}
    />
  ) : null;

  const text = (
    <div className="min-w-0 font-sans">
      {ad.advertiser && <p className="text-meta font-semibold text-muted">{ad.advertiser}</p>}
      {/* Not a heading: ads shouldn't appear in (or break) the page outline. */}
      <p data-ad-title className="mt-0.5 text-lg font-bold leading-snug text-ink">{ad.title}</p>
      <p className="mt-1 text-small text-body">{ad.content}</p>
      {href && (
        // The whole card is one anchor (a single click handler, so one click is recorded); this is its visible
        // button. ink/white are theme tokens that swap in dark mode, so the contrast holds in both themes.
        <span
          data-ad-cta
          className="mt-3 inline-flex items-center rounded bg-ink px-4 py-2 text-small font-semibold text-white shadow-sm group-hover:opacity-90 group-focus-visible:ring-2 group-focus-visible:ring-accent"
        >
          {ad.call_to_action?.trim() || DEFAULT_CTA}
        </span>
      )}
    </div>
  );

  const frame: Record<AdLayout, string> = {
    feed: "mt-3 grid items-center gap-4 md:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]",
    sidebar: "mt-3 space-y-3",
    inline: "mt-3 grid items-center gap-4 sm:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]",
    banner: "mt-3 grid items-center gap-4 md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]",
  };
  const imgBox: Record<AdLayout, string> = {
    feed: "aspect-[16/9] md:order-first",
    sidebar: "aspect-[16/9]",
    inline: "aspect-[4/3]",
    banner: "aspect-[1200/400] md:order-last",
  };

  const body = (
    <div className={frame[layout]}>
      {image && <div className={`${imgBox[layout]} overflow-hidden bg-rule/50`}>{image}</div>}
      {text}
    </div>
  );

  return wrap(
    href ? (
      <a
        href={href}
        target="_blank"
        rel="nofollow noopener noreferrer"
        onClick={onClick}
        // Middle-click opens a tab without a click event; right-click (button 2) is not a navigation.
        onAuxClick={(e) => { if (e.button === 1) onClick(); }}
        className="group block"
        aria-label={`${ad.title}${ad.advertiser ? `, ${ad.advertiser}` : ""} (advertisement, opens in a new tab)`}
      >
        {body}
      </a>
    ) : (
      body
    ),
    "Advertisement",
  );
}
