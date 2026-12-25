import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

/**
 * Test configuration. It is a separate file on purpose: Vitest prefers vitest.config.ts over vite.config.ts, so the
 * tests never load the dev/preview proxy settings and a PAI_BACKEND_URL meant for the dev server cannot break them.
 */
export default defineConfig({
  plugins: [react()],
  test: {
    environment: 'jsdom',
    environmentOptions: { jsdom: { url: 'http://localhost:3000/' } },
    setupFiles: ['./src/test/setup.ts'],
    // Only a test that hangs takes this long. Vitest's own 5 s is less than a busy machine may need to start a dev server.
    testTimeout: 60_000,
    // A worker that does not start within a minute is an error, and one for each processor was too many for a busy machine.
    maxWorkers: '50%',
    include: ['src/**/*.test.{ts,tsx}', 'tests/**/*.test.ts'],
    restoreMocks: true,
    unstubGlobals: true,
    unstubEnvs: true,
  },
});
