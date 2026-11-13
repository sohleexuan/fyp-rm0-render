import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  cacheDir: process.env.REPLAY_WEB_CACHE_DIR ?? 'C:/Users/Admin/AppData/Local/fyp-replay-envs/web-vitest-cache',
  test: { environment: 'jsdom', setupFiles: ['./src/test/setup.ts'], include: ['src/test/**/*.test.tsx'], restoreMocks: true },
});
