// words.ts — plain words for names the engine uses. Only what a person reads in
// the app changes here: the engine and the terminal keep their own names, and a
// name that isn't listed is shown as it is.

export const FEATURE_WORDS: Record<string, string> = {
  proof: "Check the answer before finishing",
  auto_lint: "Check code for mistakes after changes",
  repro_first: "Show a bug with a test before fixing it",
  syntax_note: "Warn when a file gets broken",
  drift_check: "Stay on the task",
  reviewer: "Get a second opinion after repeated failures",
};
export const featureWords = (name: string): string =>
  FEATURE_WORDS[name] ?? name.replaceAll("_", " ");

/** What a ready-made set turns on, in the words of its switches. */
export function presetWords(features: string[] | undefined): string {
  const on = (features ?? []).filter((name) => name in FEATURE_WORDS);
  return on.length ? `Turns on: ${on.map(featureWords).join(" · ")}` : "Turns all of these off";
}

/** How sure a memory note is. */
export const NOTE_WORDS: Record<string, string> = { PROVEN: "Checked", OBSERVED: "Noticed", LESSONS: "Lessons" };

const JOB_WORDS: Record<string, string> = {
  "morning-brief": "Morning news", "watch-page": "Watch a web page",
  "weekly-review": "Weekly review", "test-watch": "Run the tests",
  "dependency-check": "Check for outdated parts", "repo-digest": "Daily list of commits",
  "release-watch": "Watch for a new release", "research-digest": "New papers and articles",
  "todo-sweep": "Collect TODO notes", "log-errors": "New errors in a log",
};
// The blanks of a ready-made job
const FIELD_WORDS: Record<string, string> = {
  topics: "Topics", topic: "Topic", time: "Time", every: "How often", url: "Web page",
  what: "What to watch", package: "Package name", where: "Where it is published", path: "Log file",
};
export const fieldWords = (name: string): string => FIELD_WORDS[name] ?? name;
export const jobWords = (name: string): string => JOB_WORDS[name] ?? name;

export const LIB_TAB_WORDS: Record<string, string> = {
  skills: "Skills", mcp: "Connected apps", tools: "Tools", commands: "Commands",
  hooks: "Hooks", keys: "Signing keys",
};

const GUARD_WORDS: Record<string, [string, string]> = {
  "private-key PEM": ["Private keys", "hidden before Aura shows or saves a result"],
  "secret shapes": ["Passwords and keys that look secret", "hidden before Aura shows or saves a result"],
};
export const guardWords = (name: string, note: string): [string, string] =>
  GUARD_WORDS[name] ?? [name, note];

const ASSIST_WORDS: Record<string, string> = {
  L1: "Asks every time", L2: "Asks for risky actions", L3: "Autonomous",
};
const MODE_WORDS: Record<string, string> = {
  plan: "Plans only, changes nothing", discuss: "Talks only, starts nothing",
};
/** The bottom bar: what Aura will ask about, not the level's code. */
export const askWords = (mode: string, assist: string): string =>
  MODE_WORDS[mode] ?? ASSIST_WORDS[assist] ?? assist;

const RUN_WORDS: Record<string, string> = {
  completed: "Finished.", no_work: "Nothing needed doing.", blocked: "Stopped before the end.",
  failed: "Did not work.", uncertain: "Not sure it finished.",
};
/** One plain line for the engine's receipt line; other text is left as it is. */
export function runWords(receipt: string): string {
  const hit = /^(?:\[[^\]]*\]\s*)?(completed|no_work|blocked|failed|uncertain) · (?:(\d+)\/(\d+) checks)?/.exec(receipt);
  if (!hit) return receipt;
  const [, status, passed, all] = hit;
  const checks = !all ? "" : passed === all ? " All checks passed." : ` ${passed} of ${all} checks passed.`;
  return `${RUN_WORDS[status!]}${checks}`;
}

/** One line of a task's receipt, as a person would say it. */
export type ReceiptLine = { text: string; good: boolean };
export function receiptLines(report: string[], receipt = ""): ReceiptLine[] {
  if (!report.length) {
    const text = runWords(receipt);
    return text ? [{ text, good: /^(?:\[OK\]\s*)?completed/.test(receipt) }] : [];
  }
  return report.map((line) => {
    const good = /^(changed: |checked: (?!tests FAILED)|proven: )/.test(line);
    const results = /^(not )?proven: (\d+) result/.exec(line);
    const text = results
      ? `${results[2]} result${results[2] === "1" ? "" : "s"} ${results[1] ?? ""}proven`
      : line.replace(/^changed: /, "Changed ").replace(/^(checked|Aura check): /, "").replace("FAILED", "failed");
    return { text: text.charAt(0).toUpperCase() + text.slice(1), good };
  });
}

/** How a program Aura started is doing. */
type Program = { running?: boolean; waiting?: boolean; stopped?: boolean; exit_code?: number | null };
export const programFailed = (p: Program): boolean =>
  !p.running && !p.stopped && typeof p.exit_code === "number" && p.exit_code !== 0;
export function programWords(p: Program): string {
  if (p.running) return p.waiting ? "waiting for an answer" : "running";
  if (p.stopped) return "stopped";
  return programFailed(p) ? `failed (code ${p.exit_code})` : "finished";
}

const CHECK_WORDS: Record<string, [string, string]> = {
  tests: ["Tests passed", "Tests failed"],
  claim: ["The answer matches what was done", "The answer doesn't match what was done"],
  reviewer: ["Second opinion asked", "Second opinion found a problem"],
  referee: ["The result was checked", "The result didn't hold up"],
  intent: ["Stayed on what you asked", "Did something you may not have asked for"],
};
export const checkBad = (status: string): boolean => /fail|differ|broken/.test(status);
export function checkWords(kind: string, status: string): string {
  const said = CHECK_WORDS[kind];
  if (!said) return `${kind} ${status}`;
  return checkBad(status) ? said[1] : /pass|match|ran|intact|ok/.test(status) ? said[0] : `${kind} ${status}`;
}
/** A check's detail without the engine's own names. */
export const checkDetail = (detail: string): string => detail
  .replace(/^drift: \S+ reached (\S+) — not in intent targets$/, "Opened $1, which you didn't mention.")
  .replace(/^drift: \S+ acts outside contract targets \((.*)\)$/, "Worked outside what you named: $1.");
