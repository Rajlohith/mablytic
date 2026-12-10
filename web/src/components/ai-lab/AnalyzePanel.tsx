import { useEffect, useState } from "react";
import { Button } from "@/components/ui/Button";
import type { Ad } from "@/types";
import { AdPreview } from "./AdPreview";
import { MAX_PERSONAS, type Persona } from "./types";

interface Props {
  ads: Ad[];
  personas: Persona[];
  selected: number[];
  running: boolean;
  onRun: (adIds: number[], personaIds: number[]) => void;
  onEditPersonas: () => void;
}

const STEPS = ["Choose advertisements", "Review personas", "Run evaluation"];

export function AnalyzePanel({ ads, personas, selected, running, onRun, onEditPersonas }: Props) {
  const [mode, setMode] = useState<"single" | "compare">("single");
  const [a, setA] = useState("");
  const [b, setB] = useState("");
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!running) { setTick(0); return; }
    const t = setInterval(() => setTick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, [running]);

  const adA = ads.find((x) => String(x.id) === a);
  const adB = ads.find((x) => String(x.id) === b);
  const chosen = personas.filter((p) => p.id !== undefined && selected.includes(p.id));
  const duplicate = mode === "compare" && !!a && a === b;
  const problems = [
    !a && "Choose Ad A.",
    mode === "compare" && !b && "Choose Ad B to compare.",
    duplicate && "Ad A and Ad B must be different advertisements.",
    selected.length < 1 && "Select at least one persona.",
    selected.length > MAX_PERSONAS && `Select at most ${MAX_PERSONAS} personas.`,
  ].filter(Boolean) as string[];
  const ready = problems.length === 0;
  const calls = mode === "compare" ? 2 : 1;

  const select = (label: string, value: string, set: (v: string) => void, other: string) => (
    <label className="block font-sans">
      <span className="mb-1 block text-small font-semibold text-ink">{label}</span>
      <select value={value} onChange={(e) => set(e.target.value)} disabled={running}
        className="w-full rounded border border-rule bg-white px-3 py-2 text-small text-ink hover:border-muted">
        <option value="">Select an advertisement…</option>
        {ads.map((x) => <option key={x.id} value={x.id} disabled={String(x.id) === other}>{x.title}{String(x.id) === other ? " (already selected)" : ""}</option>)}
      </select>
    </label>
  );

  return (
    <section aria-labelledby="analyze-h" className="space-y-6">
      <div>
        <h2 id="analyze-h" className="font-headline text-xl text-ink">Analyse advertisements</h2>
        <ol className="mt-2 flex flex-wrap gap-x-4 gap-y-1 font-sans text-small text-muted">
          {STEPS.map((s, i) => <li key={s}><span className="mr-1 inline-flex h-5 w-5 items-center justify-center rounded-full bg-wash text-meta font-semibold text-ink">{i + 1}</span>{s}</li>)}
        </ol>
      </div>

      <fieldset className="font-sans" disabled={running}>
        <legend className="mb-1 text-small font-semibold text-ink">What would you like to do?</legend>
        <div className="inline-flex overflow-hidden rounded border border-ink" role="radiogroup" aria-label="Evaluation mode">
          {([["single", "Evaluate one ad"], ["compare", "Compare two ads (A/B)"]] as const).map(([v, text]) => (
            <label key={v} className={`cursor-pointer px-3 py-2 text-small font-semibold focus-within:outline focus-within:outline-2 focus-within:outline-accent ${mode === v ? "bg-ink text-white" : "text-ink hover:bg-wash"}`}>
              <input type="radio" name="mode" value={v} checked={mode === v} onChange={() => { setMode(v); if (v === "single") setB(""); }} className="sr-only" />
              {text}
            </label>
          ))}
        </div>
      </fieldset>

      <div className={`grid gap-4 ${mode === "compare" ? "lg:grid-cols-2" : "max-w-xl"}`}>
        <div className="space-y-3">
          {select(mode === "compare" ? "Ad A" : "Advertisement", a, setA, b)}
          {adA ? <AdPreview ad={adA} label={mode === "compare" ? "Ad A" : "Selected advertisement"} /> : <p className="rounded border border-dashed border-rule p-4 font-sans text-small text-muted">Preview appears here.</p>}
        </div>
        {mode === "compare" && (
          <div className="space-y-3">
            {select("Ad B", b, setB, a)}
            {adB ? <AdPreview ad={adB} label="Ad B" /> : <p className="rounded border border-dashed border-rule p-4 font-sans text-small text-muted">Preview appears here.</p>}
          </div>
        )}
      </div>

      <div className="rounded border border-rule bg-wash p-4 font-sans">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-small font-semibold text-ink">Participating personas ({chosen.length} of {MAX_PERSONAS})</h3>
          <Button size="sm" variant="secondary" onClick={onEditPersonas} disabled={running}>Choose personas</Button>
        </div>
        {chosen.length === 0 ? <p className="mt-2 text-small text-muted">None selected. Choose personas on the Personas tab.</p> : (
          <ul className="mt-2 flex flex-wrap gap-2">{chosen.map((p) => <li key={p.id} className="rounded-full border border-accent px-3 py-1 text-small text-ink">{p.name}</li>)}</ul>
        )}
      </div>

      {problems.length > 0 && <ul aria-live="polite" className="font-sans text-small text-muted">{problems.map((p) => <li key={p}>• {p}</li>)}</ul>}

      <div className="flex flex-wrap items-center gap-3">
        <Button disabled={!ready} loading={running} onClick={() => onRun([a, b].filter(Boolean).map(Number), selected)}>
          {mode === "compare" ? "Compare advertisements" : "Analyze advertisement"}
        </Button>
        {running && (
          <p role="status" className="font-sans text-small text-muted">
            Gemini is scoring {calls} advertisement{calls > 1 ? "s" : ""} with {selected.length} persona{selected.length === 1 ? "" : "s"}
            {mode === "compare" ? ", then writing a comparison" : ""}… {tick}s. This can take up to a minute.
          </p>
        )}
      </div>
    </section>
  );
}
