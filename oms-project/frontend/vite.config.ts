import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

export default defineConfig({
  base: "/app/",
  plugins: [react()],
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
    },
  },
  test: {
    environment: "jsdom",
  },
});
