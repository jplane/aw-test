import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

export default defineConfig({
  plugins: [react()],
  build: { rollupOptions: { output: { manualChunks: { msal: ['@azure/msal-browser'] } } } },
  test: {
    environment: 'jsdom',
    setupFiles: './src/test-setup.ts',
    coverage: {
      provider: 'v8',
      include: ['src/**'],
      // main.tsx only bootstraps MSAL and renders the app.
      exclude: ['src/**/*.test.tsx', 'src/test-setup.ts', 'src/main.tsx'],
      thresholds: { lines: 75, statements: 75, branches: 65, functions: 55 },
    },
  },
});
