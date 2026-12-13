/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      fontFamily: {
        display: ['Syne', 'system-ui', 'sans-serif'],
        body: ['"DM Sans"', 'system-ui', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'ui-monospace', 'monospace'],
      },
      // Every color is a CSS variable (see index.css) so the palette follows the
      // system light/dark setting. "ink" runs from page background (950) to primary text (100).
      colors: {
        ink: Object.fromEntries(
          [950, 900, 850, 800, 700, 600, 500, 400, 300, 200, 100].map((s) => [s, `rgb(var(--ink-${s}) / <alpha-value>)`]),
        ),
        brand: {
          DEFAULT: 'rgb(var(--brand) / <alpha-value>)',
          soft: 'rgb(var(--brand-text) / <alpha-value>)',
          cyan: 'rgb(var(--signal) / <alpha-value>)',
        },
        ok: 'rgb(var(--ok) / <alpha-value>)',
        warn: 'rgb(var(--warn) / <alpha-value>)',
        bad: 'rgb(var(--bad) / <alpha-value>)',
      },
      backgroundImage: {
        'brand-gradient': 'linear-gradient(135deg, rgb(var(--brand)) 0%, rgb(var(--signal)) 100%)',
      },
      keyframes: {
        'fade-up': { from: { opacity: '0', transform: 'translateY(8px)' }, to: { opacity: '1', transform: 'none' } },
        // The logo's "calling out" arcs, lit one after the other.
        signal: { '0%, 100%': { opacity: '0.25' }, '40%': { opacity: '1' } },
      },
      animation: {
        'fade-up': 'fade-up 0.35s cubic-bezier(0.16,1,0.3,1) both',
        signal: 'signal 1.4s ease-in-out infinite',
      },
    },
  },
  plugins: [],
}
