import { useEffect, useState } from "react";
import { request } from "@/api/client";
import { Badge } from "@/components/ui/feedback";

export interface Provider {
  provider: string; configured: boolean; interval_hours: number;
  last_attempt_at: string | null; last_success_at: string | null; last_added: number | null; last_error: string | null;
  // Added with the six-provider scheduler; optional so an older backend still renders.
  requires_api_key?: boolean; auth_label?: string; enabled?: boolean; disabled_reason?: string; plan?: string | null; plan_note?: string;
  next_eligible_fetch_at?: string | null; last_status_code?: number | null; rate_limited?: boolean;
  requests_24h?: number | null; requests_30d?: number | null; points_30d?: number | null;
  published_limit?: string; quota_status?: string; rate_limit_note?: string; max_articles_per_request?: number | null;
}

const when = (v: string | null | undefined) => (v ? new Date(/Z|[+-]\d\d:\d\d$/.test(v) ? v : `${v}Z`).toLocaleString() : "Never");
export const providerStatus = (p: Provider): { text: string; tone: "ok" | "warn" | "danger" | "neutral" } =>
  p.enabled === false ? { text: "Disabled", tone: "neutral" }
  : !p.configured ? { text: "Not configured", tone: "neutral" }
  : p.rate_limited ? { text: "Rate-limited (HTTP 429)", tone: "warn" }
  : p.last_error ? { text: `Failing: ${p.last_error}`, tone: "danger" }
  : p.last_success_at ? { text: "Healthy", tone: "ok" } : { text: "Not fetched yet", tone: "neutral" };

export default function ProvidersPage() {
  const [rows, setRows] = useState<Provider[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    // Read-only: this endpoint reports stored scheduler state and never calls a news API.
    request<Provider[]>("/admin/news/providers").then(setRows).catch((e) => setError(e instanceof Error ? e.message : "Couldn't load providers."));
  }, []);
  if (error) return <p role="alert" className="text-danger">{error}</p>;
  if (!rows) return <p>Loading providers…</p>;
  if (!rows.length) return <p>No providers found.</p>;
  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-bold">News providers</h1>
      <p className="font-sans text-small text-muted">Each provider has its own schedule and sends one request per run. Opening this page sends no requests.</p>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[60rem] text-left text-small">
          <caption className="sr-only">News API providers, configuration and schedule</caption>
          <thead><tr>{["Provider", "Access", "Status", "Interval", "Last attempt", "Last success", "Next eligible", "Last added", "Requests 24 h / 30 d", "Quota"].map((h) => <th key={h} scope="col" className="p-2">{h}</th>)}</tr></thead>
          <tbody>
            {rows.map((p) => {
              const st = providerStatus(p);
              return (
                <tr key={p.provider} className="border-t border-rule align-top">
                  <th scope="row" className="p-2 text-left font-semibold">{p.provider}</th>
                  <td className="p-2">{p.auth_label ?? (p.configured ? "Configured" : "Not configured")}{p.plan && <div className="text-meta text-muted">Plan: {p.plan}</div>}</td>
                  <td className="p-2"><Badge tone={st.tone}>{st.text}</Badge>{p.enabled === false && p.disabled_reason && <div className="mt-1 max-w-[16rem] text-meta text-muted">{p.disabled_reason}</div>}</td>
                  <td className="p-2">{p.interval_hours} h</td>
                  <td className="p-2">{when(p.last_attempt_at)}</td>
                  <td className="p-2">{when(p.last_success_at)}</td>
                  <td className="p-2">{p.enabled === false ? "—" : p.next_eligible_fetch_at ? when(p.next_eligible_fetch_at) : "Next scheduler check"}</td>
                  <td className="p-2">{p.last_added ?? "—"}</td>
                  <td className="p-2">{p.requests_24h === null ? "—" : `${p.requests_24h ?? 0} / ${p.requests_30d ?? 0}`}{p.points_30d != null && <div className="text-meta text-muted">{p.points_30d} points (30 d)</div>}</td>
                  <td className="max-w-[18rem] p-2 text-meta text-muted">{p.quota_status ?? p.published_limit}{p.rate_limit_note && <div>{p.rate_limit_note}</div>}{p.max_articles_per_request != null && <div>Max {p.max_articles_per_request} articles/request</div>}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
