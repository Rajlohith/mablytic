import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/feedback";
import { GroupedBars, Legend, Radar } from "./Charts";
import { CRITERIA, CRITERION_LABEL, SYNTHETIC_NOTE, type AdResult, type Report } from "./types";

const winnerText = (w: string) => (w === "tie" ? "Tie" : `Ad ${w}`);

function Persona({ report, results, personaId }: { report: Report; results: AdResult[]; personaId: number }) {
  const name = report.personas.find((p) => p.id === personaId)?.name ?? `Persona ${personaId}`;
  const winner = report.comparison?.persona_winners[String(personaId)];
  const rows = results.map((r, n) => ({ r, n, v: r.personas.find((x) => x.persona_id === personaId) })).filter((x) => x.v);
  return (
    <details className="rounded border border-rule bg-white font-sans">
      <summary className="flex cursor-pointer flex-wrap items-center gap-2 p-3 text-small">
        <span className="font-semibold text-ink">{name}</span>
        {rows.map(({ n, v }) => <span key={n} className="text-body">{results.length > 1 ? `${"AB"[n]}: ` : ""}{v!.overall.toFixed(1)}/10</span>)}
        {winner && <Badge tone={winner === "tie" ? "neutral" : "ok"}>Prefers: {winnerText(winner)} (by score)</Badge>}
      </summary>
      <div className="grid gap-4 border-t border-rule p-3 md:grid-cols-2">
        {rows.map(({ r, n, v }) => (
          <div key={n} className="space-y-2 text-small">
            {results.length > 1 && <h5 className="font-semibold text-ink">Ad {"AB"[n]}: {r.ad.title}</h5>}
            <p className="text-body">{v!.explanation}</p>
            {v!.strengths.length > 0 && <div><p className="text-meta font-semibold uppercase text-ok">Strengths</p><ul className="list-disc pl-5 text-body">{v!.strengths.map((s) => <li key={s}>{s}</li>)}</ul></div>}
            {v!.weaknesses.length > 0 && <div><p className="text-meta font-semibold uppercase text-danger">Weaknesses</p><ul className="list-disc pl-5 text-body">{v!.weaknesses.map((s) => <li key={s}>{s}</li>)}</ul></div>}
          </div>
        ))}
      </div>
    </details>
  );
}

