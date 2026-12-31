<!-- Checkpoints.svelte: the checkpoint list, make-now, restore behind a
confirm card (never restores without a yes). 7.3.2: go back to one of your own
messages, or branch from it, both cards too. Data: GET/POST /checkpoints;
GET /chats/:id; POST /chats/:id/rewind, /fork. -->

<script lang="ts">
import { api, fetchApi } from "../lib/api";
let { chatId = "" }: { chatId?: string } = $props();

type Asked = { seq: number; role: string; by: string | null; text: string; ts: number };
type Row = { id: string; label: string; auto: boolean; bytes: number; ts: number };

let rows = $state<Row[]>([]);
let note = $state("");
let branchId = $state("");
let restoreAsk = $state<Row | null>(null);
let rewindAsk = $state<Asked | null>(null);
let forkAsk = $state<Asked | null>(null);
let asked = $state<Asked[]>([]);             // the person's own messages, newest first
let older = $state<number | null>(null);     // where the page before these starts
let chatGeneration = 0;
let viewedChat = $state("");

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

async function load() {
  const r = await fetchApi(`/api/v1/checkpoints?chat=${encodeURIComponent(chatId)}`, { headers: { "X-Aura-App": "1" } });
  if (r.ok) rows = (await r.json()).list ?? [];
}
$effect(() => { void load(); });
$effect(() => {
  if (viewedChat === chatId) return;
  viewedChat = chatId;
  chatGeneration++;
  note = ""; branchId = ""; restoreAsk = null; rewindAsk = null; forkAsk = null;
  asked = []; older = null;
  void loadAsked();
});

async function loadAsked(before: number | null = null) {
  const request = chatGeneration;
  const sourceChat = chatId;
  if (!sourceChat) return;
  const r = await api<{ messages: Asked[]; more?: boolean }>(`/chats/${sourceChat}?before=${before ?? ""}&limit=500`);
  if (r.error || !r.data?.messages || request !== chatGeneration || sourceChat !== chatId) return;
  const page = r.data.messages;
  const mine = page.filter((m) => m.role === "user" && m.by !== "aura" && m.text?.trim()).reverse();
  asked = before === null ? mine : [...asked, ...mine];
  older = r.data.more && page.length ? Math.min(...page.map((m) => m.seq)) : null;
}

async function make() {
  await fetchApi(`/api/v1/checkpoints`, {
    method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
    body: JSON.stringify({ action: "create", label: "", chat: chatId }),
  });
  await load();
}

async function restore() {
  const target = restoreAsk!;
  const request = chatGeneration;
  const sourceChat = chatId;
  restoreAsk = null;
  try {
    const r = await fetchApi(`/api/v1/checkpoints`, {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ action: "restore", id: target.id, chat: chatId }),
    });
    const d = await r.json().catch(() => ({}));
    if (request !== chatGeneration || sourceChat !== chatId) return;
    note = r.ok && d?.ok !== false ? (d.note ?? "") : String(d?.error || `request failed (${r.status})`);
    if (r.ok) await load();
  } catch (error) {
    if (request === chatGeneration && sourceChat === chatId) note = String(error);
  }
}

async function rewind() {
  const seq = Math.max(0, rewindAsk!.seq - 1);   // the point just before that message
  const request = chatGeneration;
  const sourceChat = chatId;
  rewindAsk = null;
  try {
    const r = await fetchApi(`/api/v1/chats/${sourceChat}/rewind`, {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ seq }),
    });
    const d = await r.json().catch(() => ({}));
    if (request !== chatGeneration || sourceChat !== chatId) return;
    const done = r.ok && d?.ok !== false;
    note = done ? "The chat went back. Your files were not changed." : String(d?.error || `request failed (${r.status})`);
    if (done) await loadAsked();
  } catch (error) {
    if (request === chatGeneration && sourceChat === chatId) note = String(error);
  }
}

async function fork() {
  const seq = Math.max(0, forkAsk!.seq - 1);
  const request = chatGeneration;
  const sourceChat = chatId;
  forkAsk = null;
  try {
    const r = await fetchApi(`/api/v1/chats/${sourceChat}/fork`, {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ seq }),
    });
    const d = await r.json().catch(() => ({}));
    if (request !== chatGeneration || sourceChat !== chatId) return;
    if (r.ok && d?.ok !== false) branchId = d.id ?? "";
    else note = String(d?.error || `request failed (${r.status})`);
  } catch (error) {
    if (request === chatGeneration && sourceChat === chatId) note = String(error);
  }
}

