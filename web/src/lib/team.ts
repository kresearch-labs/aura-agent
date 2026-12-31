/** One reading of GET /team/status, so the Team page, the side panel and the
 *  map can never disagree. `connected` = this Aura belongs to a team; `online`
 *  = its server answered just now (null or missing: not looked yet). */
export type TeamState = "none" | "checking" | "online" | "offline" | "unavailable";

export function teamState(t: any): TeamState {
  if (t?.note) return "unavailable";
  if (!t || (t.connected !== true && typeof t.online !== "boolean" && !t.user)) return "none";
  if (t.online === true) return "online";
  return t.online === false ? "offline" : "checking";
}

const WORDS: Record<TeamState, string> = {
  none: "no team yet",
  checking: "checking the team server…",
  online: "online",
  offline: "can't reach the team server",
  unavailable: "couldn't read the team's status",
};

/** The short line: "online — our board · maya". */
export function teamLine(t: any): string {
  const state = teamState(t);
  const who = state === "none" || state === "unavailable" ? [] : [t.name || t.hub, t.user].filter(Boolean);
  return WORDS[state] + (who.length ? ` — ${who.join(" · ")}` : "");
}

/** When to look again: soon while the first answer is still on its way. */
export function teamAgainMs(t: any): number { return teamState(t) === "checking" ? 1500 : 10000; }
