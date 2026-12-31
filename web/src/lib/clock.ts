// clock.ts — one way to show a time of day: the person's own clock, 24-hour,
// the same as the status bar. Never UTC.
const two = (n: number) => String(n).padStart(2, "0");

export function clockTime(ms: number, seconds = false): string {
  const d = new Date(ms);
  if (Number.isNaN(d.getTime())) return "";
  return `${two(d.getHours())}:${two(d.getMinutes())}${seconds ? `:${two(d.getSeconds())}` : ""}`;
}
