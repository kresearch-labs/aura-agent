<!-- SidebarChats.svelte — the chats of every project of this profile. Click
opens one; "…" on a row pins, renames, archives or deletes it, also in another
project; a mark says it works, waits for you, or has an answer you haven't seen. -->

<script lang="ts">
import { fetchApi } from "../lib/api";
import { onMount, tick } from "svelte";
import { ui, ensureChatTab, closeChatTab } from "../lib/state.svelte";
import { nav, newChat } from "../lib/router";
import { places, loadProjects, openProject, openFolder, moveProject, forgetProject, type Project } from "../lib/places.svelte";
import OpenFolder from "./OpenFolder.svelte";
import Menu from "./Menu.svelte";
import { Archive, ArchiveRestore, ChevronRight, Ellipsis, Folder, FolderPlus, FolderSearch, MessageCircle,
  Pencil, Pin, PinOff, Plus, Trash2, Undo2 } from "@lucide/svelte";

type ChatRow = { id: string; title: string; outcome: string | null; model: string;
                 pinned: boolean; archived: boolean; updated: number;
                 deleted?: boolean; deleted_ts?: number; days_left?: number;
                 working?: boolean; asks?: boolean; fresh?: boolean; found?: string;
                 project_id?: string };   // set when the chat works in another project

let chats = $state<ChatRow[]>([]);
let query = $state("");
let trash = $state("");
let loading = $state(true);
let err = $state<string | null>(null);
let loadGeneration = 0;
let actionFault = $state("");
let asking = $state<ChatRow | null>(null);           // delete a chat that still works?
let dropping = $state<Project | null>(null);         // remove a project whose folder is gone?
let undo = $state<{ text: string; row: ChatRow; action: string; body: object } | null>(null);
let undoTimer: ReturnType<typeof setTimeout> | undefined;

// Chats sit under the project they work in, newest first; the open project
// leads.
let folded = $state<string[]>([]);
const flip = (list: string[], id: string) => list.includes(id) ? list.filter((x) => x !== id) : [...list, id];

function chatTime(ts: number): string {
  if (!ts || ts <= 0) return "";
  const date = new Date(ts * 1000);
  const time = date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  // Absolute date is always present, including today; relative buckets stay
  // grouping aids, never the only temporal information (target 06).
  return `${date.toLocaleDateString([], { day: "numeric", month: "short",
    year: "numeric" })} · ${time}`;
}

/** The row's own short date: the time today, else the day. */
function shortTime(ts: number): string {
  if (!ts || ts <= 0) return "";
  const date = new Date(ts * 1000), now = new Date();
  if (date.toDateString() === now.toDateString())
    return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return date.toLocaleDateString([], { day: "numeric", month: "short",
    ...(date.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }) });
}

const narrowed = $derived(query.trim() !== "" || trash !== "");
const grouped = $derived.by(() => {
  const here = places.projects.find((p) => p.here)?.id ?? "";
  const homes: Project[] = places.projects.length ? places.projects
    : [{ id: "", name: "", folder: "", missing: false, here: true }];
  const known = new Set(homes.map((p) => p.id));
  const strays = [...new Set(chats.map((c) => c.project_id).filter((id): id is string => !!id && !known.has(id)))]
    .map((id): Project => ({ id, name: id, folder: "", missing: false, here: false }));
  return [...homes, ...strays].map((project) => ({ project, rows: chats
    .filter((c) => (c.project_id || here) === project.id)
    .sort((a, b) => Number(b.pinned) - Number(a.pinned) || b.updated - a.updated) }))
    .filter((g) => g.rows.length || (!narrowed && (g.project.here || g.project.folder)));
});

