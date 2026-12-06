import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AdPerformancePage from "@/pages/admin/AdPerformancePage";
import { ToastProvider } from "@/context/ToastContext";
import { adminApi } from "@/api/services";

vi.mock("@/api/services", () => ({
  adminApi: {
    adPerformance: vi.fn(),
    updateAdPerformancePolicy: vi.fn(),
    evaluateAdPerformance: vi.fn(),
    overrideAdPerformance: vi.fn(),
  },
}));

const policy = {
  min_impressions: 20,
  ctr_threshold: 0.05,
  confidence_level: 0.95,
  evaluation_window_days: 30,
  exclusion_evaluations: 2,
  recovery_evaluations: 2,
  exclusion_cooldown_hours: 24,
};
const row = {
  ad_id: 7,
  title: "Low-performing creative",
  category: "tech",
  placement: "banner" as const,
  status: "temporarily_excluded" as const,
  evaluated_at: "2026-01-01T00:00:00Z",
  window_start: "2025-12-01T00:00:00Z",
  window_end: "2026-01-01T00:00:00Z",
  impressions: 100,
  clicks: 1,
  ctr: 0.01,
  ctr_lower: 0,
  ctr_upper: 0.03,
  min_impressions: 20,
  ctr_threshold: 0.05,
  confidence_level: 0.95,
  underperformance_streak: 2,
  recovery_streak: 0,
  exclusion_reason: "Confidence upper bound is below threshold",
  alternative_candidate_ids: [8, 9],
  alternative_delivered: true,
  manual_override: null,
  effective_excluded: true,
};

describe("AdPerformancePage", () => {
  beforeEach(() => {
    vi.mocked(adminApi.adPerformance).mockResolvedValue({ policy, advertisements: [row] });
    vi.mocked(adminApi.updateAdPerformancePolicy).mockResolvedValue({ policy });
    vi.mocked(adminApi.evaluateAdPerformance).mockResolvedValue({ evaluations: [row] });
    vi.mocked(adminApi.overrideAdPerformance).mockResolvedValue({ ...row, manual_override: "include", effective_excluded: false, status: "performing_adequately" });
  });

  it("shows evidence, policy controls, and evaluates performance", async () => {
    const user = userEvent.setup();
    render(<MemoryRouter><ToastProvider><AdPerformancePage /></ToastProvider></MemoryRouter>);
    expect(await screen.findByText("Low-performing creative")).toBeInTheDocument();
    expect(screen.getByText("Temporarily excluded")).toBeInTheDocument();
    expect(screen.getByText("2 candidate(s)")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Evaluate performance" }));
    await waitFor(() => expect(adminApi.evaluateAdPerformance).toHaveBeenCalled());
  });

  it("supports an administrator include override", async () => {
    const user = userEvent.setup();
    render(<MemoryRouter><ToastProvider><AdPerformancePage /></ToastProvider></MemoryRouter>);
    await screen.findByText("Low-performing creative");
    await user.click(screen.getByRole("button", { name: "Include" }));
    await waitFor(() => expect(adminApi.overrideAdPerformance).toHaveBeenCalledWith(7, "include"));
  });
});
