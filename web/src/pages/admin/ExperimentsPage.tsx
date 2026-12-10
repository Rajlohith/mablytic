import { useMemo, useState, type FormEvent } from "react";
import { adminApi } from "@/api/services";
import { Card, PageHeader, StatusBadge, TableShell, td, th } from "@/components/admin/AdminUI";
import { Button } from "@/components/ui/Button";
import { EmptyState, ErrorState, LoadingBlock } from "@/components/ui/feedback";
import { SelectField, TextField } from "@/components/ui/fields";
import { ConfirmDialog } from "@/components/ui/Modal";
import { useToast } from "@/context/ToastContext";
import { useAsync } from "@/hooks/useAsync";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { localToIso } from "@/lib/format";
import type { Experiment, ExperimentAssignmentScope, ExperimentInput, ExperimentStatus, ExperimentVariantInput, RecommendationModel } from "@/types";

type VariantForm = ExperimentVariantInput;
interface FormState {
  experiment_id: string;
  name: string;
  status: ExperimentStatus;
  assignment_scope: ExperimentAssignmentScope;
  start_date: string;
  end_date: string;
  variants: VariantForm[];
}

const EMPTY: FormState = {
  experiment_id: "",
  name: "",
  status: "scheduled",
  assignment_scope: "actor",
  start_date: "",
  end_date: "",
  variants: [
    { variant_id: "control", allocation: 50, model_name: "thompson_sampling", model_version: "1", configuration: {} },
    { variant_id: "treatment", allocation: 50, model_name: "epsilon_greedy", model_version: "1", configuration: { epsilon: 0.1 } },
  ],
};

const modelLabels: Record<RecommendationModel, string> = {
  thompson_sampling: "Thompson Sampling",
  epsilon_greedy: "Epsilon-Greedy",
  ucb: "UCB",
  linucb: "LinUCB",
  contextual_thompson_sampling: "Contextual Thompson Sampling",
};

function allocationSum(variants: VariantForm[]) {
  return variants.reduce((total, variant) => total + (Number(variant.allocation) || 0), 0);
}

