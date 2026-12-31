<!-- Tabs.svelte — centre header strip: project · chat title (click to rename) ·
chat tab strip · work tabs · Ctrl+K hint (B.2 header). 4.4.1 -->

<script lang="ts">
import { onMount, tick } from "svelte";
import { untrack } from "svelte";
import { fetchApi } from "../lib/api";
import { matchesKey, comboWords } from "../lib/keys";
import WorkTabs from "./WorkTabs.svelte";
import { ui, ensureChatTab, selectChatTab, closeChatTab, cycleChatTab,
  chatTabDomId, chatPanelDomId } from "../lib/state.svelte";

let editing = $state("");
let renaming = $state(false);
let renamePending = $state(false);
let renameError = $state("");
let renameId = $state("");
let authoritativeTitle = $state("");
let { project = "" }: { project?: string } = $props();

// The chat's name shows once: as the title while one chat is open, as its tab
// when there are several (double-click the tab to rename).
const oneTab = $derived(ui.chatTabs.length === 1 && ui.chatTabs[0]!.id === ui.currentChatId);
const namedByTab = $derived(!oneTab && ui.chatTabs.some((tab) => tab.id === ui.currentChatId));

async function chatCompositeKey(e: KeyboardEvent, id: string) {
  if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key) || !ui.chatTabs.length) return;
  e.preventDefault();
  const current = ui.chatTabs.findIndex((tab) => tab.id === id);
  const next = e.key === "Home" ? 0 : e.key === "End" ? ui.chatTabs.length - 1
    : (current + (e.key === "ArrowRight" ? 1 : -1) + ui.chatTabs.length) % ui.chatTabs.length;
  const nextId = ui.chatTabs[next]!.id;
  selectChatTab(nextId);
  await tick();
  document.getElementById(chatTabDomId(nextId))?.focus();
}

function startRename() {
  if (!ui.currentChatId || renamePending) return;
  renameId = ui.currentChatId;
  authoritativeTitle = ui.currentChatTitle;
  editing = authoritativeTitle;
  renameError = "";
  renaming = true;
}

let draggingId = $state("");
function startTabDrag(e: DragEvent, id: string) {
  draggingId = id;
  e.dataTransfer?.setData("application/x-aura-chat-tab", id);
  if (e.dataTransfer) e.dataTransfer.effectAllowed = "move";
}
function allowTabDrop(e: DragEvent) {
  if (e.dataTransfer?.types.includes("application/x-aura-chat-tab")) e.preventDefault();
}
function dropTab(e: DragEvent, targetId: string) {
  const sourceId = e.dataTransfer?.getData("application/x-aura-chat-tab") || draggingId;
  e.preventDefault();
  draggingId = "";
  if (!sourceId || sourceId === targetId) return;
  const from = ui.chatTabs.findIndex((tab) => tab.id === sourceId);
  const to = ui.chatTabs.findIndex((tab) => tab.id === targetId);
  if (from < 0 || to < 0) return;
  const moved = ui.chatTabs[from];
  const remaining = ui.chatTabs.filter((tab) => tab.id !== sourceId);
  const target = remaining.findIndex((tab) => tab.id === targetId);
  remaining.splice(from < to ? target + 1 : target, 0, moved);
  ui.chatTabs = remaining;
}
async function commitRename() {
  if (!renaming || renamePending) return;
  const title = editing.trim();
  if (!title || title === authoritativeTitle) { renaming = false; return; }
  const id = renameId;
  renamePending = true;
  renameError = "";
  try {
    const response = await fetchApi(`/api/v1/chats/${id}/rename`, {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ title }),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok || result?.ok === false) throw new Error(result?.error || `rename failed (HTTP ${response.status})`);
    // The existing mutation route returns only ok; read the session back rather
    // than presenting the requested (possibly normalized) text as authoritative.
    const read = await fetchApi(`/api/v1/chats/${id}`, { headers: { "X-Aura-App": "1" } });
    const chat = await read.json().catch(() => ({}));
    if (!read.ok || typeof chat?.meta?.title !== "string")
      throw new Error(chat?.error || "rename was accepted, but the saved title could not be reloaded");
    ensureChatTab(id, chat.meta.title);
    if (ui.currentChatId === id) ui.currentChatTitle = chat.meta.title;
    renaming = false;
  } catch (error) {
    renameError = error instanceof Error ? error.message : "rename failed";
  } finally {
    renamePending = false;
  }
}
function renameKey(e: KeyboardEvent) {
  if (e.key === "Enter") void commitRename();
  if (e.key === "Escape" && !renamePending) renaming = false;
}

// whatever becomes the current chat (sidebar, hash route, boot
// restore) gets a strip tab; reads are watched, writes aren't (no echo loop).
$effect(() => {
  const id = ui.currentChatId;
  const title = ui.currentChatTitle;
  untrack(() => ensureChatTab(id, title));
});

// Ctrl+Tab / Ctrl+Shift+Tab walk the strip (both ends wrap). Lives here —
// next to the strip it drives — so App's globalKeys stays out of it.
function tabKeys(e: KeyboardEvent) {
  if (ui.chatTabs.length && (matchesKey(e, "Ctrl+Tab") || matchesKey(e, "Ctrl+Shift+Tab"))) {
    cycleChatTab(e.shiftKey);
    e.preventDefault();
  }
}
onMount(() => {
  window.addEventListener("keydown", tabKeys);
  return () => window.removeEventListener("keydown", tabKeys);
});
</script>

