import fs from "node:fs";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

const tokenPath = fileURLToPath(new URL("../data/api.token", import.meta.url));
const apiToken =
  process.env.CLASSMATE_API_TOKEN ||
  (fs.existsSync(tokenPath) ? fs.readFileSync(tokenPath, "utf8").trim() : "");
const apiTarget = process.env.CLASSMATE_API_BASE || "http://127.0.0.1:8788";
const apiProxy = {
  "/api": {
    target: apiTarget,
    changeOrigin: false,
    headers: apiToken ? { "X-ClassMate-Token": apiToken } : {},
  },
};

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: apiProxy,
  },
  preview: {
    host: "127.0.0.1",
    port: 4173,
    strictPort: true,
    proxy: apiProxy,
  },
  build: { target: "es2022" },
});