import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ExperimentsPage from "@/pages/admin/ExperimentsPage";
import RecommendationAnalyticsPage from "@/pages/admin/RecommendationAnalyticsPage";
import { ToastProvider } from "@/context/ToastContext";
import { adminApi } from "@/api/services";
import type { ReactNode } from "react";

vi.mock("@/api/services", () => ({
  adminApi: {
    experiments: vi.fn(),
    createExperiment: vi.fn(),
    updateExperimentStatus: vi.fn(),
    recommendationEvaluation: vi.fn(),
  },
}));

const experiment = {
  experiment_id: "homepage-models",
  name: "Homepage models",
  status: "active" as const,
  assignment_scope: "actor" as const,
  start_date: null,
  end_date: null,
  variants: [
    { variant_id: "control", allocation: 50, model_name: "thompson_sampling" as const, model_version: "1", configuration: {} },
    { variant_id: "treatment", allocation: 50, model_name: "epsilon_greedy" as const, model_version: "1", configuration: { epsilon: 0.1 } },
  ],
};

function mount(element: ReactNode) {
  return render(<MemoryRouter><ToastProvider>{element}</ToastProvider></MemoryRouter>);
}

describe("ExperimentsPage", () => {
  beforeEach(() => {
    vi.mocked(adminApi.experiments).mockResolvedValue([experiment]);
    vi.mocked(adminApi.createExperiment).mockResolvedValue(experiment);
    vi.mocked(adminApi.updateExperimentStatus).mockResolvedValue({ ...experiment, status: "paused" });
  });

  it("lists variants and validates allocation totals before creating", async () => {
    const user = userEvent.setup();
    mount(<ExperimentsPage />);
    expect(await screen.findByRole("heading", { name: "Recommendation experiments" })).toBeInTheDocument();
    expect(screen.getByText("Homepage models")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "New experiment" }));
    await user.clear(screen.getByLabelText("Experiment ID"));
    await user.type(screen.getByLabelText("Experiment ID"), "new-models");
    await user.clear(screen.getByLabelText("Name"));
    await user.type(screen.getByLabelText("Name"), "New models");
    const allocations = screen.getAllByLabelText("Allocation %");
    await user.clear(allocations[0]!);
    await user.type(allocations[0]!, "40");
    await user.click(screen.getByRole("button", { name: "Create experiment" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("total 100%");
    expect(adminApi.createExperiment).not.toHaveBeenCalled();
  });

  it("confirms lifecycle actions and calls the real status API", async () => {
    const user = userEvent.setup();
    mount(<ExperimentsPage />);
    await screen.findByText("Homepage models");
    await user.click(screen.getByRole("button", { name: "Pause" }));
    expect(screen.getByRole("dialog", { name: /pause this experiment/i })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Pause experiment" }));
    await waitFor(() => expect(adminApi.updateExperimentStatus).toHaveBeenCalledWith("homepage-models", "paused"));
  });

  it("offers contextual model variants and their configuration controls", async () => {
    const user = userEvent.setup();
    mount(<ExperimentsPage />);
    await user.click(await screen.findByRole("button", { name: "New experiment" }));
    await user.selectOptions(screen.getAllByLabelText("Model")[1]!, "linucb");
    expect(screen.getByLabelText("α")).toBeInTheDocument();
    expect(screen.getByLabelText("λ")).toBeInTheDocument();
    await user.selectOptions(screen.getAllByLabelText("Model")[1]!, "contextual_thompson_sampling");
    expect(screen.getByLabelText("Noise")).toBeInTheDocument();
  });
});

describe("RecommendationAnalyticsPage", () => {
  beforeEach(() => {
    vi.mocked(adminApi.recommendationEvaluation).mockResolvedValue({
      metric_population: "attributed",
      date_filter: { start_date: null, end_date: null, timestamp_basis: "event timestamps" },
      model_version: [{ model_name: "thompson_sampling", model_version: "1", impressions: 10, clicks: 2, ctr: 20, ctr_confidence_interval_95: [5, 50], metric_population: "attributed" }],
      experiment: [{ experiment_id: "homepage-models", experiment_variant: "control", impressions: 10, clicks: 2, ctr: 20, ctr_confidence_interval_95: [5, 50], metric_population: "attributed", unique_authenticated_users: 4, unique_anonymous_sessions: 2, unique_ads: 3, candidate_coverage: 0.5, recommendation_diversity: 0.3 }],
      placement: [], actor_type: [], campaign: [], daily: [{ date: "2026-01-01", impressions: 10, clicks: 2, ctr: 20, metric_population: "attributed" }],
    });
  });

  it("renders comparisons, confidence intervals, coverage, and filters", async () => {
    const user = userEvent.setup();
    mount(<RecommendationAnalyticsPage />);
    expect((await screen.findAllByText("control")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("5.00%–50.00%").length).toBeGreaterThan(0);
    expect(screen.getByText("50.0%")).toBeInTheDocument();
    await user.type(screen.getByLabelText("From"), "2026-01-01");
    await user.type(screen.getByLabelText("To"), "2026-01-31");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));
    await waitFor(() => expect(adminApi.recommendationEvaluation).toHaveBeenLastCalledWith({ start_date: "2026-01-01", end_date: "2026-01-31" }, expect.anything()));
  });

  it("shows API errors with retry", async () => {
    vi.mocked(adminApi.recommendationEvaluation).mockRejectedValueOnce(new Error("Evaluation unavailable"));
    mount(<RecommendationAnalyticsPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Evaluation unavailable");
  });
});
