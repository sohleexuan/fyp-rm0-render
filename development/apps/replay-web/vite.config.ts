import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { fileURLToPath } from 'node:url';

const replayApiProxyTarget = process.env.REPLAY_API_PROXY_TARGET ?? 'http://127.0.0.1:8000';
const developmentTarget=process.env.FYP_DEVELOPMENT_PROXY_TARGET;
if(developmentTarget && developmentTarget!=='http://127.0.0.1:8004') throw new Error('Development proxy must use the dedicated loopback port 8004.');
if (!['http://127.0.0.1:8000', 'http://127.0.0.1:8001', 'http://127.0.0.1:8002'].includes(replayApiProxyTarget)) {
  throw new Error('REPLAY_API_PROXY_TARGET must select the dedicated loopback API on port 8000, 8001 or 8002.');
}

export default defineConfig({
  plugins: [react()],
  cacheDir: process.env.REPLAY_WEB_CACHE_DIR ?? 'C:/Users/Admin/AppData/Local/fyp-replay-envs/web-vite-cache',
  server: {
    host: '127.0.0.1', port: 5173, strictPort: true,
    fs: { strict: true, allow: [fileURLToPath(new URL('.', import.meta.url))] },
    proxy: {
      ...(developmentTarget?{'/api/v1':{target:developmentTarget,changeOrigin:false}}:{}),
      '/api/v1/auth': { target: 'http://127.0.0.1:8003', changeOrigin: false },
      '/api/v1/admin': { target: 'http://127.0.0.1:8003', changeOrigin: false },
      '/api/v1/upcoming-fixtures': { target: 'http://127.0.0.1:8002', changeOrigin: false },
      '/api': { target: replayApiProxyTarget, changeOrigin: false },
    },
  },
});
