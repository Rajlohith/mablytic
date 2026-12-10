import { useEffect, useState } from "react";
import { request } from "@/api/client";

interface Provider { provider: string; configured: boolean; interval_hours: number; last_attempt_at: string | null; last_success_at: string | null; last_added: number | null; last_error: string | null }

const when = (v: string | null) => (v ? new Date(/Z|[+-]\d\d:\d\d$/.test(v) ? v : `${v}Z`).toLocaleString() : "Never");
const status = (p: Provider) => !p.configured ? "Not configured" : p.last_error ? `Failing: ${p.last_error}` : p.last_success_at ? "Healthy" : "Not fetched yet";

export default function ProvidersPage() {
  const [rows, setRows] = useState<Provider[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    request<Provider[]>("/admin/news/providers").then(setRows).catch((e) => setError(e instanceof Error ? e.message : "Couldn't load providers."));
  }, []);
  if (error) return <p role="alert">{error}</p>;
  if (!rows) return <p>Loading providers…</p>;
  if (!rows.length) return <p>No providers found.</p>;
  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-bold">News providers</h1>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-small">
          <thead><tr>{["Provider", "Status", "Last success", "Last attempt", "Last added", "Interval"].map((h) => <th key={h} className="p-2">{h}</th>)}</tr></thead>
          <tbody>
            {rows.map((p) => (
              <tr key={p.provider} className="border-t border-rule">
                <td className="p-2">{p.provider}</td><td className="p-2">{status(p)}</td><td className="p-2">{when(p.last_success_at)}</td>
                <td className="p-2">{when(p.last_attempt_at)}</td><td className="p-2">{p.last_added ?? "—"}</td><td className="p-2">{p.interval_hours} h</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
