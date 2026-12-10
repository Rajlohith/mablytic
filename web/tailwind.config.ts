import type { Config } from "tailwindcss";

// Design tokens for the Mablytic editorial system. Colors are deliberately
// restrained: black ink on white, thin rules, one accent for links/focus.
export default {
  darkMode: ["selector", '[data-theme="dark"]'],
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      // Colours are CSS variables (see index.css) so light and dark share one set of tokens.
      colors: {
        ink: "rgb(var(--c-ink) / <alpha-value>)",
        body: "rgb(var(--c-body) / <alpha-value>)",
        muted: "rgb(var(--c-muted) / <alpha-value>)",
        rule: "rgb(var(--c-rule) / <alpha-value>)",
        paper: "rgb(var(--c-paper) / <alpha-value>)",
        white: "rgb(var(--c-surface) / <alpha-value>)", // raised surfaces: cards, inputs, modals
        wash: "rgb(var(--c-wash) / <alpha-value>)", // quiet background for ads and panels
        accent: "rgb(var(--c-accent) / <alpha-value>)",
        danger: "rgb(var(--c-danger) / <alpha-value>)",
        ok: "rgb(var(--c-ok) / <alpha-value>)",
        warn: "rgb(var(--c-warn) / <alpha-value>)",
        "danger-bg": "rgb(var(--c-danger-bg) / <alpha-value>)",
        "ok-bg": "rgb(var(--c-ok-bg) / <alpha-value>)",
        "warn-bg": "rgb(var(--c-warn-bg) / <alpha-value>)",
        "series-a": "rgb(var(--c-series-a) / <alpha-value>)",
        "series-b": "rgb(var(--c-series-b) / <alpha-value>)",
      },
      fontFamily: {
        headline: ['"Libre Caslon Text"', "Georgia", "Times New Roman", "serif"],
        serif: ['"Source Serif 4 Variable"', "Georgia", "Times New Roman", "serif"],
        sans: ['"Libre Franklin Variable"', "Helvetica Neue", "Arial", "sans-serif"],
      },
      fontSize: {
        // [size, lineHeight] — a deliberate scale instead of ad-hoc values
        meta: ["0.75rem", "1rem"],
        small: ["0.875rem", "1.25rem"],
        deck: ["1.0625rem", "1.55rem"],
        article: ["1.25rem", "2rem"],
      },
      maxWidth: { page: "1280px", reading: "680px" },
      screens: { xs: "480px" },
    },
  },
  plugins: [],
} satisfies Config;
