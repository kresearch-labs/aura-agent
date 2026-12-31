<!-- Palette.svelte — Ctrl+K anything palette. Bits Command over a Dialog; grouped rows; recent
     first; Tab/Enter arrow nav (Bits), Esc closes. Groups are fed by the parent (chats /
     commands / pages and views / trash).
-->

<script lang="ts">
import { fetchApi } from "../lib/api";
import { tick, untrack } from "svelte";
import { ui, persist, railItems } from "../lib/state.svelte";
import { runChatCommand, type CommandResult, type CommandLine } from "../lib/commands";
import { withoutInlineStyle } from "../lib/modal";
import { Command, Dialog } from "bits-ui";
import Question from "../chat/cards/Question.svelte";
import { searchRows } from "../lib/search";

export type PaletteRow = {
  id: string; group: string; label: string; hint?: string; words?: string; onPick: () => void;
  keepOpen?: boolean;          // API command results/questions live in the palette
};
let {
  rows = [] as PaletteRow[],
  groups = [] as string[],
  onMiss = (q: string) => {},
  onAction = async (_result: CommandResult): Promise<string | null> => null,
}: {
  rows?: PaletteRow[];
  groups?: string[];
  onMiss?: (q: string) => void;
  onAction?: (result: CommandResult) => Promise<string | null>;
} = $props();

let search = $state("");
const found = $derived(searchRows(rows, groups, search));
const resultCount = $derived(found.reduce((n, g) => n + g.rows.length, 0));
const HEADINGS: Record<string, string> = { sections: "pages" };
$effect(() => { if (!ui.paletteOpen) search = ""; });
// Enter opens the first row, so each new list starts with it picked.
let picked = $state("");
$effect(() => {
  const recent = search.trim() ? undefined : untrack(recentRows)[0];
  picked = recent ? `recent:${recent.id}` : untrack(() => found)[0]?.rows[0]?.id ?? "";
});
let lastRun = $state<{ name: string; lines: CommandLine[] } | null>(null);
let runPending = $state(0);
let runGeneration = 0;
type OpenReq = { id: string; chat: string; kind: string; hash: string; payload: Record<string, unknown> };
let questionReq = $state<OpenReq | null>(null);
let questionGeneration = 0;

async function loadQuestion() {
  const generation = ++questionGeneration;
  const cid = ui.currentChatId;
  try {
    const r = await fetchApi("/api/v1/requests", { headers: { "X-Aura-App": "1" } });
    if (!r.ok) return;
    const d = await r.json();
    if (generation !== questionGeneration || cid !== ui.currentChatId) return;
    const q = (d.open ?? []).find((x: OpenReq) => x.kind === "question" && x.chat === cid);
    const same = questionReq && q && questionReq.id === q.id &&
      JSON.stringify(questionReq.payload ?? {}) === JSON.stringify(q.payload ?? {});
    if (q && !same) questionReq = q;
    if (!q) questionReq = null;
  } catch { /* reconnecting engine: the status line owns the failure state */ }
}

$effect(() => {
  void ui.panelGen;
  const cid = ui.currentChatId;
  if (ui.paletteOpen) {
    if (questionReq && questionReq.chat !== cid) questionReq = null;
    void loadQuestion();
  }
});

export async function runCommand(line: string) {
  const invocation = ++runGeneration;
  runPending++;
  try {
    const result = await runChatCommand(line);
    if (result.error) {
      if (invocation === runGeneration) {
        lastRun = { name: line, lines: [{ text: result.error, spans: [] }] };
      }
      return;
    }
    const owned = { name: line, lines: result.lines };
    if (invocation === runGeneration) lastRun = owned;
    const note = await onAction(result);
    if (note && invocation === runGeneration) {
      lastRun = { name: line, lines: [...owned.lines, { text: note, spans: [] }] };
    }
  } finally {
    runPending--;
    // /persona's picker is an interactive question, not only printed lines:
    // answer it here instead of behind the still-open palette.
    void loadQuestion();
  }
}

