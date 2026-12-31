<!-- Diff.svelte — the Changes tab: hunks with colours and line numbers, Keep a / Drop x /
Comment c, undo-step u behind a card, honest limits footer. Data: chat_diff's
files + hunks; per-hunk POSTs go to /chats/:id/diff/hunk. -->

<script lang="ts">
import { untrack } from "svelte";
import { fetchApi } from "../lib/api";
import { matchesKey } from "../lib/keys";
import { ui } from "../lib/state.svelte";
let { chatId = "" }: { chatId?: string } = $props();

type Hunk = { id: string; header: string; lines: [string, string][]; state: string };
type FileDiff = { path: string; add: number; del: number; hunks: Hunk[];
  binary?: boolean; new?: boolean; gone?: boolean; removed?: boolean };

let files = $state<FileDiff[]>([]);
let scope = $state<"all" | "last">("all");   // the whole chat, or the last answer only
let undoing = $state<{ path: string; removes: boolean }[]>([]);
let said = $state("");
let cur = $state(0);
let mode = $state<"inline" | "split">("inline");   // 7.2.4: inline or split layout
let picked = $state<string | null>(null);
let curHunk = $state(0);   // hunk id for the comment box
let comment = $state("");
let undoAsk = $state(false);
let note = $state("");
let fault = $state("");
let busy = $state(false);
let generation = 0;
let renderedChat: string | undefined;
let root: HTMLElement;

function confirmDialog(element: HTMLElement, close: () => void) {
  const previous = document.activeElement as HTMLElement | null;
  const buttons = () => [...element.querySelectorAll<HTMLButtonElement>("button:not([disabled])")];
  buttons()[0]?.focus();
  const keydown = (event: KeyboardEvent) => {
    if (event.key === "Escape") {
      close(); event.preventDefault(); event.stopPropagation(); return;
    }
    if (event.key !== "Tab") return;
    const items = buttons();
    const first = items[0];
    const last = items.at(-1);
    if (!first || !last) return;
    if (event.shiftKey && document.activeElement === first) last.focus();
    else if (!event.shiftKey && document.activeElement === last) first.focus();
    else return;
    event.preventDefault();
  };
  const contain = (event: FocusEvent) => {
    if (!element.contains(event.target as Node)) buttons()[0]?.focus();
  };
  element.addEventListener("keydown", keydown);
  document.addEventListener("focusin", contain);
  return () => {
    element.removeEventListener("keydown", keydown);
    document.removeEventListener("focusin", contain);
    previous?.focus();
  };
}

async function responseData(r: Response): Promise<any> {
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data?.error || `${r.status}`);
  return data;
}

function clampSelection() {
  cur = Math.max(0, Math.min(cur, files.length - 1));
  curHunk = Math.max(0, Math.min(curHunk, (files[cur]?.hunks.length ?? 1) - 1));
  if (picked && !files.some((f) => f.hunks.some((h) => h.id === picked))) picked = null;
}

async function load() {
  const request = ++generation;
  const cid = chatId;
  if (!cid) { files = []; note = ""; return; }
  const open = files[cur]?.path;              // a refresh keeps the file you are reading
  try {
    const r = await fetchApi(`/api/v1/chats/${cid}/diff${scope === "last" ? "?scope=last" : ""}`, { headers: { "X-Aura-App": "1" } });
    const d = await responseData(r);
    if (request !== generation || cid !== chatId) return;
    files = d.files ?? [];
    undoing = d.undo ?? [];
    note = d.limits ?? "";
    const wanted = files.findIndex((f) => f.path === open);
    if (wanted >= 0 && wanted !== cur) selectFile(wanted);
    clampSelection();
  } catch (e) {
    if (request !== generation || cid !== chatId) return;
    files = [];
    note = "";
    fault = e instanceof Error ? e.message : String(e);
    clampSelection();
  }
}
$effect(() => {
  const cid = chatId;
  if (renderedChat !== cid) {
    renderedChat = cid;
    files = []; note = ""; fault = ""; said = ""; undoing = []; scope = "all";
    cur = 0; curHunk = 0; picked = null; comment = ""; undoAsk = false;
  }
  void scope; void ui.panelGen;
  untrack(() => void load());
});
// "See changes" on another file while this page is open
$effect(() => {
  const at = files.findIndex((f) => f.path === ui.changesFile);
  if (at >= 0) untrack(() => { selectFile(at); ui.changesFile = ""; });
});