export default function ExperimentsPage() {
  useDocumentTitle("Recommendation experiments");
  const toast = useToast();
  const { data, error, loading, reload } = useAsync((signal) => adminApi.experiments(signal), []);
  const [selected, setSelected] = useState<Experiment | null>(null);
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState<FormState>(EMPTY);
  const [formError, setFormError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [pendingStatus, setPendingStatus] = useState<{ experiment: Experiment; status: ExperimentStatus } | null>(null);

  const totalAllocation = useMemo(() => allocationSum(form.variants), [form.variants]);
  const openCreate = () => {
    setForm(EMPTY);
    setFormError(null);
    setSelected(null);
    setCreating(true);
  };

  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (!form.experiment_id.trim() || !form.name.trim()) return setFormError("Enter an experiment ID and name.");
    if (form.variants.length < 2) return setFormError("Add a control and at least one treatment variant.");
    if (Math.abs(totalAllocation - 100) > 0.01) return setFormError("Variant allocations must total 100%.");
    if (form.start_date && form.end_date && new Date(form.end_date) < new Date(form.start_date)) return setFormError("The end date must be after the start date.");
    if (form.variants.some((variant) => !variant.variant_id.trim() || !variant.model_version.trim())) return setFormError("Every variant needs an ID and model version.");
    const ids = new Set(form.variants.map((variant) => variant.variant_id.trim()));
    if (ids.size !== form.variants.length) return setFormError("Variant IDs must be unique.");
    setFormError(null);
    const input: ExperimentInput = {
      experiment_id: form.experiment_id.trim(),
      name: form.name.trim(),
      status: form.status,
      assignment_scope: form.assignment_scope,
      start_date: localToIso(form.start_date),
      end_date: localToIso(form.end_date),
      variants: form.variants.map((variant) => ({
        ...variant,
        variant_id: variant.variant_id.trim(),
        allocation: Number(variant.allocation),
        configuration: variant.model_name === "epsilon_greedy"
          ? { epsilon: Number(variant.configuration.epsilon ?? 0.1) }
          : variant.model_name === "linucb"
            ? { alpha: Number(variant.configuration.alpha ?? 1), regularization: Number(variant.configuration.regularization ?? 1) }
            : variant.model_name === "contextual_thompson_sampling"
              ? { posterior_noise: Number(variant.configuration.posterior_noise ?? 1), regularization: Number(variant.configuration.regularization ?? 1) }
              : {},
      })),
    };
    setBusy(true);
    try {
      await adminApi.createExperiment(input);
      toast.success("Experiment created.");
      setCreating(false);
      reload();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Couldn’t create the experiment.");
    } finally {
      setBusy(false);
    }
  };

  const changeStatus = async () => {
    if (!pendingStatus) return;
    setBusy(true);
    try {
      await adminApi.updateExperimentStatus(pendingStatus.experiment.experiment_id, pendingStatus.status);
      toast.success(`Experiment ${pendingStatus.status}.`);
      setPendingStatus(null);
      setSelected(null);
      reload();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Couldn’t update the experiment.");
    } finally {
      setBusy(false);
    }
  };

  const updateVariant = (index: number, changes: Partial<VariantForm>) => {
    setForm((current) => ({ ...current, variants: current.variants.map((variant, i) => i === index ? { ...variant, ...changes } : variant) }));
  };

  return (
    <div>
      <PageHeader title="Recommendation experiments" description="Configure controlled model comparisons and review their attributed performance."
        actions={<Button onClick={openCreate}>New experiment</Button>} />
      {loading && <LoadingBlock label="Loading experiments" />}
      {error && <ErrorState message={error} onRetry={reload} />}
      {data && data.length === 0 && !creating && <EmptyState title="No experiments yet" action={<Button onClick={openCreate}>Create an experiment</Button>}>Start with a control and treatment allocation. Delivery remains on Thompson Sampling until an experiment is active.</EmptyState>}
      {data && data.length > 0 && (
        <TableShell caption="Recommendation experiments">
          <thead><tr><th className={th}>Experiment</th><th className={th}>Status</th><th className={th}>Scope</th><th className={th}>Variants</th><th className={th}>Schedule</th><th className={th}><span className="sr-only">Actions</span></th></tr></thead>
          <tbody>{data.map((experiment) => (
            <tr key={experiment.experiment_id}>
              <td className={`${td} font-semibold text-ink`}><button type="button" className="text-left underline" onClick={() => setSelected(experiment)}>{experiment.name}</button><div className="text-meta font-normal text-muted">{experiment.experiment_id}</div></td>
              <td className={td}><StatusBadge status={experiment.status} /></td>
              <td className={`${td} capitalize`}>{experiment.assignment_scope}</td>
              <td className={td}>{experiment.variants.length}</td>
              <td className={td}>{experiment.start_date || experiment.end_date ? `${experiment.start_date ? new Date(experiment.start_date).toLocaleDateString() : "Now"} – ${experiment.end_date ? new Date(experiment.end_date).toLocaleDateString() : "Open"}` : "Always on"}</td>
              <td className={td}><div className="flex flex-wrap gap-1"><Button size="sm" variant="secondary" onClick={() => setSelected(experiment)}>Details</Button>{experiment.status === "active" && <Button size="sm" variant="ghost" onClick={() => setPendingStatus({ experiment, status: "paused" })}>Pause</Button>}{(experiment.status === "scheduled" || experiment.status === "paused") && <Button size="sm" variant="ghost" onClick={() => setPendingStatus({ experiment, status: "active" })}>Activate</Button>}{experiment.status !== "completed" && <Button size="sm" variant="ghost" className="text-danger" onClick={() => setPendingStatus({ experiment, status: "completed" })}>Complete</Button>}</div></td>
            </tr>
          ))}</tbody>
        </TableShell>
      )}

      {selected && <Card title={selected.name} action={<Button size="sm" variant="ghost" onClick={() => setSelected(null)}>Close</Button>}>
        <div className="grid gap-4 sm:grid-cols-3 font-sans text-small"><div><span className="text-muted">Status</span><div className="mt-1"><StatusBadge status={selected.status} /></div></div><div><span className="text-muted">Assignment scope</span><p className="mt-1 capitalize text-ink">{selected.assignment_scope}</p></div><div><span className="text-muted">Schedule</span><p className="mt-1 text-ink">{selected.start_date ? new Date(selected.start_date).toLocaleString() : "Immediate"} → {selected.end_date ? new Date(selected.end_date).toLocaleString() : "Open-ended"}</p></div></div>
        <div className="mt-5 grid gap-3 md:grid-cols-2">{selected.variants.map((variant) => <div key={variant.variant_id} className="rounded border border-rule p-3 font-sans text-small"><div className="flex items-center justify-between"><strong>{variant.variant_id}</strong><span>{variant.allocation}%</span></div><p className="mt-1 text-muted">{modelLabels[variant.model_name]} · version {variant.model_version}</p>{variant.model_name === "epsilon_greedy" && <p className="mt-1 text-meta text-muted">ε {String(variant.configuration?.epsilon ?? 0.1)}</p>}</div>)}</div>
      </Card>}

      {creating && <Card title="Create experiment" action={<Button size="sm" variant="ghost" onClick={() => setCreating(false)}>Close</Button>}>
        <form onSubmit={(event) => void save(event)} noValidate className="space-y-5">
          {formError && <p role="alert" className="rounded border border-danger bg-danger-bg p-3 font-sans text-small text-danger">{formError}</p>}
          <div className="grid gap-3 md:grid-cols-2"><TextField label="Experiment ID" value={form.experiment_id} onChange={(e) => setForm({ ...form, experiment_id: e.target.value })} hint="Stable internal key; it cannot be changed after creation." /><TextField label="Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></div>
          <div className="grid gap-3 md:grid-cols-3"><SelectField label="Initial status" value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value as ExperimentStatus })}>{["scheduled", "active", "paused"].map((status) => <option key={status}>{status}</option>)}</SelectField><SelectField label="Assignment scope" value={form.assignment_scope} onChange={(e) => setForm({ ...form, assignment_scope: e.target.value as ExperimentAssignmentScope })}><option value="actor">User / anonymous session</option><option value="placement">User / session + placement</option></SelectField><div className="font-sans text-small"><span className="mb-1 block font-semibold text-ink">Allocation total</span><span className={Math.abs(totalAllocation - 100) < 0.01 ? "text-ok" : "text-danger"}>{totalAllocation.toFixed(1)}% / 100%</span></div></div>
          <div className="grid gap-3 md:grid-cols-2"><TextField label="Starts" type="datetime-local" value={form.start_date} onChange={(e) => setForm({ ...form, start_date: e.target.value })} /><TextField label="Ends" type="datetime-local" value={form.end_date} onChange={(e) => setForm({ ...form, end_date: e.target.value })} /></div>
          <div className="space-y-3"><div><h3 className="font-sans font-bold text-ink">Variants</h3><p className="font-sans text-meta text-muted">Allocations must total 100%. Contextual models use deterministic versioned features and persistent per-ad sufficient statistics.</p></div>{form.variants.map((variant, index) => <div key={index} className="grid gap-3 rounded border border-rule p-3 md:grid-cols-[1fr_1fr_1.5fr_1fr_1fr]"><TextField label="Variant ID" value={variant.variant_id} onChange={(e) => updateVariant(index, { variant_id: e.target.value })} /><TextField label="Allocation %" type="number" min="0" max="100" step="0.1" value={String(variant.allocation)} onChange={(e) => updateVariant(index, { allocation: Number(e.target.value) })} /><SelectField label="Model" value={variant.model_name} onChange={(e) => updateVariant(index, { model_name: e.target.value as RecommendationModel })}>{Object.entries(modelLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</SelectField><TextField label="Version" value={variant.model_version} onChange={(e) => updateVariant(index, { model_version: e.target.value })} />{variant.model_name === "epsilon_greedy" ? <TextField label="ε" type="number" min="0" max="1" step="0.01" value={String(variant.configuration.epsilon ?? 0.1)} onChange={(e) => updateVariant(index, { configuration: { epsilon: Number(e.target.value) } })} hint="0 = exploit, 1 = explore" /> : variant.model_name === "linucb" ? <><TextField label="α" type="number" min="0" step="0.1" value={String(variant.configuration.alpha ?? 1)} onChange={(e) => updateVariant(index, { configuration: { ...variant.configuration, alpha: Number(e.target.value) } })} /><TextField label="λ" type="number" min="0.0001" step="0.1" value={String(variant.configuration.regularization ?? 1)} onChange={(e) => updateVariant(index, { configuration: { ...variant.configuration, regularization: Number(e.target.value) } })} /></> : variant.model_name === "contextual_thompson_sampling" ? <><TextField label="Noise" type="number" min="0" step="0.1" value={String(variant.configuration.posterior_noise ?? 1)} onChange={(e) => updateVariant(index, { configuration: { ...variant.configuration, posterior_noise: Number(e.target.value) } })} /><TextField label="λ" type="number" min="0.0001" step="0.1" value={String(variant.configuration.regularization ?? 1)} onChange={(e) => updateVariant(index, { configuration: { ...variant.configuration, regularization: Number(e.target.value) } })} /></> : <div className="font-sans text-meta text-muted self-end pb-2">No extra parameters</div>}</div>)}</div>
          <div className="flex justify-end gap-2"><Button variant="secondary" onClick={() => setCreating(false)} disabled={busy}>Cancel</Button><Button type="submit" loading={busy}>Create experiment</Button></div>
        </form>
      </Card>}

      <ConfirmDialog open={pendingStatus !== null} title={`${pendingStatus?.status === "completed" ? "Complete" : pendingStatus?.status === "active" ? "Activate" : "Pause"} this experiment?`} confirmLabel={pendingStatus?.status === "completed" ? "Complete experiment" : pendingStatus?.status === "active" ? "Activate experiment" : "Pause experiment"} danger={pendingStatus?.status === "completed"} busy={busy} message="This changes the server-side assignment lifecycle. Existing decision and attribution records are preserved." onConfirm={() => void changeStatus()} onCancel={() => setPendingStatus(null)} />
    </div>
  );
}