let recents = $state<string[]>([]);
try {
  recents = JSON.parse(localStorage.getItem("aura.paletteRecents") || "[]");
  if (!Array.isArray(recents)) recents = [];
} catch { /* localStorage blocked — fine */ }

function remember(id: string) {
  recents = [id, ...recents.filter((r) => r !== id)].slice(0, 12);
  try { localStorage.setItem("aura.paletteRecents", JSON.stringify(recents)); } catch {}
}

function close() {
  questionGeneration++;
  runGeneration++;
  ui.paletteOpen = false;
  lastRun = null;
  questionReq = null;
}

function answerCompletion(request: OpenReq) {
  // Capture immutable identity when Question binds. A pending answer can
  // outlive the parent row, so onAnswer must never read a cleared getter.
  const answered = { id: request.id, chat: request.chat, hash: request.hash };
  return async () => {
    await tick();
    if (questionReq?.id === answered.id
        && questionReq.hash === answered.hash
        && questionReq.chat === answered.chat
        && ui.currentChatId === answered.chat) {
      questionReq = null;
    }
  };
}

function choose(row: PaletteRow) {
  remember(row.id);
  row.onPick();
  if (!row.keepOpen || ui.quitAskOpen) close();
}

function recentRows(): PaletteRow[] {
  // Recency is the local selection order, not the order of the source rows.
  // Rows removed from their real source also disappear from recent results.
  return recents.flatMap((id) => {
    const row = rows.find((candidate) => candidate.id === id);
    return row ? [row] : [];
  });
}

function submitMiss(e: KeyboardEvent) {
  if (e.key === "Escape") { close(); return; }
  const q = search.trim();
  if (e.key !== "Enter" || !q || resultCount !== 0) return;
  // A miss is local telemetry only. It is never interpreted as a command or
  // sent as a prompt; registered command rows still use their ordinary onPick.
  onMiss(q);
  e.preventDefault();
  e.stopPropagation();
}
</script>

