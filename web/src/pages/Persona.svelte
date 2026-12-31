<!-- Persona.svelte — the collection: every pblock, whether this chat uses it,
what it learned, and all its lessons. Same engine as /persona in the terminal
(uiapi/persona.py). The personal pblock is always on. Training runs in the chat. -->

<script lang="ts">
import { untrack } from "svelte";
import { Ellipsis } from "@lucide/svelte";
import "../views/library.css";
import Menu from "../shell/Menu.svelte";
import Switch from "../shell/Switch.svelte";
import { fetchApi } from "../lib/api";
import { ui } from "../lib/state.svelte";
import { nav } from "../lib/router";

const { pane = "a" }: { pane?: "a" | "b" } = $props();
const PART = 100;                              // lessons fetched at a time

type Block = { name: string; purpose: string; personal: boolean;
               in_chat: boolean; on: boolean };
type Lesson = { id: string; text: string; worked: boolean; verdict?: string; habit?: boolean;
                when: string; task: string; kind: string; status: string };

let enabled = $state(true);
let blocks = $state<Block[]>([]);
let missing = $state<string[]>([]);
let windowsPart = $state(false), wordsOnly = $state(false);
let ready = $state(false);
let loadFault = $state("");
let find = $state("");
let said = $state<{ at: string; text: string; bad?: boolean } | null>(null);   // at: a pblock's name, or "" = the page
let busy = $state(false);

let open = $state<{ name: string; what: "learned" | "all" } | null>(null);
let rows = $state<Lesson[]>([]);
let total = $state(0);
let reading = $state(false);
let readFault = $state("");
let words = $state("");
let withOld = $state(false);
let picked = $state<Set<string>>(new Set());
let wish = $state("");
let editing = $state<{ id: string; words: string } | null>(null);
let asking = $state<string | null>(null);      // the pblock whose delete is asked
let replacing = $state<{ names: string[]; path: string } | null>(null);
let loadTurn = 0;
let readTurn = 0;
let typing: ReturnType<typeof setTimeout> | undefined;
let loadedChat: string | null = null;
let shownChat: string | undefined;

async function call(u: string, body?: unknown): Promise<any> {
  const r = await fetchApi(u, body === undefined
    ? { headers: { "X-Aura-App": "1" } }
    : { method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
        body: JSON.stringify(body) })
    .catch(() => { throw new Error("Aura isn't answering."); });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d?.error || "That didn't work.");
  return d;
}
const reason = (e: unknown) => e instanceof Error ? e.message : String(e);

async function act(at: string, run: () => Promise<string | void>) {
  if (busy) return;
  busy = true; said = null;
  try { const text = await run(); if (text) said = { at, text }; }
  catch (e) { said = { at, text: reason(e), bad: true }; }
  finally { busy = false; }
}

async function load() {
  const turn = ++loadTurn;
  const cid = ui.currentChatId || "";
  try {
    const d = await call("/api/v1/persona" + (cid ? `?chat=${encodeURIComponent(cid)}` : ""));
    if (turn !== loadTurn) return;
    enabled = d.enabled; blocks = d.blocks ?? []; missing = d.packages_missing ?? []; windowsPart = !!d.windows_part; wordsOnly = !!d.matching_fault;
    loadedChat = cid; loadFault = "";
  } catch (e) {
    if (turn !== loadTurn) return;
    blocks = []; loadFault = reason(e);
  }
  ready = true;
}

function setPersona(on: boolean) {
  void act("", async () => { await call("/api/v1/persona/enabled", { on }); await load(); });
}
function inChat(b: Block, where: "switch" | "discard", on = false) {
  const cid = ui.currentChatId || "";
  if (!cid || loadedChat !== cid) return;
  void act(b.name, async () => {
    await call(`/api/v1/persona/${where}`, where === "switch" ? { chat: cid, name: b.name, on } : { chat: cid, name: b.name });
    if (cid !== ui.currentChatId) return;
    await load();
    if (where === "discard") return "Taken out of this chat. It stays in your collection.";
  });
}
function remove(b: Block) {
  void act("", async () => {
    await call("/api/v1/persona/delete", { name: b.name, confirm: "yes" });
    asking = null;
    if (open?.name === b.name) shut();
    await load();
    return `Deleted ${b.name}.`;
  });
}
function bring(from: { pick: "folder" | "file" } | { path: string; replace: true }) {
  void act("", async () => {
    replacing = null;
    const d = await call("/api/v1/persona/add", from);
    if (d.here) { replacing = { names: d.here, path: d.path }; return; }
    if (!d.added) return;
    await load();
    return `Added ${d.added.join(", ")}.`;
  });
}
function train() {
  const cid = ui.currentChatId || "";
  if (!cid || loadedChat !== cid) return;
  void act("", async () => {
    await call(`/api/v1/chats/${cid}/command`, { line: "/persona train" });
    if (cid === ui.currentChatId) nav("chats", cid);
  });
}

