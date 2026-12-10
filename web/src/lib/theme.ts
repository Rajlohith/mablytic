import { useSyncExternalStore } from "react";

export type Theme = "light" | "dark";
export const THEME_KEY = "mablytic-theme";

const listeners = new Set<() => void>();

/** Saved explicit choice, else the operating-system preference. Storage may be unavailable. */
export function readTheme(): Theme {
  try {
    const saved = window.localStorage.getItem(THEME_KEY);
    if (saved === "light" || saved === "dark") return saved;
  } catch { /* private mode or blocked storage */ }
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function applyTheme(theme: Theme): void {
  document.documentElement.setAttribute("data-theme", theme);
  document.documentElement.style.colorScheme = theme;
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", theme === "dark" ? "#121418" : "#ffffff");
}

const current = (): Theme => (document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light");

export function setTheme(theme: Theme): void {
  try { window.localStorage.setItem(THEME_KEY, theme); } catch { /* keep the in-memory choice */ }
  applyTheme(theme);
  listeners.forEach((l) => l());
}

/** Active theme and a toggle. Needs no provider; the <html data-theme> attribute is the single source. */
export function useTheme() {
  const theme = useSyncExternalStore(
    (cb) => { listeners.add(cb); return () => { listeners.delete(cb); }; },
    current,
    () => "light" as Theme,
  );
  return { theme, setTheme, toggle: () => setTheme(theme === "dark" ? "light" : "dark") };
}
