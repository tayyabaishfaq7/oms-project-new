import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// Vite (dev server + bundler) and Vitest (tests) configuration.
export default defineConfig({
  // Locally the built app is served by FastAPI under /app/ (asset URLs start with /app/). On Vercel (env VERCEL is set) it lives at the site root.
  base: process.env.VERCEL ? "/" : "/app/",
  // Enables React (JSX transform, fast refresh).
  plugins: [react()],
  // Development only (`npm run dev`, port 5173): forward these API paths to the FastAPI server on port 8000,
  // so the browser sees one origin and no CORS problems. (Note: /audit-logs, /superadmin and /work-summary are not listed here.)
  server: {
    proxy: {
      "/auth": "http://localhost:8000",
      "/dashboard": "http://localhost:8000",
      "/employees": "http://localhost:8000",
      "/attendance": "http://localhost:8000",
      "/leaves": "http://localhost:8000",
      "/departments": "http://localhost:8000",
      "/positions": "http://localhost:8000",
      "/designations": "http://localhost:8000",
      "/shifts": "http://localhost:8000",
      "/users": "http://localhost:8000",
      "/organizations": "http://localhost:8000",
      "/agent": "http://localhost:8000",
      "/org-chart": "http://localhost:8000",
      "/tracking": "http://localhost:8000",
    },
  },
  // Tests run in a simulated browser (jsdom).
  test: {
    environment: "jsdom",
  },
});