<header class="tabs" aria-label="centre tabs">
  <span class="brand">Aura</span>
  <span class="sep">·</span>
  <span class="project">{project}</span>
  <span class="sep">·</span>
  {#if renaming}
    <input class="rename mono" {@attach (el: HTMLInputElement) => { el.focus(); el.select(); }} bind:value={editing} onkeydown={renameKey}
           onblur={commitRename} aria-label="chat title" disabled={renamePending} />
    {#if renameError}<span class="renamefault" role="alert">{renameError}</span>{/if}
  {:else}
    {#if !namedByTab}
    <button class="title" onclick={startRename} title="rename the chat" disabled={!ui.currentChatId}
            aria-label={`${ui.currentChatTitle || "untitled"} — click to rename`}>{ui.currentChatTitle || "untitled"}</button>
    {/if}
    {#if ui.currentChatCopy}
      <span class="copy" title="this chat works in a separate copy of the project — /worktree done when it's finished">copy: {ui.currentChatCopy}</span>
    {/if}
  {/if}
  {#if ui.chatTabs.length}
    <!-- Two lists for screen readers (a tablist holds only tabs), one strip for the
         eye: each ✕ is ordered right after its own tab. -->
    <span class="cstrip" class:solo={oneTab}>
    <span class="ctabs" role="tablist" aria-label="chat tabs" aria-owns={ui.chatTabs.map((tab) => chatTabDomId(tab.id)).join(" ")}>
      {#each ui.chatTabs as t, i (t.id)}
        <button id={chatTabDomId(t.id)} class="ctab" style:order={2 * i} role="tab" aria-selected={ui.currentChatId === t.id}
                tabindex={ui.currentChatId === t.id || (!ui.currentChatId && t.id === ui.chatTabs[0]?.id) ? 0 : -1}
                aria-controls={ui.splitOpen ? `${chatPanelDomId("a")} ${chatPanelDomId("b")}` : chatPanelDomId("a")}
                class:active={ui.currentChatId === t.id}
                class:dragging={draggingId === t.id}
                draggable="true" ondragstart={(e) => startTabDrag(e, t.id)}
                ondragover={allowTabDrop} ondrop={(e) => dropTab(e, t.id)}
                ondragend={() => (draggingId = "")}
                ondblclick={() => { if (ui.currentChatId === t.id) startRename(); }}
                onclick={() => selectChatTab(t.id)} onkeydown={(e) => chatCompositeKey(e, t.id)}
                title={`${t.title || "untitled"} — double-click to rename`}
                aria-label={`chat tab ${t.title || "untitled"}`}>{t.title || "untitled"}</button>
      {/each}
    </span>
    <span class="ctab-actions" role="group" aria-label="chat tab actions">
      {#each ui.chatTabs as t, i (t.id)}
        <button class="ctab-x" style:order={2 * i + 1} class:active={ui.currentChatId === t.id}
                onclick={() => closeChatTab(t.id)}
                ondragover={allowTabDrop} ondrop={(e) => dropTab(e, t.id)}
                aria-controls={chatTabDomId(t.id)}
                aria-label={`close chat tab ${t.title || "untitled"}`}
                title="close tab">✕</button>
      {/each}
    </span>
    </span>
  {/if}
  {#if ui.rail === "chats" && (ui.currentChatId || ui.workTab)}
    <WorkTabs pane="a" outer selected={ui.workTab} onSelect={(t) => (ui.workTab = t as typeof ui.workTab)} />
  {/if}
  <span class="hint">{comboWords("Ctrl+K")} · search</span>
</header>

<style>
.tabs { display: flex; align-items: center; gap: 10px; height: 100%; padding: 0 52px 0 48px;
  border-bottom: 1px solid var(--line); font-size: 13.5px; container-type: inline-size; }
.brand { font: 600 16px/1 var(--display); letter-spacing: -.01em; color: var(--text); }
.sep { color: var(--muted); opacity: .6; }
.brand, .sep { flex: none; }
.project { color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 3ch; }
.title { background: none; border: none; color: var(--text); padding: 4px 8px;
  border-radius: var(--r-ctl); cursor: text; font: inherit; font-weight: 500;
  min-width: 6ch; flex: 0 10 auto; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.copy { color: var(--accent); font-size: 11.5px; border: 1px solid var(--line-strong);
  border-radius: var(--r-ctl); padding: 2px 8px; flex: none; max-width: 24ch; overflow: hidden;
  text-overflow: ellipsis; white-space: nowrap; }
.title:hover { background: var(--hover); }
.title:hover, .title:focus-visible { outline: 1px solid var(--line-strong); }
.rename { background: var(--bg); border: 1px solid var(--line-strong); color: var(--text);
  border-radius: 4px; padding: 2px 4px; font: inherit; }
.cstrip { display: flex; align-items: center; margin-left: 10px; min-width: 0;
  overflow: hidden; flex: 0 10 auto; }
.cstrip.solo { display: none; }
.ctabs, .ctab-actions { display: contents; }
.ctab { background: none;
  border: 1px solid transparent; border-radius: 4px; color: var(--muted);
  min-width: 0; padding: 1px 8px; cursor: pointer; font: inherit;
  font-size: 11.5px; max-width: 26ch; overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap; }
.ctab-x { background: none; border: none; color: var(--muted); cursor: pointer;
  font-size: 10.5px; padding: 1px 6px 1px 4px; margin-right: 4px; }
.ctab:hover, .ctab:focus-within { border-color: var(--line); }
.ctab:hover, .ctab:focus-visible,
.ctab-x:hover, .ctab-x:focus-visible { color: var(--text); }
.ctab.active { border-color: var(--accent); }
.ctab.active, .ctab-x.active { color: var(--accent); }
.hint { margin-left: auto; white-space: nowrap; color: var(--muted); font-size: 12px; }
/* The bottom bar says it too, so a narrow window gives the room to the tabs. */
@container (max-width: 900px) { .hint { display: none; } }
@container (max-width: 640px) { .brand, .project, .sep { display: none; } }
</style>
