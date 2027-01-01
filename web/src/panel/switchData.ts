// switchData.ts — the panel's switch rows, mirrored 1:1 from
// tui/sidebar.py::OPTIONS (the terminal's wording). SYNC RULE: a change to
// OPTIONS reads better ship here in the same commit — the dicts sit side by
// side in review.

export type SwitchRow = {
  key: string;            // the settings key
  label: string;          // the panel label
  options: { value: string; name?: string; meaning: string }[];
  example: string;
};

export const SWITCH_ROWS: SwitchRow[] = [
  {
    key: "mode", label: "mode",
    options: [
      { value: "act", name: "build", meaning: "does the work" },
      { value: "plan", meaning: "reads and plans, changes nothing" },
      { value: "discuss", meaning: "talks it through, starts nothing" },
    ],
    example: "/mode plan",
  },
  {
    key: "assist", label: "permissions",
    options: [
      { value: "L1", name: "ask every time", meaning: "before each file change and command" },
      { value: "L2", name: "ask for risky actions", meaning: "installs, git push, what can't be undone" },
      { value: "L3", name: "autonomous", meaning: "still asks before sending something out" },
    ],
    example: "/assist L1",
  },
  {
    key: "research", label: "research",
    options: [
      { value: "basic", meaning: "only the listed sources" },
      { value: "normal", meaning: "anything on the web, kept small" },
      { value: "deep", meaning: "plan first, two sources each" },
    ],
    example: "/research deep",
  },
  {
    key: "think", label: "think",
    options: [
      { value: "auto", meaning: "the model's own default" },
      { value: "off", meaning: "no thinking — fastest" },
      { value: "low", meaning: "a little thinking" },
      { value: "medium", meaning: "more thinking" },
      { value: "high", meaning: "the most thinking — slowest" },
    ],
    example: "/think high",
  },
];

export type ToggleRow = {
  key: string;
  label: string;
  onValue: string;
  offValue: string;
  options: { value: string; meaning: string }[];
  example: string;
};

// The ●/○ toggles: settings values are operator-facing words. The budget
// labels map onto config.PRESET_TABLE's native balanced/economy names at the
// wire boundary rather than inventing another native preset vocabulary.
export const TOGGLE_ROWS: ToggleRow[] = [
  { key: "proof", label: "proof", onValue: "on", offValue: "off",
    options: [{ value: "on", meaning: "re-check and test before answering" }, { value: "off", meaning: "answer right away" }],
    example: "/results check on permanent" },
  { key: "web", label: "web", onValue: "on", offValue: "off",
    options: [{ value: "auto", meaning: "used when a task needs it" }, { value: "on", meaning: "always ready" }, { value: "off", meaning: "never used in this chat" }],
    example: "/tools auto web" },
  { key: "findaway", label: "find a way", onValue: "on", offValue: "off",
    options: [{ value: "on", meaning: "offer a way to what's missing — asks before effort" }, { value: "off", meaning: "say what's missing and what you can do" }],
    example: "/findaway off" },
  { key: "helper", label: "subagents", onValue: "on", offValue: "off",
    options: [{ value: "auto", meaning: "used when a task needs them, or you ask" }, { value: "on", meaning: "always ready" }, { value: "off", meaning: "Aura works alone" }],
    example: "/tools auto helpers" },
  { key: "sandbox", label: "sandbox", onValue: "on", offValue: "auto",
    options: [{ value: "auto", meaning: "used when this computer has one; Aura asks before a command leaves it" }, { value: "on", meaning: "commands run only in a sandbox. If there is none, Aura asks you what to do" }],
    example: "/sandbox on" },
  { key: "budget", label: "budget", onValue: "standard", offValue: "frugal",
    options: [{ value: "standard", meaning: "native balanced tool/context budget" }, { value: "frugal", meaning: "native economy tool/context budget" }],
    example: "/settings limits preset frugal" },
];

export const FEATURE_SWITCHES = ["proof", "auto_lint", "repro_first", "syntax_note", "drift_check", "reviewer"];
export const PRESETS = ["recommended", "minimal", "core", "off"];

export function displaySettingValue(key: string, value: unknown): string {
  if (key === "sandbox" && value === "none") return "not available";
  if (key === "budget") {
    const preset = typeof value === "string" ? value
      : value && typeof value === "object" ? (value as { preset?: unknown }).preset : undefined;
    if (preset === "balanced") return "standard";
    if (preset === "economy") return "frugal";
    return typeof preset === "string" ? preset : "";
  }
  return typeof value === "string" ? value : "";
}

export function settingsBody(key: string, value: string | string[], permanent: boolean) {
  const nativeBudget = value === "standard" ? "balanced" : value === "frugal" ? "economy" : value;
  return { set: { [key]: key === "budget" ? nativeBudget : value }, permanent };
}
