import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { ThemeToggle } from "@/components/ui/ThemeToggle";
import { THEME_KEY, applyTheme, readTheme } from "@/lib/theme";

beforeEach(() => { localStorage.clear(); document.documentElement.removeAttribute("data-theme"); });

describe("theme", () => {
  it("prefers a saved choice over the OS setting", () => {
    localStorage.setItem(THEME_KEY, "dark");
    expect(readTheme()).toBe("dark");
  });
  it("toggle switches the html attribute and persists the choice", async () => {
    applyTheme("light");
    render(<ThemeToggle />);
    const btn = screen.getByRole("button", { name: "Dark theme" });
    expect(btn).toHaveAttribute("aria-pressed", "false");
    await userEvent.click(btn);
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
    expect(localStorage.getItem(THEME_KEY)).toBe("dark");
    expect(btn).toHaveAttribute("aria-pressed", "true");
  });
});
