/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        canvas: '#eef4ff',
        surface: '#ffffff',
        subtle: '#f5f8ff',
        'border-light': '#dbe6ff',
        'ink-primary': '#131d36',
        'ink-secondary': '#425273',
        'ink-muted': '#6d7e9e',
        brand: {
          DEFAULT: '#3b82f6',
          hover: '#2563eb',
          soft: '#e8f1ff',
        },
        neon: {
          cyan: '#06b6d4',
          violet: '#8b5cf6',
          mint: '#10b981',
          amber: '#f59e0b',
          pink: '#ec4899',
        },
      },
      boxShadow: {
        cartoon: '0 4px 0 0 rgba(19, 29, 54, 0.12), 0 10px 24px -6px rgba(59, 130, 246, 0.16)',
        'neon-blue': '0 0 0 1px rgba(56, 189, 248, 0.35), 0 8px 24px rgba(59, 130, 246, 0.28)',
        'neon-violet': '0 0 0 1px rgba(167, 139, 250, 0.4), 0 8px 24px rgba(139, 92, 246, 0.25)',
      },
    },
  },
  plugins: [],
};