async function act(file: FileDiff, hunk: Hunk, action: "keep" | "drop") {
  const cid = chatId;
  if (busy || !cid || !files.includes(file) || !file.hunks.includes(hunk)) return;
  busy = true; fault = "";
  try {
    const r = await fetchApi(`/api/v1/chats/${cid}/diff/hunk`, {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ path: file.path, hunk: hunk.id, action, ...(scope === "last" ? { scope } : {}) }),
    });
    await responseData(r);
    if (cid !== chatId) return;
    hunk.state = action === "drop" ? "dropped" : "kept";
    said = action === "keep" ? "" : file.new ? `Removed ${file.path}.` : `Dropped that change in ${file.path}.`;
    files = [...files];
    ui.panelGen++;     // this list and the side panel read the files again
  } catch (e) {
    if (cid === chatId) fault = e instanceof Error ? e.message : String(e);
  } finally {
    busy = false;
  }
}

async function sendComment(file: FileDiff, hunk: Hunk) {
  const cid = chatId;
  if (busy || !cid || !comment.trim() || !files.includes(file) || !file.hunks.includes(hunk)) return;
  busy = true; fault = "";
  try {
    const rows = decorate(hunk);
    const at = rows.find((row) => row.fl !== " ") ?? rows[0];
    const text = `About ${file.path} line ${at?.neu ?? at?.old ?? 1}: ${comment.trim()}`;
    const post = (route: string) => fetchApi(`/api/v1/chats/${cid}/${route}`, {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    });
    // While Aura works it reads this at its next step; otherwise it is a message
    let r = ui.activity.working ? await post("steer") : await post("messages");
    if (!r.ok && ui.activity.working) r = await post("messages");
    const d = await responseData(r);
    if (d?.ok === false) throw new Error(d.reason || "Aura didn't take this");
    if (cid !== chatId) return;
    said = "Sent to Aura.";
    comment = ""; picked = null;
  } catch (e) {
    if (cid === chatId) fault = e instanceof Error ? e.message : String(e);
  } finally {
    busy = false;
  }
}

async function undoStep() {
  const cid = chatId;
  if (busy || !cid) return;
  busy = true; fault = "";
  const words = undoWords(undoing, true);
  try {
    const r = await fetchApi(`/api/v1/chats/${cid}/undo-step`, {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ step: 0 }),    // latest step; the card's fine print says so
    });
    await responseData(r);
    if (cid !== chatId) return;
    undoAsk = false;
    said = words;
    ui.panelGen++;
  } catch (e) {
    if (cid === chatId) fault = e instanceof Error ? e.message : String(e);
  } finally {
    busy = false;
  }
}

const file = $derived(files[cur] ?? null);

function undoWords(rows: typeof undoing, done = false): string {
  const made = rows.filter((f) => f.removes).map((f) => f.path).join(", ");
  const edited = rows.filter((f) => !f.removes).map((f) => f.path).join(", ");
  return [made && (done ? `Removed ${made}, which Aura had made.` : `This removes ${made}, which Aura made.`),
    edited && (done ? `Took back the last change to ${edited}.` : `This takes back the last change to ${edited}.`),
  ].filter(Boolean).join(" ");
}

function countWords(f: FileDiff): string {
  if (f.gone) return "deleted";
  const what = f.binary ? "not text" : `+${f.add} −${f.del}`;
  return f.new ? `new file · ${what}` : what;
}

