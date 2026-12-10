import { useCallback, useEffect, useState } from "react";
import { request } from "@/api/client";
import { AnalyzePanel } from "@/components/ai-lab/AnalyzePanel";
import { ImproveModal } from "@/components/ai-lab/ImproveModal";
import { PersonasPanel } from "@/components/ai-lab/PersonasPanel";
import { ReportView } from "@/components/ai-lab/ReportView";
import { SYNTHETIC_NOTE, type AdSummary, type Improvement, type Persona, type Report } from "@/components/ai-lab/types";
import { PageHeader } from "@/components/admin/AdminUI";
import { EmptyState } from "@/components/ui/feedback";
import { useToast } from "@/context/ToastContext";
import type { Ad } from "@/types";

type Tab = "personas" | "analyze" | "reports";
const TABS: [Tab, string][] = [["personas", "1. Personas"], ["analyze", "2. Analyze"], ["reports", "3. Reports"]];

export default function AiLabPage() {
  const toast = useToast();
  const [tab, setTab] = useState<Tab>("personas");
  const [personas, setPersonas] = useState<Persona[]>([]);
  const [ads, setAds] = useState<Ad[]>([]);
  const [reports, setReports] = useState<Report[]>([]);
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState<number[]>([]);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState("");
  const [openId, setOpenId] = useState<number | null>(null);
  const [improving, setImproving] = useState(false);
  const [review, setReview] = useState<{ reportId: number; ad: AdSummary; suggestion: Improvement; feedback: string[] } | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");

  const load = useCallback(async () => {
    const [p, r, a] = await Promise.all([
      request<Persona[]>("/admin/ai/personas"), request<Report[]>("/admin/ai/evaluations"), request<Ad[]>("/admin/ads"),
    ]);
    setPersonas(p); setReports(r); setAds(a);
    setSelected((s) => s.filter((id) => p.some((x) => x.id === id)));
  }, []);
  useEffect(() => { load().catch((e) => setError(e instanceof Error ? e.message : "Couldn't load the AI Lab.")).finally(() => setLoading(false)); }, [load]);

  const run = async (adIds: number[], personaIds: number[]) => {
    setRunning(true); setError("");
    try {
      const out = await request<Report>("/admin/ai/evaluations", { method: "POST", body: { ad_ids: adIds, persona_ids: personaIds } });
      await load();
      setOpenId(out.id); setTab("reports");
      toast.success("Evaluation complete.");
    } catch (e) { setError(e instanceof Error ? e.message : "The evaluation failed. Try again."); }
    finally { setRunning(false); }
  };

  const improve = async (reportId: number, ad: AdSummary) => {
    setImproving(true); setError(""); setSaveError("");
    try {
      const suggestion = await request<Improvement>(`/admin/ai/evaluations/${reportId}/improve/${ad.id}`, { method: "POST" });
      const rep = reports.find((r) => r.id === reportId);
      const feedback = (rep?.ads.find((x) => x.ad.id === ad.id)?.personas ?? []).flatMap((v) => v.weaknesses);
      // Show the ad as it is saved now, not as it was when the report ran.
      const current = ads.find((x) => x.id === ad.id);
      const base: AdSummary = current ? { ...ad, title: current.title, content: current.content, call_to_action: current.call_to_action ?? "" } : ad;
      setReview({ reportId, ad: base, suggestion, feedback: [...new Set(feedback)] });
    } catch (e) { setError(e instanceof Error ? e.message : "Couldn't generate suggestions."); }
    finally { setImproving(false); }
  };

  const apply = async (s: Improvement) => {
    if (!review) return;
    setSaving(true); setSaveError("");
    try {
      await request(`/admin/ads/${review.ad.id}`, { method: "PUT", body: { title: s.title.trim(), content: s.content.trim(), call_to_action: s.call_to_action.trim().slice(0, 60) } });
      toast.success("Improvements applied to the advertisement.");
      setReview(null);
      await load();
    } catch (e) { setSaveError(e instanceof Error ? e.message : "Couldn't save the changes. The advertisement was not changed."); }
    finally { setSaving(false); }
  };

  const current = reports.find((r) => r.id === openId) ?? reports[0];

  return (
    <div className="space-y-6">
      <PageHeader title="AI Lab" description="Test advertisements against synthetic personas before they go live." />
      <p className="rounded bg-wash p-3 font-sans text-small text-body">{SYNTHETIC_NOTE}</p>
      {error && <p role="alert" className="rounded border border-danger bg-danger-bg p-3 font-sans text-small text-danger">{error}</p>}

      <div role="tablist" aria-label="AI Lab sections" className="flex gap-1 overflow-x-auto border-b border-rule font-sans">
        {TABS.map(([id, label]) => (
          <button key={id} role="tab" type="button" id={`tab-${id}`} aria-selected={tab === id} aria-controls={`panel-${id}`} onClick={() => setTab(id)}
            className={`whitespace-nowrap px-4 py-2 text-small ${tab === id ? "border-b-2 border-ink font-semibold text-ink" : "text-muted hover:text-ink"}`}>{label}</button>
        ))}
      </div>

      <div role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
        {tab === "personas" && <PersonasPanel personas={personas} loading={loading} selected={selected} onSelectedChange={setSelected} onChanged={load} />}
        {tab === "analyze" && <AnalyzePanel ads={ads} personas={personas} selected={selected} running={running} onRun={(a, p) => void run(a, p)} onEditPersonas={() => setTab("personas")} />}
        {tab === "reports" && (reports.length === 0 ? <EmptyState title="No reports yet">Run an evaluation to see results here.</EmptyState> : current && (
          <div className="space-y-4">
            <label className="block font-sans text-small">
              <span className="mb-1 block font-semibold text-ink">Report history</span>
              <select value={current.id} onChange={(e) => setOpenId(Number(e.target.value))} className="w-full max-w-xl rounded border border-rule bg-white px-3 py-2 text-ink">
                {reports.map((r) => <option key={r.id} value={r.id}>#{r.id}: {r.ads.map((x) => x.ad.title).join(" vs ")}{r.created_at ? ` (${new Date(r.created_at).toLocaleString()})` : ""}</option>)}
              </select>
            </label>
            <ReportView report={current} busy={improving} onImprove={(id, ad) => void improve(id, ad)} />
          </div>
        ))}
      </div>

      <ImproveModal open={!!review} original={review?.ad ?? { title: "", content: "", call_to_action: "" }} suggestion={review?.suggestion ?? null} feedback={review?.feedback ?? []}
        saving={saving} error={saveError} onApply={(s) => void apply(s)} onCancel={() => setReview(null)} />
    </div>
  );
}
