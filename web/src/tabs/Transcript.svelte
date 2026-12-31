<!-- Transcript.svelte: every message and note of this chat, searchable,
with copy-last-answer. Read-only by design — the stream is the living
surface; this is the record. -->

<script lang="ts">
import { clockTime } from "../lib/clock";
import { onMount } from "svelte";
import { api } from "../lib/api";
import { ui } from "../lib/state.svelte";

let { chatId = "" }: { chatId?: string } = $props();

type Row = { seq: number; role: string; by: string | null; text: string; ts: number };
type ReadReply = { messages: Row[]; more?: boolean; meta?: { branch_epoch?: number } };
let rows = $state<Row[]>([]);
let more = $state(false);
let q = $state("");
let copied = $state<"idle" | "copied" | "failed">("idle");
let activeChat = "";
let generation = 0;
let refreshGeneration = 0;
let branchEpoch: number | null = null;

function mergedRows(current: Row[], incoming: Row[]): Row[] {
  const bySeq = new Map<number, Row>();
  for (const message of [...current, ...incoming]) {
    if (message.role !== "system") bySeq.set(message.seq, message);
  }
  return [...bySeq.values()].sort((a, b) => a.seq - b.seq);
}

function replaceAuthoritativeTail(current: Row[], incoming: Row[]): Row[] {
  const accepted = incoming.filter((message) => message.role !== "system");
  if (!accepted.length) return [];
  const first = accepted[0].seq;
  return mergedRows(current.filter((message) => message.seq < first), accepted);
}

async function load(cid = activeChat, atGeneration = generation) {
  if (!cid) return;
  const atRefresh = ++refreshGeneration;
  const r = await api<ReadReply>(`/chats/${cid}?before=&limit=500`);
  if (r.error || r.status !== 200 || !r.data || cid !== activeChat || atGeneration !== generation || atRefresh !== refreshGeneration) return;
  const responseEpoch = r.data.meta?.branch_epoch ?? 0;
  const branchChanged = branchEpoch !== null && responseEpoch !== branchEpoch;
  // A rewind may replace more than the latest 500 rows and reuse every seq.
  // Only that durable branch change invalidates already-loaded older pages;
  // ordinary polling must keep them.
  const next = branchChanged
    ? mergedRows([], r.data.messages ?? [])
    : replaceAuthoritativeTail(rows, r.data.messages ?? []);
  const changed = next.length !== rows.length || next.some((message, index) => {
    const previous = rows[index];
    return !previous || previous.seq !== message.seq || previous.role !== message.role
      || previous.by !== message.by || previous.text !== message.text || previous.ts !== message.ts;
  });
  if (branchChanged || changed) ++generation; // invalidate older-page reads based on an abandoned branch
  branchEpoch = responseEpoch;
  rows = next;
  more = Boolean(r.data.more);
}

async function loadOlder() {
  const cid = activeChat;
  const atGeneration = generation;
  if (!cid || !more || !rows.length) return;
  const before = Math.min(...rows.map((message) => message.seq));
  const r = await api<ReadReply>(`/chats/${cid}?before=${before}&limit=500`);
  if (r.error || r.status !== 200 || !r.data || cid !== activeChat || atGeneration !== generation) return;
  if ((r.data.meta?.branch_epoch ?? 0) !== branchEpoch) return;
  rows = mergedRows(rows, r.data.messages ?? []);
  more = Boolean(r.data.more);
}

$effect(() => {
  const cid = chatId || ui.currentChatId;   // the prop wins; the truth second
  activeChat = cid;
  const atGeneration = ++generation;
  branchEpoch = null;
  rows = [];
  more = false;
  void load(cid, atGeneration);
});
onMount(() => {
  // the record view refreshes: turns land while you read
  const iv = setInterval(() => { void load(); }, 3_000);
  return () => clearInterval(iv);
});

const filtered = $derived(
  rows.filter((r) => r.text.trim()).filter((r) => !q || r.text.toLowerCase().includes(q.toLowerCase())));

const lastAnswer = $derived([...rows].reverse().find((r) => r.role === "assistant" && r.text.trim())?.text ?? "");

function fallbackCopy(text: string): boolean {
  // Only in response to the user's copy click. The textarea carries plain
  // text (never interpreted HTML), and its rendered styling stays in our CSS,
  // so the app's no-inline-style CSP remains intact.
  const active = document.activeElement;
  const area = document.createElement("textarea");
  area.value = text;
  area.readOnly = true;
  area.tabIndex = -1;
  area.className = "copybuffer";
  area.setAttribute("aria-hidden", "true");
  document.body.appendChild(area);
  try {
    area.select();
    return typeof document.execCommand === "function" && document.execCommand("copy");
  } catch { return false; }
  finally {
    area.remove();
    if (active instanceof HTMLElement) active.focus({ preventScroll: true });
  }
}

async function copyLast() {
  copied = "idle";
  try {
    await navigator.clipboard.writeText(lastAnswer);
    copied = "copied";
  } catch {
    copied = fallbackCopy(lastAnswer) ? "copied" : "failed";
  }
  if (copied === "copied") setTimeout(() => (copied = "idle"), 1500);
}

function stamp(ts: number) {
  return clockTime(ts * 1000);
}
</script>

<div class="tr">
  <div class="bar">
    <input class="q mono" bind:value={q} placeholder="search the transcript…" aria-label="search the transcript" />
    {#if more && rows.length}
      <button class="older" onclick={loadOlder}>load older</button>
    {/if}
    <button class="cp" onclick={copyLast} disabled={!lastAnswer}>
      {copied === "copied" ? "copied ✓" : copied === "failed" ? "copy failed" : "copy last answer"}
    </button>
  </div>
  {#if copied === "failed"}
    <div class="cpf" role="status">Copy was blocked — select text and press Ctrl/Cmd+C.</div>
  {/if}
  {#each filtered as r (r.seq)}
    <div class="row" data-role={r.role}>
      <span class="who mono">{r.role === "user" ? "you" : r.role === "assistant" || r.by === "aura" ? "Aura" : r.role} · {stamp(r.ts)}</span>
      <div class="tx" class:note={r.role === "system"}>{r.text}</div>
    </div>
  {:else}
    <div class="empty">nothing in this chat yet</div>
  {/each}
</div>

<style>
.tr { padding: 10px 16px; overflow: auto; display: grid; gap: 4px; align-content: start; }
.bar { display: flex; gap: 8px; margin-bottom: 6px; }
.q { flex: 1; background: var(--bg); border: 1px solid var(--line); color: var(--text);
  border-radius: 4px; padding: 5px 8px; font: inherit; }
.bar button { background: var(--raised); border: 1px solid var(--line-strong); color: var(--text-2);
  border-radius: 4px; padding: 3px 10px; cursor: pointer; font: inherit; font-size: 12px; }
.bar button:disabled { opacity: 0.5; cursor: default; }
:global(.copybuffer) { position: fixed; left: -10000px; top: 0; width: 1px; height: 1px; opacity: 0; }
.cpf { color: var(--warn); font-size: 12px; padding: 4px 0; }
.row { border-bottom: 1px solid var(--line); padding: 5px 2px; }
.who { color: var(--muted); font-size: 11px; }
.tx { white-space: pre-wrap; color: var(--text-2); font-size: 12.5px; margin-top: 2px; }
.tx.note { color: var(--muted); font-size: 11.5px; }
.empty { color: var(--muted); padding: 18px 0; text-align: center; }
</style>