function place(hunk: Hunk): string {
  const rows = decorate(hunk).filter((row) => row.fl !== " ");
  const now = rows.filter((row) => row.fl === "+");
  const lines = (now.length ? now : rows).map((row) => row.neu ?? row.old ?? 1);
  const first = Math.min(...lines), last = Math.max(...lines);
  return first === last ? `Line ${first}` : `Lines ${first}–${last}`;
}

function decorate(hunk: Hunk): { fl: string; old?: number; neu?: number; text: string }[] {
  let o = parseInt(hunk.header.match(/-(\d+)/)?.[1] ?? "1", 10);
  let n = parseInt(hunk.header.match(/\+(\d+)/)?.[1] ?? "1", 10);
  return hunk.lines.map(([fl, text]) => {
    const row = { fl, old: undefined as number | undefined, neu: undefined as number | undefined, text };
    if (fl === "-") { row.old = o++; }
    else if (fl === "+") { row.neu = n++; }
    else { row.old = o++; row.neu = n++; }
    return row;
  });
}

function selectFile(index: number) {
  cur = Math.max(0, Math.min(index, files.length - 1));
  curHunk = 0;
  picked = null;
}

function onKey(e: KeyboardEvent) {
  const target = e.target instanceof Element ? e.target as HTMLElement : null;
  const targetEditing = target?.closest("input, textarea, select, [contenteditable='true']");
  const activeEditing = (document.activeElement as HTMLElement | null)
    ?.closest("input, textarea, select, [contenteditable='true']");
  if (targetEditing || (activeEditing && !root.contains(activeEditing)) || e.ctrlKey || e.metaKey || e.altKey) return;

  // CentrePane already identifies its panes in the DOM. Use that ownership plus
  // focus rather than another global active-pane flag. A lone Diff retains the
  // original window shortcuts; in split view only the focused/owning pane acts.
  const eventNode = e.target instanceof Node ? e.target : null;
  if (!(eventNode && root.contains(eventNode))) {
    if (e.target !== window && e.target !== document && e.target !== document.body) return;
    const mounted = [...document.querySelectorAll<HTMLElement>(".diff-tab")];
    if (!(mounted.length === 1 && mounted[0] === root) && !root.contains(document.activeElement)) return;
  }

  if (matchesKey(e, "j") || matchesKey(e, "k")) {
    e.preventDefault();
    if (files.length > 1) selectFile(cur + (e.key === "j" ? 1 : -1));
    else curHunk = Math.max(0, Math.min(curHunk + (e.key === "j" ? 1 : -1),
                                        (file?.hunks.length ?? 1) - 1));
  }
  if ((matchesKey(e, "Shift+J") || matchesKey(e, "Shift+K")) && files.length > 1) {
    e.preventDefault();
    selectFile(cur + (e.key === "J" ? 1 : -1));
  }
  if (matchesKey(e, "[") || matchesKey(e, "]")) {
    e.preventDefault();
    selectFile(cur + (e.key === "]" ? 1 : -1));
  }
  if ((e.ctrlKey || e.metaKey || e.altKey) && ["a", "x", "c", "u"].includes(e.key)) return;
  if (file && matchesKey(e, "a")) { e.preventDefault(); void act(file, file.hunks[curHunk], "keep"); }
  if (file && matchesKey(e, "x")) { e.preventDefault(); void act(file, file.hunks[curHunk], "drop"); }
  if (file && matchesKey(e, "c")) {
    e.preventDefault(); picked = file.hunks[curHunk]?.id ?? null;
    setTimeout(() => (root.querySelector('.ci') as HTMLInputElement | null)?.focus(), 0);
  }
  if (matchesKey(e, "u") && undoing.length) { e.preventDefault(); undoAsk = true; }
  if (matchesKey(e, "s")) flipMode();
}

function flipMode() { mode = mode === "inline" ? "split" : "inline"; }

