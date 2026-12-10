import { useState } from "react";
import { request } from "@/api/client";
import { Button } from "@/components/ui/Button";
import { Modal, ConfirmDialog } from "@/components/ui/Modal";
import { TextAreaField, TextField } from "@/components/ui/fields";
import { Badge, EmptyState, LoadingBlock } from "@/components/ui/feedback";
import { useToast } from "@/context/ToastContext";
import { MAX_PERSONAS, PERSONA_FIELDS, blankPersona, type Persona } from "./types";

const LABEL: Record<(typeof PERSONA_FIELDS)[number], string> = {
  demographics: "Demographics", interests: "Interests", motivations: "Motivations", personality: "Personality", behavior: "Behaviour",
};
const tags = (s: string) => s.split(/[,;\n]/).map((t) => t.trim()).filter(Boolean).slice(0, 6);

interface Props {
  personas: Persona[];
  loading: boolean;
  selected: number[];
  onSelectedChange: (ids: number[]) => void;
  onChanged: () => Promise<void>;
}

export function PersonasPanel({ personas, loading, selected, onSelectedChange, onChanged }: Props) {
  const toast = useToast();
  const [editor, setEditor] = useState<{ persona: Persona; mode: "view" | "edit"; draft?: boolean } | null>(null);
  const [gen, setGen] = useState<{ brief: string; busy: boolean; error: string } | null>(null);
  const [toDelete, setToDelete] = useState<Persona | null>(null);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [formError, setFormError] = useState("");

  const atLimit = selected.length >= MAX_PERSONAS;
  const toggle = (id: number) => onSelectedChange(selected.includes(id) ? selected.filter((i) => i !== id) : atLimit ? selected : [...selected, id]);

  const save = async (p: Persona) => {
    if (!p.name.trim()) { setFormError("Give the persona a name."); return; }
    setSaving(true); setFormError("");
    try {
      await request(`/admin/ai/personas${p.id ? `/${p.id}` : ""}`, { method: p.id ? "PUT" : "POST", body: { ...p, name: p.name.trim() } });
      await onChanged();
      toast.success("Persona saved.");
      setEditor(null);
    } catch (e) {
      setFormError(e instanceof Error ? e.message : "Couldn't save the persona.");
    } finally { setSaving(false); }
  };

  const remove = async () => {
    if (!toDelete?.id) return;
    setDeleting(true);
    try {
      await request(`/admin/ai/personas/${toDelete.id}`, { method: "DELETE" });
      onSelectedChange(selected.filter((i) => i !== toDelete.id));
      await onChanged();
      toast.success("Persona deleted.");
      setToDelete(null);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Couldn't delete the persona.");
    } finally { setDeleting(false); }
  };

  const generate = async () => {
    if (!gen) return;
    setGen({ ...gen, busy: true, error: "" });
    try {
      const out = await request<Persona>("/admin/ai/personas/generate", { method: "POST", query: { brief: gen.brief.trim().slice(0, 300), preview: true } });
      setGen(null); setFormError("");
      setEditor({ persona: { ...blankPersona(), ...out }, mode: "edit", draft: true });
    } catch (e) {
      setGen({ ...gen, busy: false, error: e instanceof Error ? e.message : "Generation failed. Try again." });
    }
  };

  return (
    <section aria-labelledby="personas-h" className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id="personas-h" className="font-headline text-xl text-ink">Synthetic personas</h2>
          <p className="font-sans text-small text-muted">Fictional audience profiles. They are not registered users. Pick up to {MAX_PERSONAS} to evaluate with.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span aria-live="polite" className="rounded bg-wash px-2.5 py-1 font-sans text-small font-semibold text-ink">{selected.length} of {MAX_PERSONAS} selected</span>
          <Button variant="secondary" onClick={() => setGen({ brief: "", busy: false, error: "" })}>Generate with AI</Button>
          <Button onClick={() => { setFormError(""); setEditor({ persona: blankPersona(), mode: "edit" }); }}>New persona</Button>
        </div>
      </div>

      {loading ? <LoadingBlock label="Loading personas" /> : personas.length === 0 ? (
        <EmptyState title="No personas yet" action={<Button onClick={() => setGen({ brief: "", busy: false, error: "" })}>Generate your first persona</Button>}>
          Create one by hand or describe an audience and let Gemini draft it.
        </EmptyState>
      ) : (
        <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {personas.map((p) => {
            const on = p.id !== undefined && selected.includes(p.id);
            const blocked = !on && atLimit;
            return (
              <li key={p.id} className={`flex flex-col rounded border-2 bg-white p-4 font-sans ${on ? "border-accent" : "border-rule"}`}>
                <div className="flex items-start justify-between gap-2">
                  <h3 className="font-headline text-lg leading-snug text-ink">{p.name}</h3>
                  <button type="button" aria-pressed={on} disabled={blocked} onClick={() => p.id !== undefined && toggle(p.id)}
                    aria-label={`${on ? "Deselect" : "Select"} ${p.name} for evaluation`} title={blocked ? `Maximum of ${MAX_PERSONAS} personas` : undefined}
                    className={`shrink-0 rounded border px-2.5 py-1 text-meta font-semibold disabled:cursor-not-allowed disabled:opacity-50 ${on ? "border-accent bg-accent text-white" : "border-ink text-ink hover:bg-wash"}`}>
                    {on ? "✓ Selected" : "Select"}
                  </button>
                </div>
                <div className="mt-1"><Badge>Synthetic persona</Badge></div>
                <p className="mt-3 text-small text-body">{p.demographics || <span className="text-muted">No demographics added.</span>}</p>
                <dl className="mt-3 space-y-2 text-small">
                  {(["interests", "personality"] as const).map((k) => tags(p[k]).length > 0 && (
                    <div key={k}>
                      <dt className="text-meta font-semibold uppercase tracking-wide text-muted">{LABEL[k]}</dt>
                      <dd className="mt-1 flex flex-wrap gap-1">{tags(p[k]).map((t) => <span key={t} className="rounded-full border border-rule px-2 py-0.5 text-meta text-body">{t}</span>)}</dd>
                    </div>
                  ))}
                  {p.motivations && <div><dt className="text-meta font-semibold uppercase tracking-wide text-muted">Motivations</dt><dd className="line-clamp-2 text-body">{p.motivations}</dd></div>}
                </dl>
                <div className="mt-auto flex gap-1 pt-4">
                  <Button size="sm" variant="ghost" onClick={() => setEditor({ persona: p, mode: "view" })} aria-label={`View ${p.name}`}>View</Button>
                  <Button size="sm" variant="ghost" onClick={() => { setFormError(""); setEditor({ persona: p, mode: "edit" }); }} aria-label={`Edit ${p.name}`}>Edit</Button>
                  <Button size="sm" variant="ghost" className="text-danger" onClick={() => setToDelete(p)} aria-label={`Delete ${p.name}`}>Delete</Button>
                </div>
              </li>
            );
          })}
        </ul>
      )}

      <Modal open={!!gen} title="Generate a persona with AI" onClose={() => !gen?.busy && setGen(null)}
        footer={<><Button variant="secondary" disabled={gen?.busy ?? false} onClick={() => setGen(null)}>Cancel</Button><Button loading={gen?.busy ?? false} onClick={() => void generate()}>Generate draft</Button></>}>
        <TextAreaField label="Short brief (optional)" rows={4} maxLength={300} value={gen?.brief ?? ""} onChange={(e) => gen && setGen({ ...gen, brief: e.target.value })}
          hint="e.g. “Budget-conscious student who commutes by bus”. The draft is not saved until you review and save it." />
        {gen?.error && <p role="alert" className="mt-3 rounded bg-danger-bg p-2 text-danger">{gen.error}</p>}
      </Modal>

      <Modal open={!!editor} size="md" onClose={() => !saving && setEditor(null)}
        title={editor?.mode === "view" ? editor.persona.name : editor?.persona.id ? "Edit persona" : editor?.draft ? "Review AI-generated persona" : "New persona"}
        footer={editor?.mode === "view"
          ? <><Button variant="secondary" onClick={() => setEditor(null)}>Close</Button><Button onClick={() => setEditor({ persona: editor.persona, mode: "edit" })}>Edit</Button></>
          : <><Button variant="secondary" disabled={saving} onClick={() => setEditor(null)}>Cancel</Button><Button loading={saving} onClick={() => editor && void save(editor.persona)}>Save persona</Button></>}>
        {editor?.mode === "view" ? (
          <dl className="space-y-3">
            <Badge>Synthetic persona, not a real user</Badge>
            {PERSONA_FIELDS.map((k) => <div key={k}><dt className="text-meta font-semibold uppercase tracking-wide text-muted">{LABEL[k]}</dt><dd className="text-body">{editor.persona[k] || "—"}</dd></div>)}
          </dl>
        ) : editor && (
          <div className="space-y-3">
            {editor.draft && !editor.persona.id && <p className="rounded bg-warn-bg p-2 text-warn">AI draft. Review and edit it, then save to add it to your library.</p>}
            <TextField label="Name" value={editor.persona.name} maxLength={80} onChange={(e) => setEditor({ ...editor, persona: { ...editor.persona, name: e.target.value } })} />
            {PERSONA_FIELDS.map((k) => (
              <TextAreaField key={k} label={LABEL[k]} rows={2} value={editor.persona[k]} onChange={(e) => setEditor({ ...editor, persona: { ...editor.persona, [k]: e.target.value } })}
                hint={k === "interests" || k === "personality" ? "Separate items with commas to show them as tags." : undefined} />
            ))}
            {formError && <p role="alert" className="rounded bg-danger-bg p-2 text-danger">{formError}</p>}
          </div>
        )}
      </Modal>

      <ConfirmDialog open={!!toDelete} title="Delete persona?" busy={deleting} danger confirmLabel="Delete" onCancel={() => setToDelete(null)} onConfirm={() => void remove()}
        message={<>Delete <b>{toDelete?.name}</b>? Past reports keep their copy of this persona.</>} />
    </section>
  );
}