<Dialog.Root bind:open={ui.paletteOpen}>
  <Dialog.Portal>
    <Dialog.Overlay>
      {#snippet child({ props })}
        <div {...withoutInlineStyle(props)} class="paloverlay" onclick={close}></div>
      {/snippet}
    </Dialog.Overlay>
    <!-- The fixed shell and full-screen overlay own scrolling and outside
         interaction. Keep focus trapping without redundant body style writes. -->
    <Dialog.Content preventScroll={false} preventOverflowTextSelection={false}>
      {#snippet child({ props })}
        <div {...withoutInlineStyle(props)} class="palette">
      <Dialog.Title class="paltitle">commands, chats and views</Dialog.Title>
      <Command.Root bind:value={picked} shouldFilter={false} label="palette">
        <div class="sr-only" role="status" aria-live="polite">{resultCount} result{resultCount === 1 ? "" : "s"}</div>
        <Command.Input
          autofocus class="palinput" placeholder="Search chats, commands and pages"
          aria-controls="palette-results"
          oninput={(e) => (search = (e.target as HTMLInputElement).value)}
          onkeydown={submitMiss} />
        <Command.List id="palette-results" aria-label="Palette results" tabindex="0">
              {#if recentRows().length && !search.trim()}
                <Command.Group>
                  <Command.GroupHeading class="palgroup">recent</Command.GroupHeading>
                  <Command.GroupItems>
                    {#each recentRows() as row (row.id)}
                      <Command.Item value={`recent:${row.id}`}
                                    onSelect={() => choose(row)} class="palrow">
                        {row.label}{#if row.hint}<span class="palhint">{row.hint}</span>{/if}
                      </Command.Item>
                    {/each}
                  </Command.GroupItems>
                </Command.Group>
              {/if}
          {#each found as g (g.name)}
                <Command.Group>
                  <Command.GroupHeading class="palgroup">{HEADINGS[g.name] ?? g.name}</Command.GroupHeading>
                  <Command.GroupItems>
                    {#each g.rows as row (row.id)}
                      <Command.Item value={row.id}
                                    onSelect={() => choose(row)} class="palrow">
                        {row.label}{#if row.hint}<span class="palhint">{row.hint}</span>{/if}
                      </Command.Item>
                    {/each}
                  </Command.GroupItems>
                </Command.Group>
          {/each}
          {#if !resultCount && search.trim()}
            <div class="palempty" role="presentation">Nothing found.<span class="palhint">{search}</span></div>
          {/if}
        </Command.List>
      </Command.Root>
      {#if runPending}
        <div class="palresult" role="status"><div class="palrun-line">running the command…</div></div>
      {/if}
      {#if questionReq}
        <div class="palquestion" role="group" aria-label="command question">
          {#key questionReq.id}
            <Question id={questionReq?.id ?? ""} hash={questionReq?.hash ?? ""}
                      payload={questionReq?.payload ?? {}}
                      onAnswer={answerCompletion(questionReq)} />
          {/key}
        </div>
      {/if}
      {#if lastRun}
        <div class="palresult" role="region" aria-label="command result">
          <div class="palrun-head mono">{lastRun.name}</div>
          {#each lastRun.lines as line}
            <div class="palrun-line mono">{line.text}</div>
          {/each}
        </div>
      {/if}
      <div class="palfoot mono">
        <span>↑↓ move · Enter open · Esc close</span>
        {#if search.trim()}<span class="palcount">{resultCount} result{resultCount === 1 ? "" : "s"}</span>{/if}
      </div>
      </div>
        {/snippet}
      </Dialog.Content>
    </Dialog.Portal>
</Dialog.Root>

<style>
:global(.paloverlay) { position: fixed; inset: 0; pointer-events: auto;
  --bits-dialog-depth: 0; --bits-dialog-nested-count: 0; }
.palette { position: fixed; left: 50%; top: 12%; transform: translateX(-50%);
  pointer-events: auto; --bits-dialog-depth: 0; --bits-dialog-nested-count: 0;
  contain: layout style; display: flex; flex-direction: column;
  max-height: min(720px, 76vh);
  width: min(720px, calc(100vw - 40px)); background: var(--raised);
  border: 1px solid var(--line); border-radius: 8px; overflow: hidden;
  box-shadow: 0 18px 60px rgba(0, 0, 0, 0.35); z-index: 50; }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden;
  clip-path: rect(0 0 0 0); white-space: nowrap; }
.palette :global([data-command-root]) { display: flex; flex-direction: column; min-height: 0; }
.palette :global([data-command-list]) { min-height: 0; overflow-y: auto; }
.palette :global(.bits-command-group-items-wrapper),
.palette :global(.bits-command-item-wrapper) { display: contents; }
:global(.paltitle) { position: absolute; width: 1px; height: 1px; overflow: hidden;
  clip-path: rect(0 0 0 0); }
.palette :global(.palinput) { width: 100%; padding: 12px 16px; background: transparent;
  border: none; border-bottom: 1px solid var(--line); color: var(--text);
  font: inherit; outline: none; }
:global(.palgroup) { padding: 6px 14px 2px; color: var(--muted); font-size: 11.5px;
  text-transform: uppercase; letter-spacing: .04em; }
.palette :global([data-command-item]) { padding: 8px 16px; display: flex;
  justify-content: space-between; cursor: pointer; color: var(--text-2); }
.palette :global([data-command-item][aria-selected="true"]) { background: var(--ok-bg); color: var(--text); }
.palhint { color: var(--muted); margin-left: 12px; }
.palette :global([data-command-item][aria-selected="true"] .palhint) { color: var(--text-2); }
.palempty { padding: 16px; color: var(--muted); text-align: center; }
.palfoot { display: flex; justify-content: space-between; padding: 8px 14px;
  border-top: 1px solid var(--line); color: var(--muted); font-size: 12px; }
.palresult { border-top: 1px solid var(--line); max-height: 180px; overflow: auto;
  padding: 6px 0; background: var(--ok-bg); }
.palrun-head { padding: 4px 14px; color: var(--muted); font-size: 11.5px; }
.palrun-line { padding: 2px 16px; color: var(--text-2); white-space: pre-wrap; }
.palquestion { border-top: 1px solid var(--line); padding: 8px 14px; max-height: 40vh; overflow: auto; }
</style>
