/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ['./index.html', './src/**/*.{vue,js,ts,jsx,tsx}'],
  darkMode: 'class',
  theme: {
    extend: {
      colors: {
        primary: {
          50: '#eef0fe',
          100: '#e0e3fd',
          200: '#c6c9fb',
          300: '#a3a6f6',
          400: '#7d81ef',
          500: '#5b5bd6',
          600: '#4a4ac2',
          700: '#3b3ba0',
          800: '#32327e',
          900: '#2d2d66',
          950: '#1b1b3d'
        }
      },
      fontFamily: {
        sans: ['Inter Variable', 'Inter', 'system-ui', 'sans-serif'],
        mono: ['ui-monospace', 'SFMono-Regular', 'Menlo', 'monospace']
      }
    }
  },
  plugins: []
}
