import { useEffect, useState } from "react";
import { request } from "@/api/client";

interface Row { source: string; impressions: number; clicks: number; ctr: number }

export default function TargetingSourcesPage() {
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [rows, setRows] = useState<Row[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let stale = false;
    const q = new URLSearchParams();
    if (start) q.set("start_date", start);
    if (end) q.set("end_date", end);
    setError("");
    setRows(null);
    request<Row[]>(`/admin/analytics/targeting-sources?${q}`)
      .then((r) => { if (!stale) setRows(r); })
      .catch((e) => { if (!stale) setError(e instanceof Error ? e.message : "Couldn't load targeting analytics."); });
    return () => { stale = true; };
  }, [start, end]);
  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-bold">Targeting sources</h1>
      <div className="flex flex-wrap gap-4">
        <label>From (UTC) <input type="date" value={start} onChange={(e) => setStart(e.target.value)} /></label>
        <label>To (UTC) <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></label>
      </div>
      {error ? <p role="alert">{error}</p> : !rows ? <p>Loading…</p> : !rows.some((r) => r.impressions) ? <p>No attributed impressions in this range.</p> : (
        <table className="w-full text-left text-small">
          <thead><tr>{["Source", "Impressions", "Clicks", "CTR"].map((h) => <th key={h} className="p-2">{h}</th>)}</tr></thead>
          <tbody>{rows.map((r) => <tr key={r.source} className="border-t border-rule"><td className="p-2">{r.source}</td><td className="p-2">{r.impressions}</td><td className="p-2">{r.clicks}</td><td className="p-2">{r.ctr}%</td></tr>)}</tbody>
        </table>
      )}
    </div>
  );
}