// Side by side: a changed block takes the same height on both sides, so every
// unchanged line stands next to itself.
type Line = ReturnType<typeof decorate>[number] | null;
function sides(hunk: Hunk): { before: Line[]; after: Line[] } {
  const before: Line[] = [], after: Line[] = [];
  const level = () => {
    while (before.length < after.length) before.push(null);
    while (after.length < before.length) after.push(null);
  };
  for (const row of decorate(hunk)) {
    if (row.fl === "-") before.push(row);
    else if (row.fl === "+") after.push(row);
    else { level(); before.push(row); after.push(row); }
  }
  level();
  return { before, after };
}
</script>

<svelte:window onkeydown={onKey} />

<div class="diff-tab" bind:this={root}>
  {#if fault}<div class="error" role="alert">{fault}</div>{/if}
  {#if said}<div class="said" role="status">{said}</div>{/if}
  <div class="bar">
    <span class="modeswitch" role="group" aria-label="which changes">
      <button class:active={scope === "last"} aria-pressed={scope === "last"} onclick={() => scope = "last"}>Last answer</button>
      <button class:active={scope === "all"} aria-pressed={scope === "all"} onclick={() => scope = "all"}>Whole chat</button>
    </span>
    <span class="modeswitch" role="group" aria-label="layout">
      <button class:active={mode === "inline"} onclick={() => mode = "inline"} aria-pressed={mode === "inline"}>One column</button>
      <button class:active={mode === "split"} onclick={() => mode = "split"} aria-pressed={mode === "split"} title="press s to switch">Side by side</button>
    </span>
    {#if undoing.length}
      <button class="undo" onclick={() => undoAsk = true} disabled={busy}>Undo last edit <kbd>u</kbd></button>
    {/if}
  </div>
  {#if !files.length}
    <div class="empty">{scope === "last" ? "Aura changed no files in its last answer" : "Aura has changed no files in this chat"}</div>
  {:else}
    <div class="diff-work">
      {#if files.length > 1}
        <aside class="files" aria-label="changed files">
          {#each files as f, i (f.path)}
            <button class="file" class:sel={i === cur} data-file-index={i}
                    aria-current={i === cur ? "true" : undefined}
                    title="j/k move between changed files" onclick={() => selectFile(i)}>
              <span class="file-path mono">{f.path}</span>
              <span class="file-counts">{countWords(f)}</span>
            </button>
          {/each}
        </aside>
      {/if}
      <section class="fileview" aria-label="selected file diff">
    <div class="head">
      <span class="path mono">{file.path}</span>
      <span class="counts">{countWords(file)}</span>
    </div>

    {#if file.gone}
      <div class="lead">{file.removed ? "A command Aura ran deleted this file." : "This file is gone from the folder."}
        If there is a copy from before, it is in <button class="lnk" onclick={() => { ui.workTab = "checkpoints"; }}>Saved copies</button>.</div>
    {:else if file.binary}
      <div class="lead">{file.new ? "Aura made this file." : "Aura made this file again."} Its insides aren't lines of text, so there is nothing to compare here.</div>
    {/if}
    {#each file.hunks as hunk, hi (hunk.id)}
      <div class="hunk" class:focused={hi === curHunk} data-state={hunk.state}>
        <div class="hh">{file.new ? "New file" : place(hunk)}</div>
        {#if mode === "inline"}
          <div class="wide"><table class="hl"><tbody>
            {#each decorate(hunk) as row}
              <tr data-f={row.fl}>
                <td class="n mono">{row.old ?? ""}</td>
                <td class="n mono">{row.neu ?? ""}</td>
                <td class="m mono">{row.fl}</td>
                <td class="t mono">{row.text}</td>
              </tr>
            {/each}
          </tbody></table></div>
        {:else}
          <div class="split" data-layout="split">
            <div class="pane">
              <div class="pt mono">before</div>
              <table class="hl"><tbody>
                {#each sides(hunk).before as row}
                  <tr data-f={row?.fl ?? "pad"}>
                    <td class="n mono">{row?.old ?? ""}</td>
                    <td class="m mono">{row?.fl === "-" ? "−" : " "}</td>
                    <td class="t mono">{row?.text ?? ""}</td>
                  </tr>
                {/each}
              </tbody></table>
            </div>
            <div class="pane">
              <div class="pt mono">after</div>
              <table class="hl"><tbody>
                {#each sides(hunk).after as row}
                  <tr data-f={row?.fl ?? "pad"}>
                    <td class="n mono">{row?.neu ?? ""}</td>
                    <td class="m mono">{row?.fl === "+" ? "+" : " "}</td>
                    <td class="t mono">{row?.text ?? ""}</td>
                  </tr>
                {/each}
              </tbody></table>
            </div>
          </div>
        {/if}
        {#if !file.gone}
        <div class="hb">
          <button onclick={() => act(file, hunk, "keep")} disabled={busy}>Keep <kbd>a</kbd></button>
          <button onclick={() => act(file, hunk, "drop")} disabled={busy}>{file.new ? "Remove file" : "Drop"} <kbd>x</kbd></button>
          <button onclick={() => { picked = picked === hunk.id ? null : hunk.id; }}>Comment <kbd>c</kbd></button>
          <span class="state mono">{hunk.state !== "open" ? hunk.state : ""}</span>
        </div>
        {#if picked === hunk.id}
          <div class="cbox">
            <input class="ci" bind:value={comment} placeholder="Tell Aura what to change here"
                   aria-label="comment on this change"
                   onkeydown={(e) => { if (e.key === "Enter") sendComment(file, hunk); }} />
            <button class="send" onclick={() => sendComment(file, hunk)} disabled={busy || !comment.trim()}>Send</button>
          </div>
        {/if}
        {/if}
      </div>
    {/each}

    <div class="foot">{note}</div>
      </section>
    </div>
  {/if}
</div>

{#if undoAsk}
  <div class="overlay" role="alertdialog" aria-modal="true" aria-label="undo the last edit"
       {@attach (element) => confirmDialog(element, () => { undoAsk = false; })}>
    <div class="ucard">
      <div class="ut">Undo the last edit?</div>
      <p class="ul what">{undoWords(undoing)}</p>
      <p class="ul">{note}</p>
      <div class="ub">
        <button class="acc" onclick={undoStep} disabled={busy}>Undo</button>
        <button onclick={() => undoAsk = false} disabled={busy}>Keep everything</button>
      </div>
    </div>
  </div>
{/if}

<style>
.diff-tab { padding: 10px 14px; display: grid; grid-template-columns: minmax(0, 1fr); gap: 10px; align-content: start; container-type: inline-size; }
@container (max-width: 620px) { .diff-work { grid-template-columns: minmax(0, 1fr) !important; } .files { width: auto !important; } }
.diff-work { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 12px; align-items: start; }
.fileview { display: grid; grid-template-columns: minmax(0, 1fr); grid-column: -2 / -1; gap: 10px; align-content: start; min-width: 0; }
.files { display: grid; gap: 4px; width: 220px; }
.file { display: grid; gap: 2px; text-align: left; background: none; border: 1px solid var(--line);
  border-radius: 5px; color: var(--text-2); padding: 5px 8px; cursor: pointer; font: inherit; }
.file.sel { border-color: var(--accent); background: var(--raised); }
.file-path { overflow-wrap: anywhere; }
.file-counts { color: var(--muted); font-size: 11px; }
.error { color: var(--err); font-size: 12px; }
.hunk.focused { border-left: 2px solid var(--accent); padding-left: 6px; }
.head { display: flex; flex-wrap: wrap; gap: 4px 12px; align-items: center; }
.path { color: var(--text); overflow-wrap: anywhere; }
.counts { color: var(--muted); }
.undo { margin-left: auto; padding: 3px 10px; background: none; border: 1px solid var(--line-strong);
  border-radius: 4px; color: var(--text-2); cursor: pointer; font: inherit; font-size: 12px; }
.hunk { border: 1px solid var(--line); border-radius: 6px; overflow: hidden; }
.hh { background: var(--raised); padding: 3px 10px; color: var(--muted); font-size: 11.5px; }
.hl { width: 100%; border-collapse: collapse; }
.modeswitch { display: inline-flex; border: 1px solid var(--line); border-radius: 4px; overflow: hidden; }
.modeswitch button { background: none; border: none; color: var(--text-2); cursor: pointer;
  font: inherit; font-size: 11.5px; padding: 2px 8px; }
.modeswitch button.active { background: var(--raised); color: var(--accent); }
.split { display: grid; grid-template-columns: 1fr 1fr; border-top: 1px solid var(--line); }
.split .pane { min-width: 0; overflow-x: auto; }
.split .pane + .pane { border-left: 1px solid var(--line); }
.pt { background: var(--bg); color: var(--muted); font-size: 10.5px; padding: 2px 8px; }
.hl tr[data-f="+"] .t { background: var(--ok-bg, rgba(80, 200, 120, 0.12)); }
.hl tr[data-f="-"] .t { background: var(--err-bg, rgba(220, 80, 80, 0.10)); }
.hl td { padding: 0 8px; font-size: 12px; line-height: 1.55; }
.hl .t { white-space: pre; }
.hl tr[data-f="pad"] td { background: var(--bg); }
.hl tr[data-f="pad"] .t::after { content: " "; }
.wide { overflow-x: auto; }
.bar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.said { color: var(--text-2); font-size: 12.5px; }
.lead { color: var(--text-2); font-size: 13px; }
.lnk { background: none; border: none; padding: 0; color: var(--acc); cursor: pointer; font: inherit; }
.cbox { display: flex; gap: 8px; margin: 6px 10px; }
.send { background: var(--accent); color: var(--on-accent); border: none; border-radius: 4px;
  padding: 4px 12px; cursor: pointer; font: inherit; font-size: 12px; }
.send:disabled { opacity: .5; cursor: default; }
.n { color: var(--muted); width: 34px; text-align: right; }
.m { color: var(--muted); width: 10px; }
.hb { display: flex; gap: 8px; padding: 4px 10px; border-top: 1px solid var(--line); }
.hb button { background: none; border: none; color: var(--text-2); cursor: pointer;
  font: inherit; font-size: 12px; padding: 2px 4px; }
.hb button:hover, .hb button:focus-visible { background: var(--bg); }
.state { margin-left: auto; color: var(--muted); }
.ci { flex: 1; min-width: 0; background: var(--bg);
  border: 1px solid var(--line-strong); color: var(--text); border-radius: 4px;
  padding: 5px 8px; font: inherit; }
.foot { color: var(--muted); font-size: 11.5px; }
.empty { color: var(--muted); padding: 40px 0; text-align: center; }
.overlay { position: fixed; inset: 0; background: rgba(0,0,0,.35); display: grid;
  place-items: center; z-index: 50; }
.ucard { background: var(--raised); border: 1px solid var(--line-strong);
  border-radius: 8px; padding: 14px 16px; max-width: 520px; }
.ut { font-weight: 600; margin-bottom: 6px; }
.ul { color: var(--muted); font-size: 12px; margin: 6px 0; white-space: pre-wrap; overflow-wrap: anywhere; }
.ul.what { color: var(--text); font-size: 13px; }
.ub { display: flex; gap: 8px; margin-top: 8px; }
.ub .acc { background: var(--accent); color: var(--on-accent); border: none;
  border-radius: 4px; padding: 4px 12px; cursor: pointer; }
.ub button:not(.acc) { background: none; border: 1px solid var(--line-strong);
  border-radius: 4px; color: var(--text-2); cursor: pointer; padding: 4px 12px; }
kbd { background: var(--bg); border: 1px solid var(--line); border-radius: 3px;
  padding: 0 4px; font-size: 10.5px; }
.mono { font-family: var(--mono, monospace); }
</style>
