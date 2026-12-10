import { CRITERIA, CRITERION_LABEL } from "./types";

interface Series { name: string; values: Record<string, number>; tone: "a" | "b" }
const fill = (t: "a" | "b") => ({ fill: `rgb(var(--c-series-${t}))` });
const stroke = (t: "a" | "b") => ({ stroke: `rgb(var(--c-series-${t}))` });

/** Horizontal grouped bars: one row per criterion, so labels stay readable on phones. Values are shown as numbers too. */
export function GroupedBars({ series }: { series: Series[] }) {
  const rowH = 14 * series.length + 22, W = 320, labelW = 0;
  return (
    <svg role="img" viewBox={`0 0 ${W} ${CRITERIA.length * rowH + 4}`} className="w-full" aria-label={`Scores out of 10 by criterion for ${series.map((s) => s.name).join(" and ")}`}>
      {CRITERIA.map((c, i) => (
        <g key={c} transform={`translate(${labelW},${i * rowH})`}>
          <text x="0" y="11" fontSize="11" style={{ fill: "rgb(var(--c-ink))" }}>{CRITERION_LABEL[c]}</text>
          {series.map((s, k) => {
            const v = s.values[c] ?? 0;
            return (
              <g key={s.name} transform={`translate(0,${16 + k * 14})`}>
                <rect x="0" y="0" width={W - 44} height="10" rx="2" style={{ fill: "rgb(var(--c-wash))" }} />
                <rect x="0" y="0" width={Math.max(0, (v / 10) * (W - 44))} height="10" rx="2" style={fill(s.tone)} />
                <text x={W - 40} y="9" fontSize="10" style={{ fill: "rgb(var(--c-body))" }}>{series.length > 1 ? `${s.tone.toUpperCase()} ` : ""}{v.toFixed(1)}</text>
              </g>
            );
          })}
        </g>
      ))}
    </svg>
  );
}

export function Radar({ series }: { series: Series[] }) {
  const S = 260, cx = S / 2, cy = S / 2, R = 78, n = CRITERIA.length;
  const pt = (i: number, v: number) => {
    const ang = -Math.PI / 2 + (i * 2 * Math.PI) / n, r = (v / 10) * R;
    return [cx + r * Math.cos(ang), cy + r * Math.sin(ang)] as const;
  };
  const ring = (v: number) => CRITERIA.map((_, i) => pt(i, v).join(",")).join(" ");
  return (
    <svg role="img" viewBox={`0 0 ${S} ${S}`} className="mx-auto w-full max-w-xs" aria-label={`Radar chart of criterion scores for ${series.map((s) => s.name).join(" and ")}`}>
      {[2.5, 5, 7.5, 10].map((v) => <polygon key={v} points={ring(v)} fill="none" style={{ stroke: "rgb(var(--c-rule))" }} />)}
      {CRITERIA.map((c, i) => {
        const [x, y] = pt(i, 10), [lx, ly] = pt(i, 12.6);
        return (
          <g key={c}>
            <line x1={cx} y1={cy} x2={x} y2={y} style={{ stroke: "rgb(var(--c-rule))" }} />
            <text x={lx} y={ly} fontSize="9" textAnchor={lx < cx - 4 ? "end" : lx > cx + 4 ? "start" : "middle"} dominantBaseline="middle" style={{ fill: "rgb(var(--c-body))" }}>{CRITERION_LABEL[c]}</text>
          </g>
        );
      })}
      {series.map((s) => (
        <polygon key={s.name} points={CRITERIA.map((c, i) => pt(i, s.values[c] ?? 0).join(",")).join(" ")}
          fillOpacity=".18" strokeWidth="2" strokeDasharray={s.tone === "b" ? "5 3" : undefined} style={{ ...fill(s.tone), ...stroke(s.tone) }} />
      ))}
    </svg>
  );
}

export function Legend({ series }: { series: Series[] }) {
  return (
    <ul className="flex flex-wrap gap-4 font-sans text-meta text-body">
      {series.map((s) => (
        <li key={s.name} className="flex items-center gap-1.5">
          <span aria-hidden className="inline-block h-3 w-3 rounded-sm" style={{ background: `rgb(var(--c-series-${s.tone}))` }} />{s.tone.toUpperCase()}: {s.name}
        </li>
      ))}
    </ul>
  );
}
