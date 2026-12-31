// search.ts — what Ctrl+K finds: every word typed must be there. A name counts
// more than a description, and the start of a word more than its middle.
type Row = { label: string; group: string; hint?: string; words?: string };

function wordScore(word: string, row: Row): number {
  const label = row.label.toLowerCase();
  if (label.startsWith(word) || label.startsWith("/" + word)) return 4;
  const starts = (text: string) => text.toLowerCase().split(/[^\p{L}\p{N}]+/u).some((w) => w.startsWith(word));
  if (starts(label)) return 3;
  if (label.includes(word)) return 2;
  if (row.words && starts(row.words)) return 2;
  return row.hint && word.length > 2 && starts(row.hint) ? 1 : 0;
}

/** 0 = not a match. The weakest word decides, so a full match comes first. */
export function rowScore(row: Row, query: string): number {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  return words.length ? Math.min(...words.map((w) => wordScore(w, row))) : 1;
}

/** The groups that have something, best match first; no query keeps the order. */
export function searchRows<T extends Row>(rows: T[], groups: string[], query: string): { name: string; rows: T[] }[] {
  const scored = groups.map((name) => {
    const hits = rows.filter((r) => r.group === name)
      .map((row) => ({ row, score: rowScore(row, query) })).filter((h) => h.score > 0);
    if (query.trim()) hits.sort((a, b) => b.score - a.score);
    return { name, best: hits[0]?.score ?? 0, rows: hits.map((h) => h.row) };
  }).filter((g) => g.rows.length);
  if (query.trim()) scored.sort((a, b) => b.best - a.best);
  return scored.map(({ name, rows: hit }) => ({ name, rows: hit }));
}