export async function load() {
  const generation = ++loadGeneration;
  const requestedQuery = query;
  const requestedTrash = trash;
  loading = !chats.length;               // a refresh keeps the list in place
  err = null;
  try {
    const p = new URLSearchParams({ all: "1" });
    if (requestedQuery) p.set("q", requestedQuery);
    if (requestedTrash) p.set(requestedTrash, "1");
    const r = await fetchApi(`/api/v1/chats?${p}`, { headers: { "X-Aura-App": "1" } });
    const data = await r.json().catch(() => ({}));
    if (generation !== loadGeneration || requestedQuery !== query || requestedTrash !== trash) return;
    if (!r.ok) {
      const reason = typeof data?.error === "string" ? data.error : "couldn't load chats";
      throw new Error(`${reason} (${r.status})`);
    }
    const all = data.chats || [];
    chats = all.filter((c: ChatRow) => {
      if (requestedTrash === "trash") return c.deleted === true;
      if (requestedTrash === "archived") return c.archived && !c.deleted;
      return !c.archived && !c.deleted;
    });
    err = null;
    // A project made or moved in another window
    if (places.projects.length && chats.some((c) => c.project_id && !places.projects.some((p) => p.id === c.project_id)))
      void loadProjects();
  } catch (e) {
    if (generation === loadGeneration && requestedQuery === query && requestedTrash === trash) {
      err = e instanceof Error ? e.message : String(e);
    }
  } finally {
    if (generation === loadGeneration) loading = false;
  }
}

function refresh() { void load(); }
let typing: ReturnType<typeof setTimeout> | undefined;
function search() { clearTimeout(typing); typing = setTimeout(refresh, 150); }

function open(c: ChatRow) {
  if (c.project_id) {
    void openProject({ id: c.project_id, name: places.projects.find((p) => p.id === c.project_id)?.name ?? "it" },
      `#/chats/${c.id}`);
    return;
  }
  ui.rail = "chats";
  ui.currentChatId = c.id; ui.currentChatTitle = c.title;
  const cur = window.location.hash;
  const want = `#/chats/${c.id}`;
  if (cur !== want) window.location.hash = want;
}