export function ReportView({ report, busy, onImprove }: { report: Report; busy: boolean; onImprove: (reportId: number, ad: AdResult["ad"]) => void }) {
  const [a, b] = report.ads;
  const cmp = report.comparison;
  const series = report.ads.map((r, n) => ({ name: r.ad.title, values: r.scores, tone: (n === 0 ? "a" : "b") as "a" | "b" }));
  const ids = a ? a.personas.map((p) => p.persona_id) : [];
  const winsA = cmp ? Object.values(cmp.persona_winners).filter((w) => w === "A").length : 0;
  const winsB = cmp ? Object.values(cmp.persona_winners).filter((w) => w === "B").length : 0;

  return (
    <div className="space-y-6 font-sans">
      <p role="note" className="rounded border border-warn bg-warn-bg p-3 text-small text-warn">{SYNTHETIC_NOTE}</p>

      {/* Scores */}
      <div className={`grid gap-4 ${b ? "sm:grid-cols-2" : ""}`}>
        {report.ads.map((r, n) => (
          <div key={r.ad.id} className="rounded border border-rule bg-white p-4">
            <p className="text-meta font-semibold uppercase tracking-wide text-muted">{b ? `Ad ${"AB"[n]}` : "Overall score"}</p>
            <h3 className="font-headline text-lg text-ink">{r.ad.title}</h3>
            <p className="mt-2 text-4xl font-bold text-ink">{r.overall.toFixed(1)}<span className="text-base font-normal text-muted"> / 10</span></p>
            <p className="text-meta text-muted">Mean across {r.personas.length} synthetic persona{r.personas.length === 1 ? "" : "s"}</p>
          </div>
        ))}
      </div>

      {/* Numeric vs Gemini */}
      {cmp && a && b && (
        <div className="grid gap-4 md:grid-cols-2">
          <section aria-labelledby="num-h" className="rounded border border-rule bg-white p-4">
            <h4 id="num-h" className="text-small font-semibold text-ink">Score comparison (calculated)</h4>
            <p className="mt-1 text-lg font-semibold text-ink">{cmp.recommended === "tie" ? "Tie on average score" : `Higher average score: Ad ${cmp.recommended}`}</p>
            <p className="text-small text-body">Ad A {a.overall.toFixed(1)} vs Ad B {b.overall.toFixed(1)}. Persona preference by score: Ad A {winsA}, Ad B {winsB}, ties {ids.length - winsA - winsB}.</p>
            <p className="mt-1 text-meta text-muted">This is a simple average of simulated scores. No statistical significance is implied.</p>
          </section>
          <section aria-labelledby="ai-h" className="rounded border border-rule bg-white p-4">
            <h4 id="ai-h" className="text-small font-semibold text-ink">Gemini’s qualitative recommendation</h4>
            {cmp.ai ? (<>
              <p className="mt-1 text-lg font-semibold text-ink">{cmp.ai.recommended === "tie" ? "Gemini sees no clear winner" : `Gemini recommends Ad ${cmp.ai.recommended}`}
                {cmp.ai.recommended !== cmp.recommended && <span className="ml-2 align-middle"><Badge tone="warn">Differs from score winner</Badge></span>}</p>
              <p className="text-small text-body">{cmp.ai.reasoning}</p>
            </>) : <p className="mt-1 text-small text-muted">No AI explanation was available for this report. Only the calculated score comparison is shown.</p>}
          </section>
        </div>
      )}

      {/* Charts */}
      <div className="grid gap-4 md:grid-cols-2">
        <section aria-label="Scores by criterion" className="rounded border border-rule bg-white p-4 space-y-3"><h4 className="text-small font-semibold text-ink">Criterion scores</h4><Legend series={series} /><GroupedBars series={series} /></section>
        <section aria-label="Radar chart" className="rounded border border-rule bg-white p-4 space-y-3"><h4 className="text-small font-semibold text-ink">Score profile</h4><Legend series={series} /><Radar series={series} /></section>
      </div>

      {/* Table */}
      <section aria-labelledby="crit-h" className="rounded border border-rule bg-white p-4">
        <h4 id="crit-h" className="text-small font-semibold text-ink">Criterion breakdown</h4>
        <div className="mt-2 overflow-x-auto">
          <table className="w-full min-w-[20rem] text-left text-small">
            <thead><tr className="border-b border-rule text-muted"><th scope="col" className="py-1 pr-2">Criterion</th>{report.ads.map((r, n) => <th key={r.ad.id} scope="col" className="px-2">{b ? `Ad ${"AB"[n]}` : "Score"}</th>)}{cmp && <th scope="col" className="px-2">A − B</th>}</tr></thead>
            <tbody>{CRITERIA.map((c) => {
              const d = cmp?.differences_a_minus_b[c];
              return <tr key={c} className="border-b border-rule/60"><th scope="row" className="py-1 pr-2 font-normal text-body">{CRITERION_LABEL[c]}</th>
                {report.ads.map((r) => <td key={r.ad.id} className="px-2 text-ink">{(r.scores[c] ?? 0).toFixed(1)}</td>)}
                {cmp && d !== undefined && <td className={`px-2 font-semibold ${d > 0 ? "text-ok" : d < 0 ? "text-danger" : "text-muted"}`}>{d > 0 ? "+" : ""}{d.toFixed(1)}</td>}</tr>;
            })}</tbody>
          </table>
        </div>
      </section>

      {/* Personas */}
      <section aria-labelledby="pf-h" className="space-y-2">
        <h4 id="pf-h" className="text-small font-semibold text-ink">Persona feedback</h4>
        {ids.map((id) => <Persona key={id} report={report} results={report.ads} personaId={id} />)}
      </section>

      <div className="flex flex-wrap gap-2">
        {report.ads.map((r, n) => <Button key={r.ad.id} variant="secondary" disabled={busy} onClick={() => onImprove(report.id, r.ad)}>Suggest improvements{b ? ` for Ad ${"AB"[n]}` : ""}</Button>)}
      </div>
    </div>
  );
}
