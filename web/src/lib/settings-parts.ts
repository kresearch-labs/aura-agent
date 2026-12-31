// settings-parts.ts — the parts of Settings, in order. Safety, Insights and
// Models keep their old addresses, so every link to them still works.
export const SETTINGS_PARTS: { id: string; label: string; hash: string }[] = [
  { id: "general", label: "General", hash: "#/settings" },
  { id: "models", label: "Models", hash: "#/help" },
  { id: "safety", label: "Safety and keys", hash: "#/safety" },
  { id: "persona", label: "Persona", hash: "#/persona" },
  { id: "connections", label: "Connections", hash: "#/settings/connections" },
  { id: "import", label: "Import", hash: "#/settings/import" },
  { id: "usage", label: "Usage", hash: "#/insights" },
  { id: "profiles", label: "Profiles", hash: "#/settings/profiles" },
  { id: "advanced", label: "Advanced", hash: "#/settings/advanced" },
];
export const SETTINGS_RAILS = ["settings", "help", "safety", "insights", "dev", "persona"];

/** Which part of Settings a page address shows ("" = not a Settings page). */
export function settingsPart(rail: string, part = ""): string {
  if (rail === "settings") return SETTINGS_PARTS.some((p) => p.id === part) ? part : "general";
  return ({ help: "models", safety: "safety", insights: "usage", dev: "advanced", persona: "persona" } as
    Record<string, string>)[rail] ?? "";
}
