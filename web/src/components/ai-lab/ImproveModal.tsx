import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/ui/Modal";
import { changeKind, wordDiff, type Part } from "@/lib/diff";
import type { Improvement } from "./types";

interface Original { title: string; content: string; call_to_action: string }
interface Props {
  open: boolean;
  original: Original;
  suggestion: Improvement | null;
  feedback: string[];
  saving: boolean;
  error: string;
  onApply: (s: Improvement) => void;
  onCancel: () => void;
}

const markup = (parts: Part[]) => parts.map((p, i) => p.kind === "same" ? <span key={i}>{p.text}</span>
  : p.kind === "added" ? <ins key={i} className="rounded bg-ok-bg px-0.5 text-ok no-underline">{p.text}</ins>
  : <del key={i} className="rounded bg-danger-bg px-0.5 text-danger">{p.text}</del>);
const KIND = { unchanged: "Unchanged", added: "Added", removed: "Removed", rewritten: "Rewritten" } as const;

function Row({ label, before, after }: { label: string; before: string; after: string }) {
  const kind = changeKind(before, after);
  const d = wordDiff(before, after);
  return (
    <section aria-label={label} className={`rounded border p-3 ${kind === "unchanged" ? "border-rule" : "border-warn"}`}>
      <h4 className="mb-2 flex items-center gap-2 text-small font-semibold text-ink">{label}
        <span className={`rounded px-1.5 py-0.5 text-meta ${kind === "unchanged" ? "bg-wash text-muted" : "bg-warn-bg text-warn"}`}>{KIND[kind]}</span></h4>
      <div className="grid gap-3 md:grid-cols-2">
        <div><p className="text-meta font-semibold uppercase text-muted">Original</p><p className="whitespace-pre-wrap text-small text-body">{before ? markup(d.original) : <em className="text-muted">Empty</em>}</p></div>
        <div><p className="text-meta font-semibold uppercase text-muted">AI-improved</p><p className="whitespace-pre-wrap text-small text-body">{after ? markup(d.suggested) : <em className="text-muted">Empty</em>}</p></div>
      </div>
    </section>
  );
}

export function ImproveModal({ open, original, suggestion, feedback, saving, error, onApply, onCancel }: Props) {
  const s = suggestion;
  const problems = s ? [
    !s.title.trim() && "The suggested headline is empty.",
    !s.content.trim() && "The suggested copy is empty.",
    s.call_to_action.length > 60 && "The suggested CTA is longer than 60 characters.",
  ].filter(Boolean) as string[] : [];
  return (
    <Modal open={open} size="wide" title="Review AI-suggested improvements" onClose={() => !saving && onCancel()}
      footer={<><Button variant="secondary" disabled={saving} onClick={onCancel}>Cancel</Button>
        <Button loading={saving} disabled={!s || problems.length > 0} onClick={() => s && onApply(s)}>Apply Improvements</Button></>}>
      {s && (
        <div className="space-y-3 font-sans">
          <p className="text-small text-muted">Nothing is saved until you choose Apply Improvements. Cancel keeps the current advertisement.</p>
          <div className="hidden gap-3 text-small font-semibold text-ink md:grid md:grid-cols-2" aria-hidden><span>Original advertisement</span><span>AI-improved advertisement</span></div>
          <Row label="Headline" before={original.title} after={s.title} />
          <Row label="Advertisement copy" before={original.content} after={s.content} />
          <Row label="Call to action" before={original.call_to_action || "Learn more"} after={s.call_to_action} />
          <p className="text-meta text-muted">CTA length: {s.call_to_action.length}/60</p>
          {(s.rationale || feedback.length > 0) && (
            <section aria-label="Why these changes" className="rounded bg-wash p-3 text-small">
              {s.rationale && <p className="text-body"><b className="text-ink">Rationale:</b> {s.rationale}</p>}
              {feedback.length > 0 && <><p className="mt-2 font-semibold text-ink">Persona weaknesses this responds to</p><ul className="list-disc pl-5 text-body">{feedback.slice(0, 5).map((f) => <li key={f}>{f}</li>)}</ul></>}
            </section>
          )}
          {problems.length > 0 && <ul role="alert" className="rounded bg-danger-bg p-2 text-small text-danger">{problems.map((p) => <li key={p}>{p}</li>)}</ul>}
          {error && <p role="alert" className="rounded bg-danger-bg p-2 text-small text-danger">{error}</p>}
        </div>
      )}
    </Modal>
  );
}
