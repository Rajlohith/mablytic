import { useMemo, useState } from "react";
import { adminApi } from "@/api/services";
import { Card, PageHeader, TableShell, td, th } from "@/components/admin/AdminUI";
import { Button } from "@/components/ui/Button";
import { EmptyState, ErrorState, LoadingBlock } from "@/components/ui/feedback";
import { TextField } from "@/components/ui/fields";
import { useAsync } from "@/hooks/useAsync";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { formatNumber, formatPercent } from "@/lib/format";
import type { EvaluationRow } from "@/types";

function interval(row: EvaluationRow) {
  return row.ctr_confidence_interval_95 ? `${formatPercent(row.ctr_confidence_interval_95[0])}–${formatPercent(row.ctr_confidence_interval_95[1])}` : "—";
}

function MetricsTable({ rows, label }: { rows: EvaluationRow[]; label: string }) {
  if (!rows.length) return <EmptyState title={`No ${label.toLowerCase()} data`} />;
  return <TableShell caption={label}><thead><tr><th className={th}>{label}</th><th className={th}>Impressions</th><th className={th}>Clicks</th><th className={th}>CTR</th><th className={th}>95% interval</th></tr></thead><tbody>{rows.map((row, index) => <tr key={`${label}-${index}`}><td className={`${td} font-semibold text-ink`}>{row.experiment_variant ?? row.model_name ?? row.placement ?? row.actor_type ?? row.date ?? row.campaign_name ?? "Unassigned"}{row.model_version ? <span className="ml-1 font-normal text-muted">v{row.model_version}</span> : null}</td><td className={td}>{formatNumber(row.impressions)}</td><td className={td}>{formatNumber(row.clicks)}</td><td className={td}>{formatPercent(row.ctr)}</td><td className={td}>{interval(row)}</td></tr>)}</tbody></TableShell>;
}

export default function RecommendationAnalyticsPage() {
  useDocumentTitle("Recommendation evaluation");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [applied, setApplied] = useState({ start: "", end: "" });
  const { data, error, loading, reload } = useAsync((signal) => adminApi.recommendationEvaluation({ start_date: applied.start || undefined, end_date: applied.end || undefined }, signal), [applied.start, applied.end]);
  const dailyMax = useMemo(() => Math.max(...(data?.daily.map((row) => row.impressions) ?? [0]), 1), [data]);

  return <div>
    <PageHeader title="Recommendation evaluation" description="Attributed exposures and clicks across recommendation models and experiments." />
    <Card title="Event-date filters"><form className="flex flex-wrap items-end gap-3" onSubmit={(event) => { event.preventDefault(); setApplied({ start, end }); }}><TextField label="From" type="date" value={start} onChange={(e) => setStart(e.target.value)} /><TextField label="To" type="date" value={end} onChange={(e) => setEnd(e.target.value)} /><Button type="submit">Apply filters</Button>{(applied.start || applied.end) && <Button variant="ghost" onClick={() => { setStart(""); setEnd(""); setApplied({ start: "", end: "" }); }}>Clear</Button>}</form><p className="mt-3 font-sans text-meta text-muted">{data?.date_filter.timestamp_basis ?? "Impressions and clicks are grouped by their own event timestamps."}</p></Card>
    {loading && <LoadingBlock label="Loading recommendation evaluation" />}
    {error && <ErrorState message={error} onRetry={reload} />}
    {data && !loading && <>
      <div className="mt-6 grid gap-6 xl:grid-cols-2"><Card title="Experiment and variant comparison"><MetricsTable rows={data.experiment} label="Variant" /></Card><Card title="Model and version comparison"><MetricsTable rows={data.model_version} label="Model" /></Card></div>
      <div className="mt-6 grid gap-6 xl:grid-cols-2"><Card title="Placement performance"><MetricsTable rows={data.placement} label="Placement" /></Card><Card title="Actor performance"><MetricsTable rows={data.actor_type} label="Actor" /></Card></div>
      <div className="mt-6 grid gap-6 xl:grid-cols-2"><Card title="Daily performance"><MetricsTable rows={data.daily} label="Date" /></Card><Card title="Campaign performance"><MetricsTable rows={data.campaign} label="Campaign" /></Card></div>
      {data.experiment.length > 0 && <Card title="Coverage and audience reach" action={<span className="font-sans text-meta text-muted">Attributed impressions only</span>}><TableShell caption="Experiment reach and recommendation coverage"><thead><tr><th className={th}>Variant</th><th className={th}>Unique users</th><th className={th}>Anonymous sessions</th><th className={th}>Selected ads</th><th className={th}>Candidate coverage</th><th className={th}>Diversity</th></tr></thead><tbody>{data.experiment.map((row, index) => <tr key={index}><td className={td}>{row.experiment_variant ?? "Unassigned"}</td><td className={td}>{formatNumber(row.unique_authenticated_users ?? 0)}</td><td className={td}>{formatNumber(row.unique_anonymous_sessions ?? 0)}</td><td className={td}>{formatNumber(row.unique_ads ?? 0)}</td><td className={td}>{((row.candidate_coverage ?? 0) * 100).toFixed(1)}%</td><td className={td}>{((row.recommendation_diversity ?? 0) * 100).toFixed(1)}%</td></tr>)}</tbody></TableShell></Card>}
      <Card title="Impression volume trend"><div className="space-y-2">{data.daily.length === 0 ? <EmptyState title="No daily exposure data" /> : data.daily.map((row) => <div key={row.date} className="grid grid-cols-[5rem_1fr_4rem] items-center gap-3 font-sans text-small"><span className="text-muted">{row.date}</span><div className="h-5 rounded bg-wash"><div className="h-5 rounded bg-ink" style={{ width: `${Math.max((row.impressions / dailyMax) * 100, row.impressions ? 4 : 0)}%` }} /></div><span className="text-right text-muted">{formatNumber(row.impressions)}</span></div>)}</div></Card>
      <p className="mt-4 font-sans text-meta text-muted">Metrics describe valid recommendation-attributed impressions and impression-attributed clicks. Confidence intervals are descriptive; they do not establish causal model improvement or statistical significance by themselves.</p>
    </>}
  </div>;
}
