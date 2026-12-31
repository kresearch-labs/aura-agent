// The app serves src/aura_agent/webui/{dist,team}; hatch packages web/dist.
// Keep both generated copies identical without changing Vite's served output.
import { cpSync, existsSync, mkdirSync, mkdtempSync, renameSync, rmSync } from "node:fs";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const built = fileURLToPath(new URL("../../src/aura_agent/webui/dist", import.meta.url));
const packaged = fileURLToPath(new URL("../dist", import.meta.url));
const builtTeam = fileURLToPath(new URL("../../src/aura_agent/webui/team", import.meta.url));
const packagedTeam = join(packaged, "team");
const webRoot = fileURLToPath(new URL("..", import.meta.url));
const teamOnly = process.argv.includes("--team");

function syncTeam() {
  if (!existsSync(join(builtTeam, "team.html"))) {
    throw new Error(`Built Team UI is missing: ${join(builtTeam, "team.html")}`);
  }
  if (resolve(builtTeam) === resolve(packagedTeam)) {
    throw new Error("Refusing to copy the generated Team UI onto itself");
  }
  const staging = mkdtempSync(join(webRoot, ".team-dist-sync-"));
  try {
    cpSync(builtTeam, staging, { recursive: true });
    rmSync(packagedTeam, { recursive: true, force: true });
    mkdirSync(packaged, { recursive: true });
    renameSync(staging, packagedTeam);
  } finally {
    rmSync(staging, { recursive: true, force: true });
  }
  console.log("Synced the packaging Team UI with its application build.");
}

if (teamOnly) {
  // A Team-only build must not touch either desktop output tree.
  syncTeam();
} else {
  if (!existsSync(join(built, "index.html"))) {
    throw new Error(`Built UI is missing: ${join(built, "index.html")}`);
  }
  if (resolve(built) === resolve(packaged)) {
    throw new Error("Refusing to copy the generated UI onto itself");
  }

  const staging = mkdtempSync(join(webRoot, ".dist-sync-"));
  try {
    cpSync(built, staging, { recursive: true });
    rmSync(packaged, { recursive: true, force: true });
    renameSync(staging, packaged);
  } finally {
    rmSync(staging, { recursive: true, force: true });
  }
  console.log("Synced the packaging UI with the application build.");
  if (existsSync(builtTeam)) syncTeam();
}
