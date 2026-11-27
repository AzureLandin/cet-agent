import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig(({ mode }) => {
  const { CET_PORT = "5000" } = loadEnv(mode, "../backend", "CET_PORT");
  const target = `http://127.0.0.1:${CET_PORT}`;
  const prefixes = ["auth", "profile", "sessions", "questions", "listening", "admin", "health", "uploads"];
  return {
    plugins: [react()],
    server: {
      port: 5173,
      proxy: Object.fromEntries(prefixes.map(p => [`/${p}`, { target, changeOrigin: true }])),
    },
  };
});
