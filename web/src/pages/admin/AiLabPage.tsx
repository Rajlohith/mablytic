import { useEffect, useState } from "react";
import { request } from "@/api/client";
import { Button } from "@/components/ui/Button";

const KEYS = ["name", "demographics", "interests", "motivations", "personality", "behavior"] as const;
type Row = Record<string, any>;
const blank = () => Object.fromEntries(KEYS.map((k) => [k, ""])) as Row;
const input = "w-full rounded border border-ink/30 p-2";

export default function AiLabPage() {
  const [personas, setPersonas] = useState<Row[]>([]);
  const [ads, setAds] = useState<Row[]>([]);
  const [reports, setReports] = useState<Row[]>([]);
  const [form, setForm] = useState<Row>(blank());
  const [picked, setPicked] = useState<number[]>([]);
  const [a, setA] = useState("");
  const [b, setB] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = async () => {
    setPersonas(await request<Row[]>("/admin/ai/personas"));
    setReports(await request<Row[]>("/admin/ai/evaluations"));
    setAds(await request<Row[]>("/admin/ads"));
  };
  const run = async (job: () => Promise<unknown>) => {
    setBusy(true); setError("");
    try { await job(); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Request failed."); }
    finally { setBusy(false); }
  };
  useEffect(() => { void run(async () => undefined); }, []);

  const improve = (report: number, ad: Row) => run(async () => {
    const s = await request<Row>(`/admin/ai/evaluations/${report}/improve/${ad.id}`, { method: "POST" });
    const ok = window.confirm(`ORIGINAL\n${ad.title}\n${ad.content}\n\nSUGGESTED\n${s.title}\n${s.content}\nCTA idea: ${s.call_to_action}\n\nSave the suggested headline and copy to this ad?`);
    if (ok) await request(`/admin/ads/${ad.id}`, { method: "PUT", body: { title: s.title, content: s.content } });
  });
  const adSelect = (value: string, set: (v: string) => void, label: string) => (
    <select className={input} aria-label={label} value={value} onChange={(e) => set(e.target.value)}>
      <option value="">{label}</option>
      {ads.map((x) => <option key={x.id} value={x.id}>{x.title}</option>)}
    </select>
  );

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold">AI Lab</h1>
      <p>Synthetic opinions from Gemini, not real audience data.</p>
      {error && <p role="alert" className="text-danger">{error}</p>}
      <section className="space-y-2">
        <h2 className="font-bold">Personas</h2>
        {personas.map((p) => (
          <div key={p.id} className="flex items-center gap-2">
            <label className="flex-1"><input type="checkbox" checked={picked.includes(p.id)} onChange={() => setPicked(picked.includes(p.id) ? picked.filter((i) => i !== p.id) : [...picked, p.id])} /> {p.name}</label>
            <Button size="sm" variant="ghost" onClick={() => setForm(p)}>Edit</Button>
            <Button size="sm" variant="ghost" onClick={() => { if (window.confirm(`Delete ${p.name}?`)) { setPicked(picked.filter((i) => i !== p.id)); void run(() => request(`/admin/ai/personas/${p.id}`, { method: "DELETE" })); } }}>Delete</Button>
          </div>
        ))}
        {KEYS.map((k) => <input key={k} className={input} placeholder={k} aria-label={k} value={form[k]} onChange={(e) => setForm({ ...form, [k]: e.target.value })} />)}
        <div className="flex gap-2">
          <Button loading={busy} disabled={!form.name} onClick={() => void run(async () => { await request(`/admin/ai/personas${form.id ? `/${form.id}` : ""}`, { method: form.id ? "PUT" : "POST", body: form }); setForm(blank()); })}>Save persona</Button>
          <Button variant="secondary" loading={busy} onClick={() => void run(() => request("/admin/ai/personas/generate", { method: "POST" }))}>Generate with AI</Button>
        </div>
      </section>
      <section className="space-y-2">
        <h2 className="font-bold">Evaluate or compare</h2>
        {adSelect(a, setA, "Ad A")}
        {adSelect(b, setB, "Ad B (optional, to compare)")}
        <Button loading={busy} disabled={!a || a === b || picked.length < 1 || picked.length > 6}
          onClick={() => void run(() => request("/admin/ai/evaluations", { method: "POST", body: { ad_ids: [a, b].filter(Boolean).map(Number), persona_ids: picked } }))}>Run with ticked personas (max 6)</Button>
      </section>
      <section className="space-y-3">
        <h2 className="font-bold">Reports</h2>
        {reports.map((r) => (
          <details key={r.id} className="rounded border p-3">
            <summary>#{r.id}: {r.ads.map((x: Row) => `${x.ad.title} (${x.overall}/10)`).join(" vs ")}{r.comparison && ` · recommended: ${r.comparison.recommended}`}</summary>
            {r.ads.map((x: Row, n: number) => (
              <div key={x.ad.id} className="mt-3 space-y-1">
                <h3 className="font-semibold">{"AB"[n]}: {x.ad.title}</h3>
                <p>{Object.entries(x.scores).map(([k, v]) => `${k.replace(/_/g, " ")} ${v}`).join(" · ")}</p>
                {x.personas.map((v: Row) => (
                  <p key={v.persona_id}><b>{r.personas.find((p: Row) => p.id === v.persona_id)?.name}: {v.overall}</b>{r.comparison && ` (winner: ${r.comparison.persona_winners[v.persona_id]})`}. {v.explanation} Strengths: {v.strengths.join("; ")}. Weaknesses: {v.weaknesses.join("; ")}.</p>
                ))}
                <Button size="sm" variant="secondary" loading={busy} onClick={() => void improve(r.id, x.ad)}>Suggest improvements</Button>
              </div>
            ))}
          </details>
        ))}
      </section>
    </div>
  );
}
