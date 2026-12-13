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
      colors: {
        ink: {
          950: '#07070C',
          900: '#0B0B12',
          850: '#101019',
          800: '#151521',
          700: '#1F1F2E',
          600: '#2B2B3D',
          500: '#4A4A63',
          400: '#71718C',
          300: '#9C9CB4',
          200: '#C8C8D8',
          100: '#ECECF4',
        },
        brand: {
          DEFAULT: '#6C63FF',
          soft: '#8B84FF',
          cyan: '#33D1FF',
        },
        ok: '#22C55E',
        warn: '#F5A524',
        bad: '#F05252',
      },
      backgroundImage: {
        'brand-gradient': 'linear-gradient(135deg, #6C63FF 0%, #33D1FF 100%)',
      },
      keyframes: {
        'fade-up': { from: { opacity: '0', transform: 'translateY(8px)' }, to: { opacity: '1', transform: 'none' } },
      },
      animation: {
        'fade-up': 'fade-up 0.35s cubic-bezier(0.16,1,0.3,1) both',
      },
    },
  },
  plugins: [],
}
