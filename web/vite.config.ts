import { defineConfig } from "vite";

const target = process.env.VITE_API_TARGET || "http://127.0.0.1:8000";

export default defineConfig({
  server: {
    proxy: {
      "/api": { target, changeOrigin: true },
      "/readyz": { target, changeOrigin: true },
      "/healthz": { target, changeOrigin: true },
      "/mcp": { target, changeOrigin: true },
      "/.well-known": { target, changeOrigin: true },
    },
  },
});