async function read(more = false) {
  const now = open;
  if (!now) return;
  const turn = ++readTurn;
  reading = true; readFault = "";
  const ask = new URLSearchParams({ name: now.name, n: String(PART) });
  if (more) ask.set("from", String(rows.length));
  if (now.what === "learned") ask.set("learned", "1");
  else {
    if (words.trim()) ask.set("q", words.trim());
    if (!withOld) ask.set("retired", "0");
  }
  try {
    const d = await call(`/api/v1/persona/lessons?${ask}`);
    if (turn !== readTurn) return;
    rows = more ? [...rows, ...(d.rows ?? [])] : d.rows ?? [];
    total = d.total ?? rows.length;
    if (d.missing?.length) missing = d.missing;
  } catch (e) {
    if (turn !== readTurn) return;
    readFault = reason(e);
  }
  reading = false;
}
function shut() {
  readTurn++; clearTimeout(typing);
  open = null; rows = []; total = 0; reading = false; readFault = "";
  words = ""; withOld = false; picked = new Set(); wish = ""; editing = null;
}
function show(name: string, what: "learned" | "all") {
  const same = open?.name === name && open.what === what;
  shut();
  if (same) return;
  said = null;
  open = { name, what };
  void read();
}
function search() {
  clearTimeout(typing);
  typing = setTimeout(() => { void read(); }, 250);
}
function tick(id: string) {
  const n = new Set(picked);
  if (!n.delete(id)) n.add(id);
  picked = n;
}
function saveReview(name: string) {
  void act(name, async () => {
    const out = await call("/api/v1/persona/apply", { pblock: name, lessons: [...picked], note: wish });
    if (open?.name !== name) return;
    picked = new Set(); wish = "";
    await read();
    return [out.retired ? `${out.retired} lesson${out.retired === 1 ? "" : "s"} won't be used again.` : "",
            out.taught ? `${name} learned what you wrote.` : ""].filter(Boolean).join(" ");
  });
}
function forget(name: string, r: Lesson) {
  void act(name, async () => {
    const d = await call("/api/v1/persona/forget", { id: r.id, pblock: name });
    if (d?.ok === false) throw new Error("It wasn't forgotten: it isn't there any more.");
    await read();
    return "Forgotten. It won't be used again.";
  });
}
function reword(name: string) {
  const now = editing;
  if (!now) return;
  void act(name, async () => {
    await call("/api/v1/persona/change", now);
    editing = null;
    await read();
    return "Changed.";
  });
}
const about = (r: Lesson) => [
  r.habit || r.kind === "taught by you" ? "" : r.verdict || (r.worked ? "worked" : "didn't work"),
  r.kind === "trained" ? "from training" : r.habit ? "" : r.kind,
  r.when, r.task && r.task !== r.text ? `from: ${r.task}` : "",
  r.status === "retired" ? "not used any more" : "",
].filter(Boolean).join(" · ");

const shown = $derived(blocks.filter((b) => !find.trim()
  || (b.name + " " + b.purpose).toLowerCase().includes(find.trim().toLowerCase())));

$effect(() => {
  const cid = ui.currentChatId || "";
  untrack(() => {
    if (shownChat !== cid) {
      shownChat = cid;
      ready = false; blocks = []; loadFault = ""; said = null; asking = null; replacing = null;
      shut();
    }
    void load();
  });
});
</script>

