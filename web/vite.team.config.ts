import { defineConfig } from "vite";
import { svelte } from "@sveltejs/vite-plugin-svelte";
import tailwindcss from "@tailwindcss/vite";
import { fileURLToPath } from "node:url";

// The canonical Team hull has its own output identity. This config never
// empties or writes the desktop application's webui/dist tree.
export default defineConfig({
  plugins: [svelte(), tailwindcss()],
  base: "./",
  resolve: {
    alias: { $lib: fileURLToPath(new URL("./src/lib", import.meta.url)) },
  },
  build: {
    outDir: "../src/aura_agent/webui/team",
    emptyOutDir: true,
    sourcemap: false,
    assetsInlineLimit: 0,
    rollupOptions: {
      input: { team: fileURLToPath(new URL("./team.html", import.meta.url)) },
    },
  },
});
