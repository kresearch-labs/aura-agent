// when.ts — the simple time choices of a scheduled job, and what they mean to
// the engine (cronops schedules; day 0 is Monday, as there).
export type Schedule = { kind?: string; seconds?: number; hh?: number; mm?: number; days?: number[]; at_ts?: number };
export type When = { kind: "words" | "keep" | "hour" | "day" | "weekdays" | "week" | "once"; time: string; day: number; at: string };

export const DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const two = (n: number) => String(n).padStart(2, "0");
export const freshWhen = (kind: When["kind"] = "words"): When => ({ kind, time: "09:00", day: 0, at: "" });

/** The schedule for these choices; null while something still has to be chosen. */
export function scheduleOf(w: When): Schedule | null {
  if (w.kind === "hour") return { kind: "interval", seconds: 3600 };
  if (w.kind === "once") {
    const at = Date.parse(w.at);
    return Number.isNaN(at) ? null : { kind: "once", at_ts: Math.round(at / 1000) };
  }
  const m = /^(\d{1,2}):(\d{2})/.exec(w.time);
  if (!m || w.kind === "words" || w.kind === "keep") return null;
  const daily = { kind: "daily", hh: Number(m[1]), mm: Number(m[2]) };
  if (w.kind === "weekdays") return { ...daily, days: [0, 1, 2, 3, 4] };
  return w.kind === "week" ? { ...daily, days: [Number(w.day)] } : daily;
}

/** An existing job's time as a choice; "keep" when it isn't one of the simple ones. */
export function whenOf(s: Schedule = {}): When {
  const w = freshWhen("keep");
  if (s.kind === "interval" && s.seconds === 3600) return { ...w, kind: "hour" };
  if (s.kind === "daily") {
    const time = `${two(s.hh ?? 0)}:${two(s.mm ?? 0)}`;
    if (!s.days) return { ...w, kind: "day", time };
    if (s.days.join() === "0,1,2,3,4") return { ...w, kind: "weekdays", time };
    if (s.days.length === 1) return { ...w, kind: "week", time, day: s.days[0] };
    return { ...w, time };
  }
  if (s.kind === "once" && s.at_ts && s.at_ts * 1000 > Date.now()) {
    const d = new Date(s.at_ts * 1000);
    return { ...w, kind: "once",
      at: `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}T${two(d.getHours())}:${two(d.getMinutes())}` };
  }
  return w;
}
