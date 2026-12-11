/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  darkMode: "class",
  theme: {
    extend: {
      fontFamily: { sans: ["Inter", "system-ui", "sans-serif"], display: ["Cormorant Garamond", "Georgia", "serif"], mono: ["JetBrains Mono", "ui-monospace", "monospace"] },
      colors: {
        // Theme-aware palettes (see :root / .dark in src/index.css)
        brand: Object.fromEntries([50, 100, 200, 400, 500, 600, 700, 900].map((k) => [k, `rgb(var(--brand-${k}) / <alpha-value>)`])),
        slate: Object.fromEntries([50, 100, 200, 300, 400, 500, 600, 700, 800, 900].map((k) => [k, `rgb(var(--slate-${k}) / <alpha-value>)`])),
        side: "rgb(var(--side) / <alpha-value>)",
        "side-fg": "rgb(var(--side-fg) / <alpha-value>)",
        "on-brand": "rgb(var(--on-brand) / <alpha-value>)",
        ink: Object.fromEntries([950, 900, 800].map((k) => [k, `rgb(var(--ink-${k}) / <alpha-value>)`])),
        chart: Object.fromEntries([1, 2, 3, 4, 5, 6, 7, 8, "pos", "neg", "warn"].map((k) => [k, `rgb(var(--chart-${k}) / <alpha-value>)`])),
      },
      boxShadow: { card: "0 1px 2px rgba(38,31,22,.05)", pop: "0 2px 10px rgba(38,31,22,.08)" },
      keyframes: { fadeUp: { "0%": { opacity: 0, transform: "translateY(6px)" }, "100%": { opacity: 1, transform: "none" } },
                   pulseDot: { "0%,100%": { opacity: 1 }, "50%": { opacity: .35 } } },
      animation: { fadeUp: "fadeUp .3s ease-out both", pulseDot: "pulseDot 1.2s ease-in-out infinite" },
    },
  },
  plugins: [],
};