// The engine names its own copies after the command they were made before.
function told(cp: Row): string {
  const before = /^pre-(.+)$/.exec(cp.label);
  if (before) return `Before “${before[1]}” ran`;
  return cp.label || (cp.auto ? "Saved by Aura" : "Saved by you");
}
function size(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  return bytes < 1048576 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1048576).toFixed(1)} MB`;
}
function when(ts: number): string {
  return ts ? new Date(ts * (ts > 1e11 ? 1 : 1000)).toLocaleString() : "";
}
</script>

<div class="ck-tab">
  <div class="head">
    <span class="title">Copies of your files</span>
    <button class="mk" onclick={make}>Make a copy now</button>
  </div>

  {#if !rows.length}
    <div class="empty">No copies yet. Aura saves one before a command that deletes or moves files, or you can make one now.</div>
  {:else}
    <ul class="list" role="list">
      {#each [...rows].reverse() as cp (cp.id)}
        <li class="row">
          <span class="ll" title={cp.id}>{told(cp)}</span>
          <span class="lt">{when(cp.ts)}</span>
          <span class="lb">{size(cp.bytes)}</span>
          <button onclick={() => restoreAsk = cp}>Restore</button>
        </li>
      {/each}
    </ul>
  {/if}

  <div class="steps">
    <span class="title">Go back in this chat</span>
    <span class="cl">Pick one of your messages. The chat returns to just before you sent it.</span>
    {#if asked.length}
      <ul class="list" role="list" aria-label="your messages">
        {#each asked as m (m.seq)}
          <li class="row asked">
            <span class="ll said" title={m.text}>{m.text}</span>
            <span class="lt">{when(m.ts)}</span>
            <button class="rw" aria-label={`Go back to before: ${m.text.slice(0, 60)}`} onclick={() => rewindAsk = m}>Go back</button>
            <button class="fk" aria-label={`New chat from here, before: ${m.text.slice(0, 60)}`} onclick={() => forkAsk = m}>New chat from here</button>
          </li>
        {/each}
      </ul>
    {:else}
      <div class="empty">No messages in this chat yet.</div>
    {/if}
    {#if older !== null}<button class="mk" onclick={() => loadAsked(older)}>Show older messages</button>{/if}
    {#if note}<div class="note" role="note">{note}</div>{/if}
    {#if branchId}<div class="note">New chat made: <a href={`#/chats/${branchId}`}>open it</a></div>{/if}
  </div>
</div>

{#if restoreAsk}
  <div class="overlay" role="alertdialog" aria-modal="true" aria-label="restore checkpoint"
       {@attach (element) => confirmDialog(element, () => { restoreAsk = null; })}>
    <div class="card">
      <div class="ct">Restore the copy from {when(restoreAsk.ts)}?</div>
      <p class="cl">Every file in the copy comes back as it was then, over the one you have now. Files made since stay.</p>
      <div class="cb">
        <button class="acc" onclick={restore}>Restore</button>
        <button onclick={() => restoreAsk = null}>Leave it</button>
      </div>
    </div>
  </div>
{/if}

{#if rewindAsk}
  <div class="overlay" role="alertdialog" aria-modal="true" aria-label="go back in this chat"
       {@attach (element) => confirmDialog(element, () => { rewindAsk = null; })}>
    <div class="card">
      <div class="ct">Go back to before this message?</div>
      <p class="said">{rewindAsk.text}</p>
      <p class="cl">That message and everything after it leave the chat; Aura keeps a full copy. Your files stay as they are now.</p>
      <div class="cb">
        <button class="acc" onclick={rewind}>Go back</button>
        <button onclick={() => rewindAsk = null}>Stay</button>
      </div>
    </div>
  </div>
{/if}

{#if forkAsk}
  <div class="overlay" role="alertdialog" aria-modal="true" aria-label="new chat from a message"
       {@attach (element) => confirmDialog(element, () => { forkAsk = null; })}>
    <div class="card">
      <div class="ct">Start a new chat from here?</div>
      <p class="said">{forkAsk.text}</p>
      <p class="cl">This chat stays as it is. The new one holds everything up to just before that message.</p>
      <div class="cb">
        <button class="acc" onclick={fork}>New chat</button>
        <button onclick={() => forkAsk = null}>Cancel</button>
      </div>
    </div>
  </div>
{/if}

<style>
.ck-tab { padding: 10px 14px; display: grid; grid-template-columns: minmax(0, 1fr); gap: 10px; align-content: start; }
.head { display: flex; gap: 12px; align-items: center; }
.title { font-weight: 600; }
.mk { margin-left: auto; background: none; border: 1px solid var(--line-strong);
  border-radius: 4px; color: var(--text-2); cursor: pointer; font: inherit; font-size: 12px; padding: 3px 10px; }
.list { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: minmax(0, 1fr); gap: 4px; }
.row { display: flex; gap: 10px; align-items: center; border: 1px solid var(--line);
  border-radius: 6px; padding: 4px 10px; }
.row button { background: none; border: 1px solid var(--line-strong); border-radius: 4px;
  color: var(--text-2); cursor: pointer; font: inherit; font-size: 12px; padding: 3px 10px; margin-left: auto; }
.ll { color: var(--text); }
.lt, .lb { color: var(--muted); font-size: 11.5px; }
.steps { display: grid; grid-template-columns: minmax(0, 1fr); gap: 6px; border-top: 1px solid var(--line); padding-top: 8px; }
.asked .lt { margin-left: auto; white-space: nowrap; }
.asked button { margin-left: 0; white-space: nowrap; }
.asked .ll { min-width: 0; }
.said { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rw, .fk { background: none; border: 1px solid var(--line-strong); border-radius: 4px;
  color: var(--text-2); cursor: pointer; font: inherit; font-size: 12px; }
.note { color: var(--muted); font-size: 11.5px; }
.empty { color: var(--muted); padding: 30px 0; text-align: center; }
.overlay { position: fixed; inset: 0; background: rgba(0,0,0,.35); display: grid;
  place-items: center; z-index: 50; }
.card { background: var(--raised); border: 1px solid var(--line-strong);
  border-radius: 8px; padding: 14px 16px; max-width: 520px; }
.ct { font-weight: 600; margin-bottom: 6px; }
.cl { color: var(--muted); font-size: 11.5px; margin: 6px 0; }
.cb { display: flex; gap: 8px; margin-top: 8px; }
.cb .acc { background: var(--accent); color: var(--on-accent); border: none;
  border-radius: 4px; padding: 4px 12px; cursor: pointer; }
.cb button:not(.acc) { background: none; border: 1px solid var(--line-strong);
  border-radius: 4px; color: var(--text-2); cursor: pointer; padding: 4px 12px; }
.mono { font-family: var(--mono, monospace); }
</style>
