import { useEffect, useRef, useState } from "react";

interface Props { url: string; type: string; poster?: string | null }

/** Video/GIF creative: loads only when on screen, muted, with a still fallback. */
export function AdMedia({ url, type, poster }: Props) {
  const ref = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);
  const [failed, setFailed] = useState(false);
  const still = typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  useEffect(() => {
    if (!ref.current || typeof IntersectionObserver === "undefined") return;
    const io = new IntersectionObserver((entries) => setVisible(Boolean(entries[0]?.isIntersecting)), { threshold: 0.25 });
    io.observe(ref.current);
    return () => io.disconnect();
  }, []);

  const play = visible && !still && !failed;
  const fallback = poster ? <img src={poster} alt="" loading="lazy" className="h-full w-full object-cover" /> : null;
  return (
    <div ref={ref} className="h-full w-full">
      {!play ? fallback : type === "video" ? (
        <video src={url} poster={poster || undefined} autoPlay muted loop playsInline preload="metadata"
          onError={() => setFailed(true)} className="h-full w-full object-cover" />
      ) : (
        <img src={url} alt="" onError={() => setFailed(true)} className="h-full w-full object-cover" />
      )}
    </div>
  );
}
