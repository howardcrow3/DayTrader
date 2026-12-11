import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The built page is served by the Python server from dashboard/static.
export default defineConfig({
  plugins: [react()],
  base: "/static/",
  build: { outDir: "../dashboard/static", emptyOutDir: true, chunkSizeWarningLimit: 1500 },
  server: { proxy: { "/api": "http://127.0.0.1:8050" } },
});
