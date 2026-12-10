import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ImproveModal } from "../ImproveModal";

const original = { title: "Old headline", content: "Old copy", call_to_action: "Buy" };
const suggestion = { title: "New headline", content: "Old copy", call_to_action: "Shop now", rationale: "Clearer benefit." };

describe("ImproveModal", () => {
  it("shows both versions side by side, flags changes and applies only on explicit click", async () => {
    const onApply = vi.fn(), onCancel = vi.fn();
    render(<ImproveModal open original={original} suggestion={suggestion} feedback={["Vague"]} saving={false} error="" onApply={onApply} onCancel={onCancel} />);
    expect(screen.getByRole("dialog", { name: /review ai-suggested/i })).toBeInTheDocument();
    expect(screen.getAllByText("Original").length).toBe(3);
    expect(screen.getAllByText("AI-improved").length).toBe(3);
    expect(screen.getByText("Clearer benefit.")).toBeInTheDocument();
    expect(onApply).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Apply Improvements" }));
    expect(onApply).toHaveBeenCalledWith(suggestion);
  });
  it("cancel never applies", async () => {
    const onApply = vi.fn(), onCancel = vi.fn();
    render(<ImproveModal open original={original} suggestion={suggestion} feedback={[]} saving={false} error="" onApply={onApply} onCancel={onCancel} />);
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onCancel).toHaveBeenCalled(); expect(onApply).not.toHaveBeenCalled();
  });
  it("blocks apply for a CTA over 60 characters", () => {
    render(<ImproveModal open original={original} suggestion={{ ...suggestion, call_to_action: "x".repeat(61) }} feedback={[]} saving={false} error="" onApply={vi.fn()} onCancel={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Apply Improvements" })).toBeDisabled();
  });
});