async function putAction(c: ChatRow, action: string, body: object = {}): Promise<boolean> {
  actionFault = "";
  let fault = "";
  try {
    const r = await fetchApi(`/api/v1/chats/${c.id}/${action}`, {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify(c.project_id ? { ...body, project: c.project_id } : body) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok || d?.ok === false) fault = d?.error || `that didn't work (${r.status})`;
  } catch { fault = "Aura didn't answer. Try again."; }
  if (fault) actionFault = `${c.title || "(untitled)"}: ${fault}`;
  await load();
  return !fault;
}
function offerUndo(text: string, row: ChatRow, action: string, body: object = {}) {
  clearTimeout(undoTimer);
  undo = { text, row, action, body };
  undoTimer = setTimeout(() => { undo = null; }, 10_000);
}
async function takeBack() {
  const back = undo;
  undo = null;
  if (back) await putAction(back.row, back.action, back.body);
}
async function remove(c: ChatRow, sure = false) {
  if (c.working && !sure) { asking = c; return; }
  asking = null;
  if (!await putAction(c, "delete")) return;
  if (!c.project_id) {
    closeChatTab(c.id);
    if (ui.currentChatId === c.id) newChat();
  }
  offerUndo("Moved to the trash", c, "restore");
}
async function archive(c: ChatRow) {
  if (await putAction(c, "archive", { on: !c.archived }) && !c.archived)
    offerUndo("Archived", c, "archive", { on: false });
}
async function dropProject() {
  const gone = dropping;
  dropping = null;
  if (gone && await forgetProject(gone.id)) await load();
}

// The list follows the work: this project tells at once, the others are asked
// now and then while the window is looked at.
let followed = 0;
$effect(() => {
  const at = ui.chatsGen;
  if (at === followed) return;
  followed = at;
  const wait = setTimeout(refresh, 250);
  return () => clearTimeout(wait);
});

// A chat that was just made or renamed shows up without a reload.
let shownChat = "";
$effect(() => {
  const now = `${ui.currentChatId}:${ui.currentChatTitle}`;
  if (shownChat && now !== shownChat && ui.currentChatId) refresh();
  shownChat = now;
});

function newIn(p: Project) { if (p.here) newChat(); else void openProject(p); }
function notesOf(p: Project) {
  if (p.here) nav("projects"); else void openProject(p, "#/projects");
}

onMount(() => {
  void loadProjects();
  void load();
  const look = () => { if (!document.hidden && places.projects.length > 1) { void loadProjects(); refresh(); } };
  const every = setInterval(look, 20_000);
  window.addEventListener("focus", look);
  return () => {
    loadGeneration++;
    clearInterval(every); clearTimeout(typing); clearTimeout(undoTimer);
    window.removeEventListener("focus", look);
  };
});

let renaming: string | null = $state(null);
let editTitle = $state("");
let originalTitle = "";
let renameError = $state("");
let renamePending = $state(false);
let renameInput = $state<HTMLInputElement | null>(null);

async function closeRename(id: string) {
  if (renaming !== id) return;
  renaming = null;
  await tick();
  if (renaming !== null) return;
  const active = document.activeElement;
  if (active !== null && active !== document.body) return;
  document.getElementById(`chat-more-${id}`)?.querySelector("button")?.focus();
}

async function startRename(c: ChatRow) {
  if (renaming !== null || renamePending) return;
  renaming = c.id; editTitle = c.title; originalTitle = c.title; renameError = "";
  await tick();
  if (renaming === c.id && !renamePending) renameInput?.focus();
}
async function commitRename() {
  const id = renaming;
  if (!id || renamePending) return;
  const name = editingTitle().trim();
  if (!name || name === originalTitle) {
    if (renaming === id) await closeRename(id);
    return;
  }
  const row = chats.find((c) => c.id === id);
  const editor = renameInput;
  const restoreFocus = document.activeElement === editor;
  renamePending = true;
  renameError = "";
  try {
    const response = await fetchApi(`/api/v1/chats/${id}/rename`, {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ title: name, ...(row?.project_id ? { project: row.project_id } : {}) }),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok || result?.ok === false)
      throw new Error(result?.error || `rename failed (HTTP ${response.status})`);
    if (!row?.project_id) {
      // The rename route acknowledges the mutation; its detail route supplies
      // the canonical title after any server-side normalization.
      const read = await fetchApi(`/api/v1/chats/${id}`, { headers: { "X-Aura-App": "1" } });
      const saved = await read.json().catch(() => ({}));
      if (!read.ok || typeof saved?.meta?.title !== "string")
        throw new Error(saved?.error || "rename was accepted, but the saved title could not be reloaded");
      if (ui.chatTabs.some((t) => t.id === id)) ensureChatTab(id, saved.meta.title);
      if (ui.currentChatId === id) ui.currentChatTitle = saved.meta.title;
    }
    await load();
    if (renaming === id) await closeRename(id);
  } catch (error) {
    renameError = error instanceof Error ? error.message : "rename failed";
  } finally {
    renamePending = false;
    if (restoreFocus && renaming === id) {
      await tick();
      const active = document.activeElement;
      if (renaming === id && renameInput === editor &&
          (active === null || active === document.body || active === editor)) editor?.focus();
    }
  }
}
function editingTitle() { return editTitle; }
function renameKey(e: KeyboardEvent) {
  if (e.key === "Enter") void commitRename();
  if (e.key === "Escape" && !renamePending && renaming) {
    const id = renaming;
    void closeRename(id);
  }
}
</script>

<div class="vhead">
  <input class="search" bind:value={query} oninput={search} placeholder="Search chats" aria-label="search chats" />
  <div class="filter-row">
    <button class:active={trash === ""} onclick={() => { trash = ""; refresh(); }}>current</button>
    <button class:active={trash === "archived"} onclick={() => { trash = "archived"; refresh(); }}>archived</button>
    <button class:active={trash === "trash"} onclick={() => { trash = "trash"; refresh(); }}>trash</button>
  </div>
  <button class="new" onclick={newChat}>+ New chat</button>
</div>

