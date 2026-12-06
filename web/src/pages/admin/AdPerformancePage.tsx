import { useEffect, useState, type FormEvent } from "react";
import { adminApi } from "@/api/services";
import { Card, PageHeader, TableShell, td, th } from "@/components/admin/AdminUI";
import { Button } from "@/components/ui/Button";
import { EmptyState, ErrorState, LoadingBlock } from "@/components/ui/feedback";
import { TextField } from "@/components/ui/fields";
import { useToast } from "@/context/ToastContext";
import { useAsync } from "@/hooks/useAsync";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { formatNumber, formatPercent } from "@/lib/format";
import type { AdPerformanceEvaluation, AdPerformancePolicy } from "@/types";

const statusLabels: Record<string, string> = {
  insufficient_data: "Insufficient data",
  performing_adequately: "Performing adequately",
  underperforming: "Underperforming",
  temporarily_excluded: "Temporarily excluded",
  recovered_performance: "Recovered performance",
};

function statusClass(row: AdPerformanceEvaluation) {
  if (row.effective_excluded) return "text-danger";
  if (row.status === "underperforming") return "text-warning";
  if (row.status === "performing_adequately" || row.status === "recovered_performance") return "text-success";
  return "text-muted";
}

export default function AdPerformancePage() {
  useDocumentTitle("Ad performance guardrails");
  const toast = useToast();
  const { data, error, loading, reload, setData } = useAsync((signal) => adminApi.adPerformance(signal), []);
  const [policy, setPolicy] = useState<AdPerformancePolicy | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => { if (data) setPolicy(data.policy); }, [data]);

  const updatePolicy = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!policy) return;
    setBusy(true);
    try {
      const result = await adminApi.updateAdPerformancePolicy(policy);
      setPolicy(result.policy);
      toast.success("Guardrail policy updated.");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Couldn’t update the policy.");
    } finally { setBusy(false); }
  };

  const evaluate = async () => {
    setBusy(true);
    try {
      const result = await adminApi.evaluateAdPerformance();
      setData((current) => current ? { ...current, advertisements: result.evaluations } : current);
      toast.success("Advertisement performance evaluated.");
    } catch (err) { toast.error(err instanceof Error ? err.message : "Couldn’t evaluate performance."); }
    finally { setBusy(false); }
  };

  const override = async (id: number, action: "include" | "exclude" | "clear") => {
    setBusy(true);
    try {
      const row = await adminApi.overrideAdPerformance(id, action);
      setData((current) => current ? { ...current, advertisements: current.advertisements.map((item) => item.ad_id === id ? row : item) } : current);
      toast.success(action === "clear" ? "Override cleared." : `Advertisement ${action}d.`);
    } catch (err) { toast.error(err instanceof Error ? err.message : "Couldn’t apply the override."); }
    finally { setBusy(false); }
  };

  return <div>
    <PageHeader title="Ad performance guardrails" description="Use attributed evidence to protect delivery from consistently underperforming creatives." actions={<Button onClick={() => void evaluate()} loading={busy}>Evaluate performance</Button>} />
    {loading && <LoadingBlock label="Loading performance evidence" />}
    {error && <ErrorState message={error} onRetry={reload} />}
    {data && policy && <>
      <Card title="Evaluation policy">
        <form className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4" onSubmit={(event) => void updatePolicy(event)}>
          <TextField label="Minimum impressions" type="number" min={1} value={policy.min_impressions} onChange={(e) => setPolicy({ ...policy, min_impressions: Number(e.target.value) })} />
          <TextField label="CTR threshold (%)" type="number" min={0} max={100} step="0.1" value={(policy.ctr_threshold * 100).toFixed(2)} onChange={(e) => setPolicy({ ...policy, ctr_threshold: Number(e.target.value) / 100 })} />
          <TextField label="Window (days)" type="number" min={1} value={policy.evaluation_window_days} onChange={(e) => setPolicy({ ...policy, evaluation_window_days: Number(e.target.value) })} />
          <TextField label="Exclusion confirmations" type="number" min={1} value={policy.exclusion_evaluations} onChange={(e) => setPolicy({ ...policy, exclusion_evaluations: Number(e.target.value) })} />
          <TextField label="Recovery confirmations" type="number" min={1} value={policy.recovery_evaluations} onChange={(e) => setPolicy({ ...policy, recovery_evaluations: Number(e.target.value) })} />
          <TextField label="Cooldown (hours)" type="number" min={0} value={policy.exclusion_cooldown_hours} onChange={(e) => setPolicy({ ...policy, exclusion_cooldown_hours: Number(e.target.value) })} />
          <div className="flex items-end"><Button type="submit" loading={busy}>Save policy</Button></div>
        </form>
        <p className="mt-3 font-sans text-meta text-muted">An ad is excluded only after the configured evidence threshold and repeated evaluations. The confidence interval is Wilson-based at {(policy.confidence_level * 100).toFixed(0)}%.</p>
      </Card>
      <div className="mt-6">
        {data.advertisements.length === 0 ? <EmptyState title="No evaluations yet">Run an evaluation to establish an evidence record for each advertisement.</EmptyState> : <TableShell caption="Advertisement performance evidence"><thead><tr><th className={th}>Advertisement</th><th className={th}>Status</th><th className={th}>Evidence</th><th className={th}>CTR interval</th><th className={th}>Alternatives</th><th className={th}>Actions</th></tr></thead><tbody>{data.advertisements.map((row) => <tr key={row.ad_id}><td className={`${td} font-semibold text-ink`}>{row.title ?? `Ad #${row.ad_id}`}<div className="text-meta font-normal text-muted">{row.placement ?? "any"} · {row.category ?? "uncategorized"}</div></td><td className={`${td} font-semibold ${statusClass(row)}`}>{statusLabels[row.status] ?? row.status}{row.manual_override && <div className="text-meta font-normal text-muted">Manual: {row.manual_override}</div>}</td><td className={td}>{formatNumber(row.impressions)} impressions · {formatNumber(row.clicks)} clicks<div className="text-meta text-muted">CTR {formatPercent(row.ctr * 100)}</div></td><td className={td}>{formatPercent(row.ctr_lower * 100)}–{formatPercent(row.ctr_upper * 100)}<div className="text-meta text-muted">Target {formatPercent(row.ctr_threshold * 100)}</div></td><td className={td}>{row.alternative_candidate_ids.length ? `${row.alternative_candidate_ids.length} candidate(s)` : "None available"}<div className="text-meta text-muted">{row.alternative_delivered ? "Available for delivery" : "Not delivered"}</div></td><td className={td}><div className="flex flex-wrap gap-1">{row.effective_excluded ? <Button size="sm" variant="secondary" disabled={busy} onClick={() => void override(row.ad_id, "include")}>Include</Button> : <Button size="sm" variant="secondary" disabled={busy} onClick={() => void override(row.ad_id, "exclude")}>Exclude</Button>}{row.manual_override && <Button size="sm" variant="ghost" disabled={busy} onClick={() => void override(row.ad_id, "clear")}>Clear override</Button>}</div>{row.exclusion_reason && <p className="mt-2 max-w-xs text-meta text-muted">{row.exclusion_reason}</p>}</td></tr>)}</tbody></TableShell>}
      </div>
    </>}
  </div>;
}
