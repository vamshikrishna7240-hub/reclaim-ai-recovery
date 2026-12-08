window.tailwind = window.tailwind || {};
window.tailwind.config = {
  darkMode: 'class',
  theme: {
    extend: {
      fontFamily: {
        sans: ['Inter', '-apple-system', 'BlinkMacSystemFont', 'sans-serif'],
        mono: ['JetBrains Mono', 'ui-monospace', 'SFMono-Regular', 'monospace'],
      },
      colors: {
        canvas: '#09090B',
        surface: '#141416',
        elevated: '#18181B',
        borderSubtle: '#27272A',
        textPrimary: '#FAFAFA',
        textSecondary: '#A1A1AA',
        textMuted: '#94949E',
      },
    },
  },
};