{#if undo}
  <div class="say" role="status"><span>{undo.text}</span><button onclick={takeBack}><Undo2 size={14} />Undo</button></div>
{/if}
{#if actionFault}
  <div class="say bad" role="alert"><span>{actionFault}</span><button onclick={() => (actionFault = "")}>Dismiss</button></div>
{/if}
{#if asking}
  <div class="ask" role="alertdialog" aria-label="delete a working chat">
    <div>Aura is still working in “{asking.title || "(untitled)"}”. Stop it and move the chat to the trash?</div>
    <span><button class="main" onclick={() => { if (asking) void remove(asking, true); }}>Stop and delete</button>
      <button onclick={() => (asking = null)}>Keep it</button></span>
  </div>
{/if}
{#if dropping}
  <div class="ask" role="alertdialog" aria-label={`remove ${dropping.name} from the list`}>
    <div>Remove “{dropping.name}” from the list? Its chats and notes move to Aura's trash folder.</div>
    <span><button class="main" onclick={dropProject}>Remove</button><button onclick={() => (dropping = null)}>Cancel</button></span>
  </div>
{/if}
{#if loading}
  <div class="rowdim">Loading…</div>
{:else if err}
  <div class="rowdim" role="alert">{err}</div>
{:else}
  {#if places.opening}<div class="rowdim" role="status">Opening {places.opening}…</div>{/if}
  {#each grouped as g (g.project.id)}
    {@const shut = !narrowed && folded.includes(g.project.id)}
    {#if g.project.name}
      <div class="project" role="group" aria-label={`project ${g.project.name}`}>
        <button class="fold" class:open={!shut} aria-expanded={!shut}
                aria-label={`${shut ? "show" : "hide"} the chats of ${g.project.name}`}
                onclick={() => (folded = flip(folded, g.project.id))}><ChevronRight size={14} /></button>
        <button class="pname" class:here={g.project.here} disabled={g.project.missing}
                title={g.project.missing ? `folder not found: ${g.project.folder}` : `${g.project.folder || "Chats without a project folder"} — open its page`}
                aria-label={`open the page of ${g.project.name}`} onclick={() => notesOf(g.project)}>
          {#if g.project.folder}<Folder size={14} />{:else}<MessageCircle size={14} />{/if}
          <span>{g.project.name}</span>{#if g.project.missing}<em>folder not found</em>{/if}
        </button>
        {#if !g.project.missing}<button class="padd" title="New chat here" aria-label={`new chat in ${g.project.name}`}
                onclick={() => newIn(g.project)}><Plus size={14} /></button>
        {:else}<Menu float label={`more for ${g.project.name}`} buttonClass="padd-more">
          {#snippet button()}<Ellipsis size={14} />{/snippet}
          {#snippet items(close)}
            <button role="menuitem" onclick={async () => { close(); if (await moveProject(g.project.id)) await load(); }}><FolderSearch size={16} />Choose its new place…</button>
            <button role="menuitem" onclick={() => { close(); dropping = g.project; }}><Trash2 size={16} />Remove from the list</button>
          {/snippet}
        </Menu>{/if}
      </div>
    {/if}
    {#if !shut}
      {#each g.rows as c (c.id)}
        <div class="chatrow" class:pinned={c.pinned} class:archived={c.archived}
             role="group" aria-label={`${c.title || "(untitled)"}`}>
          {#if renaming === c.id}
            <input class="title-edit mono" bind:this={renameInput} bind:value={editTitle}
                   onkeydown={renameKey} onblur={commitRename} aria-label="rename the chat"
                   disabled={renamePending} />
            {#if renameError}<span class="renamefault" role="alert">{renameError}</span>{/if}
          {:else}
            <button type="button" class="chatopen" class:now={ui.currentChatId === c.id && ui.rail === "chats"} onclick={() => open(c)}
                    title={[c.title || "(untitled)", chatTime(c.updated), c.model].filter(Boolean).join("\n")}>
              <span class="sr-only">open chat:</span>
              <span class="rowline">
                {#if c.asks}<span class="mark asks" title="waits for your answer"><span class="sr-only">waits for your answer:</span></span>
                {:else if c.working}<span class="mark works" title="working"><span class="sr-only">working:</span></span>
                {:else if c.fresh && !(ui.currentChatId === c.id && ui.rail === "chats")}<span class="mark fresh" title="a new answer you haven't seen"><span class="sr-only">new answer:</span></span>{/if}
                <span class="title">{c.title || "(untitled)"}</span>
                {#if c.outcome}<span class="outcome" title="outcome">{c.outcome === "proven" ? "✓" : "…"}</span>{/if}
                {#if c.pinned}<span class="pin" title="pinned"><Pin size={12} /></span>{/if}
                {#if c.deleted && typeof c.days_left === "number"}
                  <span class="ttd" title="until the trash empties itself">{c.days_left}d left</span>
                {/if}
                {#if c.updated}<span class="when">{shortTime(c.updated)}</span>{/if}
              </span>
              {#if c.found}<span class="found">{c.found}</span>{/if}
            </button>
            <div class="rowbtns" id={`chat-more-${c.id}`}>
              <Menu float label={`more for ${c.title || "(untitled)"}`} title="More" buttonClass="more-btn">
                {#snippet button()}<Ellipsis size={16} />{/snippet}
                {#snippet items(close)}
                  {#if c.deleted}
                    <button role="menuitem" onclick={() => { close(); void putAction(c, "restore"); }}><ArchiveRestore size={16} />Restore</button>
                  {:else}
                    <button role="menuitem" onclick={() => { close(); void putAction(c, "pin", { on: !c.pinned }); }}>{#if c.pinned}<PinOff size={16} />Unpin{:else}<Pin size={16} />Pin{/if}</button>
                    <button role="menuitem" onclick={() => { close(); void startRename(c); }}><Pencil size={16} />Rename</button>
                    <button role="menuitem" onclick={() => { close(); void archive(c); }}>{#if c.archived}<ArchiveRestore size={16} />Unarchive{:else}<Archive size={16} />Archive{/if}</button>
                    <hr />
                    <button role="menuitem" onclick={() => { close(); void remove(c); }}><Trash2 size={16} />Delete</button>
                  {/if}
                {/snippet}
              </Menu>
            </div>
          {/if}
        </div>
      {/each}
    {/if}
  {/each}
  {#if !narrowed}
    <button class="more openf" disabled={!!places.opening} onclick={() => openFolder()}><FolderPlus size={14} />Open a folder…</button>
    <OpenFolder />
  {/if}
  {#if chats.length === 0}
    <div class="rowdim">{query.trim() ? `Nothing found for “${query.trim()}”` : trash === "trash" ? "The trash is empty"
      : trash === "archived" ? "No archived chats" : "No chats yet. Start one above"}</div>
  {/if}
{/if}


<style>
/* Teams look: soft search field, segmented filter, quiet rows. */
.vhead { display: grid; gap: 8px; margin-bottom: 10px; }
.search { height: 32px; padding: 0 10px; background: var(--raised-2); border: 1px solid transparent;
  color: var(--text); border-radius: var(--r-ctl); font: inherit; font-size: 13px; }
.search::placeholder { color: var(--muted); }
.search:focus { border-color: var(--line-2); outline: none; }
.filter-row { display: flex; gap: 2px; padding: 2px; border-radius: 8px; background: var(--raised-2); }
.filter-row button { flex: 1; background: transparent; color: var(--muted); border: none;
  border-radius: var(--r-ctl); padding: 4px 8px; font-size: 12.5px; cursor: pointer;
  transition: background var(--t-fast) var(--ease), color var(--t-fast) var(--ease); }
.filter-row button:hover { color: var(--text); }
.filter-row button.active { color: var(--text); background: var(--sheet); box-shadow: var(--shadow); }
.filter-row button { text-transform: capitalize; }
.new { height: 34px; background: var(--acc); color: var(--on-acc); border: none; font-weight: 600;
  border-radius: var(--r-ctl); cursor: pointer; font: inherit; font-size: 13.5px;
  transition: filter var(--t-fast) var(--ease); }
.new:hover { filter: brightness(1.08); }
.chatrow { position: relative; padding: 6px 8px 6px 24px; border-radius: var(--r-ctl); cursor: pointer; border: 1px solid transparent;
  transition: background var(--t-fast) var(--ease); }
.chatrow:hover, .chatrow:focus-within { background: var(--hover); }
.chatopen { width: 100%; padding: 0; border: none; background: none; color: inherit;
            font: inherit; font-size: 13.5px; text-align: left; cursor: pointer; border-radius: var(--r-ctl); }
.chatopen:focus-visible { outline: 2px solid var(--acc); outline-offset: 2px; }
.rowline { display: flex; gap: 8px; align-items: center; }
.rowline .title { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.when { color: var(--text-2); font-size: 11.5px; white-space: nowrap; }
.chatrow:has(.now) { background: var(--press); }
.rowbtns { position: absolute; right: 4px; top: 4px; opacity: 0; border-radius: var(--r-ctl); background: var(--raised); }
.chatrow:hover .rowbtns, .chatrow:focus-within .rowbtns, .rowbtns:has([aria-expanded="true"]) { opacity: 1; }
.chatrow:hover .rowline, .chatrow:focus-within .rowline { padding-right: 24px; }
.chatrow :global(.more-btn), .project :global(.padd-more) { display: grid; place-items: center; width: 24px; height: 24px; padding: 0;
  border: none; border-radius: var(--r-ctl); background: none; color: var(--text-2); cursor: pointer; }
.chatrow :global(.more-btn:hover), .project :global(.padd-more:hover) { color: var(--text); background: var(--hover); }
.mark { flex: none; width: 8px; height: 8px; margin-left: -14px; margin-right: -2px; border-radius: 50%; background: var(--acc); }
.mark.asks { background: var(--warn); }
.mark.works { background: none; border: 2px solid var(--acc); border-right-color: transparent; animation: turn 1s linear infinite; }
@keyframes turn { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .mark.works { animation: none; } }
.pin { display: grid; color: var(--muted); }
.found { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--muted); font-size: 12px; }
.say, .ask { margin-bottom: 8px; padding: 8px 10px; border-radius: var(--r-ctl); background: var(--raised-2); color: var(--text); font-size: 12.5px; }
.say { display: flex; align-items: center; justify-content: space-between; gap: 8px; overflow-wrap: anywhere; }
.say.bad { color: var(--err); }
.say button { display: flex; align-items: center; gap: 4px; flex: none; border: none; background: none; color: var(--acc); font: inherit; font-weight: 600; cursor: pointer; }
.ask, .ask span { display: grid; gap: 8px; }
.ask span { display: flex; flex-wrap: wrap; }
.ask button { padding: 5px 10px; border: 1px solid var(--line-2); border-radius: var(--r-ctl); background: none; color: var(--text); font: inherit; cursor: pointer; }
.ask button.main { border-color: transparent; background: var(--acc); color: var(--on-acc); font-weight: 600; }
.rowdim { padding: 10px; color: var(--muted); font-size: 12.5px; }
.project { display: flex; align-items: center; margin: 12px 0 2px; }
.project button { background: none; border: none; color: var(--text-2); font: inherit; cursor: pointer; border-radius: var(--r-ctl); }
.project button:hover:not(:disabled) { color: var(--text); background: var(--hover); }
.fold, .padd { display: grid; place-items: center; width: 24px; height: 26px; padding: 0; flex: none; }
.fold :global(svg) { transition: transform var(--t-fast) var(--ease); }
.fold.open :global(svg) { transform: rotate(90deg); }
.padd { opacity: 0; }
.project:hover .padd, .project:focus-within .padd { opacity: 1; }
.pname { flex: 1; min-width: 0; display: flex; align-items: center; gap: 6px; height: 26px; padding: 0 4px;
  font-size: 13px !important; font-weight: 500 !important; text-align: left; }
.pname span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pname.here { color: var(--text); }
.pname em { color: var(--warn); font-size: 11.5px; font-style: normal; font-weight: 400; white-space: nowrap; }
.more { display: flex; align-items: center; gap: 6px; padding: 6px 8px; border: none; border-radius: var(--r-ctl);
  background: none; color: var(--muted); font: inherit; font-size: 12.5px; cursor: pointer; }
.more:hover:not(:disabled) { color: var(--text); background: var(--hover); }
.openf { margin-top: 12px; }
.ttd { color: var(--warn); font-size: 11px; white-space: nowrap; }
.title-edit { width: 100%; background: var(--bg); border: 1px solid var(--line-strong); color: var(--text); border-radius: 4px; padding: 2px 4px; font: inherit; }
</style>