{#snippet saidAt(at: string)}
  {#if said?.at === at}<div class="sm" class:warn={said.bad} role={said.bad ? "alert" : "status"}>{said.text}</div>{/if}
{/snippet}

<div class="measure library-panel">
  <header class="line">
    <div class="who">
      <h1>Persona</h1>
      <div class="sm">What Aura learned about you and your work, on this computer only.</div>
    </div>
    <Switch on={enabled} label="Persona" disabled={!ready || !!loadFault || busy} change={setPersona} />
  </header>

  {#if !ready}<div class="sm" role="status">Loading…</div>
  {:else if loadFault}
    <div class="sm warn" role="alert">Couldn't load your pblocks. {loadFault}
      <button class="act" onclick={() => { ready = false; void load(); }}>Try again</button></div>
  {:else}
    {#if !enabled}<div class="sm">Persona is off: your pblocks aren't used and don't learn. Your personal one stays on.</div>{/if}
    {#if missing.length}<div class="sm warn">Part of Aura is missing ({missing.join(", ")}), so lessons can't be read. Installing Aura again brings it back.</div>{/if}
    {#if wordsOnly}<div class="sm warn">Your lessons are matched by their words, not by their meaning, so some may be missed.
      <a class="inlink" href="#/settings/advanced">Open Health to see why</a></div>{/if}
    {#if windowsPart}<div class="sm warn">This PC doesn't have the Microsoft Visual C++ Runtime, so your lessons are matched by their words, not by their meaning.
      <a class="inlink" href="#/settings/advanced">Open Health to add it</a></div>{/if}
    <div class="line tools">
      <Menu label="Add a pblock" buttonClass="act strong" float>
        {#snippet button()}Add a pblock{/snippet}
        {#snippet items(close)}
          <button role="menuitem" onclick={() => { close(); bring({ pick: "folder" }); }}>From a folder…</button>
          <button role="menuitem" onclick={() => { close(); bring({ pick: "file" }); }}>From a file or .zip…</button>
        {/snippet}
      </Menu>
      <button class="act" onclick={train} disabled={!enabled || busy || !ui.currentChatId}
              title={ui.currentChatId ? "Aura asks what you work on, then trains them in this chat" : "Open a chat first: Aura trains them there"}>Train new ones</button>
      {#if blocks.length > 7}<input class="find" bind:value={find} aria-label="find a pblock" placeholder="Find a pblock" />{/if}
    </div>
    {#if replacing}
      <div class="reader" role="alertdialog" aria-label="replace a pblock">
        <div class="name">Replace {replacing.names.join(", ")}?</div>
        <div class="sm">{replacing.names.length === 1 ? "It is" : "They are"} already in your collection. What {replacing.names.length === 1 ? "it" : "they"} learned here stays.</div>
        <div class="line">
          <button class="go accb" disabled={busy} onclick={() => bring({ path: replacing!.path, replace: true })}>Replace</button>
          <button class="act" onclick={() => (replacing = null)}>Keep the old</button>
        </div>
      </div>
    {/if}
    {@render saidAt("")}
    {#if !ui.currentChatId && blocks.length > 1}<div class="sm">Open a chat to choose which pblocks it uses.</div>{/if}

    <section aria-label={pane === "b" ? "right pane pblocks" : "pblocks"}>
      {#each shown as b (b.name)}
        <div class="skill block" role="group" aria-label={`pblock ${b.name}`}>
          <div class="line">
            <div class="who">
              <div class="name">{b.personal ? "Personal" : b.name}</div>
              <div class="sm">{b.personal ? "How you like to work. Always on, in every chat."
                : b.purpose === "no description" ? "No description came with it." : b.purpose}</div>
            </div>
            <button class="act" aria-expanded={open?.name === b.name && open.what === "learned"}
                    aria-label={`what ${b.name} learned`} onclick={() => show(b.name, "learned")}>Learned</button>
            <Menu label={`more for ${b.name}`} title="More" buttonClass="act dots" float>
              {#snippet button()}<Ellipsis size={16} />{/snippet}
              {#snippet items(close)}
                <button role="menuitem" onclick={() => { close(); show(b.name, "all"); }}>All lessons</button>
                {#if !b.personal}
                  {#if b.in_chat}<button role="menuitem" onclick={() => { close(); inChat(b, "discard"); }}>Take out of this chat</button>{/if}
                  <button role="menuitem" onclick={() => { close(); asking = b.name; }}>Delete…</button>
                {/if}
              {/snippet}
            </Menu>
            {#if b.personal}<Switch on label="personal pblock, always on" disabled change={() => {}} />
            {:else}<Switch on={b.on && b.in_chat} label={`use ${b.name} in this chat`}
                           disabled={!enabled || busy || !ui.currentChatId} change={(on) => inChat(b, "switch", on)} />{/if}
          </div>
          {@render saidAt(b.name)}
          {#if asking === b.name}
            <div class="reader" role="alertdialog" aria-label={`delete ${b.name}`}>
              <div class="name">Delete {b.name}?</div>
              <div class="sm">Its files and everything it learned are removed, for every chat. This can't be undone.</div>
              <div class="line">
                <button class="act danger" disabled={busy} onclick={() => remove(b)}>Delete</button>
                <button class="act" onclick={() => (asking = null)}>Keep</button>
              </div>
            </div>
          {/if}
          {#if open?.name === b.name}
            <div class="drawer">
              {#if open.what === "all"}
                <div class="line">
                  <input class="find" bind:value={words} oninput={search} placeholder="Search its lessons" aria-label="search lessons" />
                  <label class="sm"><input type="checkbox" bind:checked={withOld} onchange={() => read()} /> also the ones not used any more</label>
                </div>
              {/if}
              {#if readFault}<div class="sm warn" role="alert">Couldn't read its lessons. {readFault}
                <button class="act" onclick={() => read()}>Try again</button></div>
              {:else if reading && !rows.length}<div class="sm" role="status">Reading its lessons…</div>
              {:else if !rows.length}
                <div class="sm">{missing.length ? "Its lessons can't be read (see above)." : words.trim() ? "No lesson has these words."
                  : open.what === "learned" ? (b.personal ? "Nothing yet. Tell Aura how you like things done and it shows up here." : "It hasn't learned anything new yet.") : "It has no lessons yet."}</div>
              {:else}
                {#if open.what === "all"}<div class="sm">{total.toLocaleString()} lesson{total === 1 ? "" : "s"}. Tick the ones it should stop using.</div>{/if}
                <div class="lessonlist">
                  {#each rows as r (r.id)}
                    {#if open.what === "all"}
                      <label class="lesson"><input type="checkbox" checked={picked.has(r.id)} disabled={r.status === "retired"} onchange={() => tick(r.id)} />
                        <span class="who">{r.text}<span class="sm under">{about(r)}</span></span></label>
                    {:else if editing?.id === r.id}
                      <form class="findrow" onsubmit={(e) => { e.preventDefault(); reword(b.name); }}>
                        <input class="find" bind:value={editing.words} aria-label="new words" maxlength="400" />
                        <button class="act strong" disabled={busy || !editing.words.trim()}>Save</button>
                        <button class="act" type="button" onclick={() => (editing = null)}>Cancel</button>
                      </form>
                    {:else}
                      <div class="lesson"><span class="who">{r.text}<span class="sm under">{about(r)}</span></span>
                        {#if r.habit}<button class="act" aria-label={`change: ${r.text}`} onclick={() => (editing = { id: r.id, words: r.text })}>Change</button>{/if}
                        <button class="act" aria-label={`forget: ${r.text}`} disabled={busy} onclick={() => forget(b.name, r)}>Forget</button></div>
                    {/if}
                  {/each}
                  {#if rows.length < total}<button class="act" disabled={reading} onclick={() => read(true)}>{reading ? "Reading…" : "Show more"}</button>{/if}
                </div>
              {/if}
              {#if open.what === "all" && !missing.length}
                <label class="sm" for={`${pane}-wish`}>What should it do instead? It keeps your words as a lesson.</label>
                <textarea id={`${pane}-wish`} bind:value={wish} placeholder="Fix the root cause, even when the change is bigger."></textarea>
                <div class="line"><button class="act strong" disabled={busy || (!picked.size && !wish.trim())} onclick={() => saveReview(b.name)}>
                  Save{picked.size ? ` (${picked.size} ticked)` : ""}</button>
                  <button class="act" onclick={shut}>Close</button></div>
              {/if}
            </div>
          {/if}
        </div>
      {:else}<div class="empty">{find.trim() ? "No pblock has that name." : "No pblocks yet."}</div>
      {/each}
    </section>
  {/if}
</div>

<style>
.inlink { color: var(--text); text-decoration: underline; }
.measure { max-width: 780px; margin: 0 auto; padding: 28px 24px 64px; display: grid; align-content: start; gap: 12px; color: var(--text); }
h1 { margin: 0 0 2px; font: 600 22px/1.3 var(--display); }
.tools { flex-wrap: wrap; }
.drawer { display: grid; gap: 10px; margin-top: 10px; padding: 12px 14px; border: 1px solid var(--line);
  border-radius: var(--r-card); background: var(--raised); }
.lessonlist { display: grid; max-height: 420px; overflow: auto; }
.lessonlist > .act { justify-self: start; margin-top: 8px; }
.lesson { display: flex; align-items: flex-start; gap: 10px; padding: 8px 0; border-top: 1px solid var(--line);
  font-size: 13.5px; line-height: 1.5; }
.lesson:first-child { border-top: none; }
.lesson .who { overflow-wrap: anywhere; }
label.lesson { cursor: pointer; }
label.lesson input { margin-top: 4px; }
.under { display: block; }
textarea { width: 100%; box-sizing: border-box; min-height: 64px; padding: 8px 10px; border: 1px solid var(--line-2);
  border-radius: var(--r-ctl); background: var(--bg); color: var(--text); font: inherit; font-size: 13.5px; resize: vertical; }
.act.danger { color: var(--err); }
:global(.dots) { display: inline-grid; place-items: center; }
</style>
