/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        page: '#111214',
        card: '#16171A',
        border: '#26272B',
        input: '#212226',
        accent: '#E87A33',
        'accent-hover': '#F08844',
        profit: '#5CC98A',
        loss: '#E05260',
        'txt-primary': '#ECEDEF',
        'txt-muted': '#8B8D96',
      },
      fontFamily: {
        sans: ['Manrope', 'system-ui', 'sans-serif'],
        mono: ['JetBrains Mono', 'ui-monospace', 'monospace'],
      },
    },
  },
  plugins: [],
}
