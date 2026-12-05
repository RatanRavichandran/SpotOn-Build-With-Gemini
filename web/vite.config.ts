import { defineConfig, loadEnv } from "vite";

// Dev only. With VITE_DEV_PROXY set (in .env.local) the dev server forwards /api and /ws to that backend and
// presents VITE_DEV_PROXY_ORIGIN as the origin, because the backend only accepts its own web app's origin.
// Point VITE_BACKEND_URL at this dev server (ws://localhost:5174). Calls made this way run on that backend.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "VITE_");
  const target = env.VITE_DEV_PROXY;
  const origin = env.VITE_DEV_PROXY_ORIGIN;
  const forward = target && origin
    ? { target, changeOrigin: true, secure: true, headers: { Origin: origin } }
    : null;
  return {
    test: { environment: "node", include: ["src/**/*.test.ts"], css: { include: [/\.css\?raw$/] } }, // theme.test.ts reads the stylesheets as text
    server: forward
      ? { port: 5174, strictPort: true, proxy: { "/api": forward, "/ws": { ...forward, ws: true } } }
      : {},
  };
});
