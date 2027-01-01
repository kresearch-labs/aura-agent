// An answer splits into blocks at blank lines, but never inside a code fence or a list. A
// finished block whose source text didn't change is parsed ONCE and memoised; the last block is
// re-parsed every frame.

import { parse, type MdNode } from "./markdown";

export type RenderBlock = { key: string; node: MdNode; src: string };

const _cache = new Map<string, MdNode>();

// Repair incomplete inline/fence markers in the block still being written, so
// nothing flashes in its un-marked form. Only additive closes: never deletes.
// Marks inside code, list bullets and a lone " * " are not markdown to close.
function fixIncomplete(text: string): string {
  const fence = openFence(text);
  if (fence) return `${text}\n${fence}`;
  let s = text;
  const prose = s.replace(/^\s*(`{3,}|~{3,})[^\n]*\n[\s\S]*?\n\s*\1\s*$/gm, "");
  const ticks = (prose.match(/(?<!`)`(?!`)/g) || []).length;
  if (ticks % 2 === 1) return `${s}\``;
  const plain = prose.replace(/`[^`\n]*`/g, "").replace(/^\s*[*+-]\s/gm, "").replace(/(^|\s)\*+(?=\s)/g, "$1");
  if ((plain.match(/~~/g) || []).length % 2 === 1) s += "~~";
  const bold = (plain.match(/\*\*/g) || []).length;
  if (bold % 2 === 1) s += "**";
  if ((plain.replace(/\*\*/g, "").match(/\*/g) || []).length % 2 === 1) s += "*";
  return s;
}

const FENCE = /^(\s*)(`{3,}(?=[^`]*$)|~{3,})/;
const LIST_ITEM = /^\s*(?:[-*+]|\d{1,9}[.)])\s/;

function closes(line: string, fence: string): boolean {
  const t = line.trim();
  return t.length >= fence.length && t === fence[0].repeat(t.length);
}

/** The marker that would close a fence left open at the end, else "". */
function openFence(text: string): string {
  let fence = "";
  for (const line of text.split("\n")) {
    if (fence) { if (closes(line, fence)) fence = ""; }
    else fence = FENCE.exec(line)?.[2] ?? "";
  }
  return fence;
}

function splitBlocks(text: string): string[] {
  const out: string[] = [];
  let block: string[] = [], fence = "", ownFence = false, inList = false, blank = false;
  const flush = () => {
    const src = block.join("\n").replace(/^(?:[ \t]*\n)+/, "").trimEnd();
    if (src.trim()) out.push(src);
    block = []; inList = false; blank = false;
  };
  for (const line of text.split("\n")) {
    if (fence) {
      block.push(line);
      if (closes(line, fence)) { fence = ""; if (ownFence) flush(); }
      continue;
    }
    if (!line.trim()) { blank = true; block.push(line); continue; }
    const indented = /^(?: {2,}|\t)/.test(line);
    const opening = FENCE.exec(line);
    if (opening) {
      // a fence belongs to the list it is indented under; otherwise it stands alone
      ownFence = !(inList && indented);
      if (ownFence) flush();
      fence = opening[2];
      block.push(line); blank = false;
      continue;
    }
    if (blank && !(inList && (indented || LIST_ITEM.test(line)))) flush();
    if (LIST_ITEM.test(line)) inList = true;
    block.push(line); blank = false;
  }
  flush();
  return out;
}

export function blocksOf(markdown: string, streaming = true): RenderBlock[] {
  const parts = splitBlocks(markdown);
  const out: RenderBlock[] = [];
  for (let i = 0; i < parts.length; i++) {
    const isLast = i === parts.length - 1;
    const src = isLast && streaming ? fixIncomplete(parts[i]) : parts[i];
    let node = _cache.get(src) ?? null;
    if (node && !isLast) { out.push({ key: "b" + i, node, src }); continue; }
    node = parse(src);
    out.push({ key: "b" + i, node, src });
    if (!isLast) _cache.set(src, node);
  }
  return out;
}

type StepRow = { seq: number; role: string; text: string; ts?: number; footer?: string; plain?: boolean; review?: string;
                 reasoning?: string; steps?: { id: string }[]; [key: symbol]: unknown };

/** A saved turn is one record per model call. Show it as it looked live: the
 *  records of one turn are one reply, their texts as paragraphs. */
export function joinSteps<T extends StepRow>(rows: T[]): T[] {
  const out: T[] = [];
  let held: T[] = [];
  for (const row of rows) {
    // a command's own output (plain) and an end line (footer) stand alone
    if (row.role !== "user" && !row.footer && !row.plain && !row.review) { held.push(row); continue; }
    if (held.length) { out.push(merge(held)); held = []; }
    out.push(row);
  }
  if (held.length) out.push(merge(held));
  return out;
}

function merge<T extends StepRow>(rows: T[]): T {
  if (rows.length === 1) return rows[0];
  const seen = new Set<string>();
  const steps = rows.flatMap((row) => (row.steps ?? []).map((step) => {
    const id = seen.has(step.id) ? `${step.id}:${row.seq}` : step.id;
    seen.add(id);
    return id === step.id ? step : { ...step, id };
  }));
  const reasoning = rows.map((row) => row.reasoning ?? "").filter(Boolean).join("\n\n");
  const text = rows.map((row) => row.text).filter((part) => part.trim()).join("\n\n");
  return { ...rows[rows.length - 1], text, ts: rows[0].ts, steps, ...(reasoning ? { reasoning } : {}) };
}

export function invalidate() { _cache.clear(); }   // tests only
