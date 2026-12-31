// ansi.ts: the process tab's minimal ANSI escape → role-class map.
// Green/red/dim/cyan become css classes; every other SGR code strips cleanly
// to plain text (the output never dies because of a code we don't know).

export type Seg = { t: string; cls: string };

const ROLE: Record<string, string> = {
  "32": "ok",      // green
  "31": "err",     // red
  "2": "dim",      // dim
  "36": "info",    // cyan
  "22": "",        // dim off
  "39": "",        // colour off
  "0": "",         // reset
};

// ESC [ … m — the CSI SGR sequences process output actually carries
const RX = new RegExp("\\u001b\\[([0-9;]*)m", "g");

export function ansiSegments(line: string): Seg[] {
  const segs: Seg[] = [];
  let cls = "";
  let last = 0;
  RX.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = RX.exec(line))) {
    const text = line.slice(last, m.index);
    if (text) segs.push({ t: text, cls });
    let next = cls;
    for (const code of (m[1] || "0").split(";")) {
      if (code in ROLE) next = ROLE[code]!;
      // unknown codes leave the current class alone — they just strip
    }
    cls = next;
    last = RX.lastIndex;
  }
  const rest = line.slice(last);
  if (rest) segs.push({ t: rest, cls });
  return segs;
}

export function stripAnsi(line: string): string {
  return ansiSegments(line).map((s) => s.t).join("");
}
