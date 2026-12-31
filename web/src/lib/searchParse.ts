// searchParse.ts — the chats search grammar: plain words AND
// `project:`, `after:7d` / `before:`, `file:`, `outcome:proven`, `pinned`, `archived`.

export type ChatRow = {
  id: string; title: string; outcome?: string | null; updated: number;
  project?: string; files?: string[];
  pinned?: boolean; archived?: boolean; deleted?: boolean;
};

export type Query = {
  words: string[];
  project?: string;
  afterDays?: number;
  before?: string;
  file?: string;
  outcome?: string;
  pinned?: boolean;
  archived?: boolean;
};

export function parseSearch(raw: string): Query {
  const q: Query = { words: [] };
  for (const tok of (raw ?? "").split(/\s+/).filter(Boolean)) {
    const m = tok.match(/^(\w+):(.+)$/);
    if (!m) {
      // Bare flags: `pinned` / `archived` mean the same as `pinned:1`.
      if (tok === "pinned") { q.pinned = true; continue; }
      if (tok === "archived") { q.archived = true; continue; }
      q.words.push(tok.toLowerCase());
      continue;
    }
    const [, key, val] = m;
    if (key === "project") q.project = val.toLowerCase();
    else if (key === "after") {
      const n = val.match(/^(\d+)([dhwm])$/);
      if (n) {
        const mult = { d: 1, h: 1 / 24, w: 7, m: 30 }[n[2]] ?? 1;
        q.afterDays = Number(n[1]) * mult;
      }
    } else if (key === "outcome") q.outcome = val.toLowerCase();
    else if (key === "before") q.before = val.toLowerCase();
    else if (key === "file") q.file = val.toLowerCase();
    else if (key === "pinned") q.pinned = val !== "0" && val !== "false";
    else if (key === "archived") q.archived = val !== "0" && val !== "false";
    else q.words.push(tok.toLowerCase());
  }
  return q;
}

export function matches(row: ChatRow, q: Query, nowS = Date.now() / 1000): boolean {
  if (q.project && q.project !== "all" && !(row.project ?? "").toLowerCase().includes(q.project)) return false;
  if (q.afterDays !== undefined) {
    const ageDays = (nowS - (row.updated || 0)) / 86400;
    if (!(ageDays <= q.afterDays)) return false;
  }
  if (q.before) {
    const relative = q.before.match(/^(\d+)([dhwm])$/);
    if (relative) {
      const days = Number(relative[1]) * ({ d: 1, h: 1 / 24, w: 7, m: 30 }[relative[2]] ?? 1);
      if (!((row.updated || 0) < nowS - days * 86400)) return false;
    } else {
      const date = q.before.match(/^(\d{4})-(\d{2})-(\d{2})$/);
      if (date) {
        const cutoff = new Date(Number(date[1]), Number(date[2]) - 1, Number(date[3])).getTime() / 1000;
        if (!((row.updated || 0) < cutoff)) return false;
      }
    }
  }
  if (q.outcome && (row.outcome ?? "") !== q.outcome) return false;
  if (q.file && !(row.files ?? []).some((path) => path.toLowerCase().includes(q.file!))) return false;
  if (q.pinned && !row.pinned) return false;
  if (q.archived && !row.archived) return false;
  const hay = `${row.title ?? ""}`.toLowerCase();
  return q.words.every((wd) => hay.includes(wd));
}

export function filterChats<T extends ChatRow>(rows: T[], raw: string, nowS?: number): T[] {
  const q = parseSearch(raw);
  return rows.filter((r) => matches(r, q, nowS));
}
