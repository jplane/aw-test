import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

export default defineConfig({
  plugins: [react()],
  build: { rollupOptions: { output: { manualChunks: { msal: ['@azure/msal-browser'] } } } },
  test: { environment: 'jsdom', setupFiles: './src/test-setup.ts' },
});
