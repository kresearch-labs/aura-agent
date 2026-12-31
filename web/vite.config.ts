import { defineConfig } from "vitest/config";
import { svelte } from "@sveltejs/vite-plugin-svelte";
import tailwindcss from "@tailwindcss/vite";
import { fileURLToPath } from "node:url";
import { playwright } from "@vitest/browser-playwright";

export default defineConfig({
  plugins: [svelte(), tailwindcss()],
  base: "./",
  resolve: {
    alias: { $lib: fileURLToPath(new URL("./src/lib", import.meta.url)) },
  },
  optimizeDeps: {
    // Explicitly preload Team avatars before browser tests start. Discovery
    // part-way through a test reloads the page and loses the in-flight run.
    include: ["@dicebear/core", "@dicebear/lorelei", "@dicebear/avataaars"],
  },
  build: {
    outDir: "../src/aura_agent/webui/dist",
    emptyOutDir: true,
    sourcemap: false,
    assetsInlineLimit: 0,
  },
  server: {
    port: 5199,
    strictPort: true,
    proxy: { "/api": "http://127.0.0.1:5187" },
  },
  test: {
    // e2e specs are Playwright's job (`npm run e2e`), not vitest's.
    exclude: ["tests/e2e/**", "**/node_modules/**", "**/dist/**"],
    projects: [
      {
        // pure-logic units — the node pool, as before
        test: {
          name: "unit",
          include: ["tests/unit/*.test.ts"],
          exclude: ["tests/e2e/**", "**/node_modules/**", "**/dist/**", "tests/unit/*.comp.test.ts"],
        },
      },
      {
        // .svelte component behaviour — real Chromium via the Playwright provider
        extends: true,
        test: {
          name: "component",
          setupFiles: ["tests/helpers/componentNetworkGuard.ts"],
          include: ["tests/unit/*.comp.test.ts"],
          exclude: ["tests/e2e/**", "**/node_modules/**", "**/dist/**"],
          browser: {
            enabled: true,
            headless: true,
            provider: playwright(),
            instances: [{ browser: "chromium", name: "chromium" }],
          },
        },
      },
    ],
  },
});
