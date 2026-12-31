<!-- LibrarySkills.svelte — your skills, Aura's own, and public ones to add.
Every skill can be read here before it is trusted, and turned on or off. -->
<script lang="ts">
import "./library.css";
import Switch from "../shell/Switch.svelte";
import { ui } from "../lib/state.svelte";
import { newChat } from "../lib/router";

type Post = (url: string, body: any, preview?: boolean) => Promise<any>;
let { skills, aside, note, ready, get, post, reload, review }: {
  skills: any[]; aside: string[]; note: string; ready: boolean;
  get: (url: string) => Promise<any>; post: Post; reload: () => Promise<void>;
  review: (title: string, detail: string, run: () => Promise<any>) => void;
} = $props();

const API = "/api/v1/library";
let words = $state("");
let hits = $state<any[]>([]);
let notes = $state<string[]>([]);
let finding = $state(false);
let open = $state("");                 // the skill being read
let text = $state<any | null>(null);
let checked = $state<any | null>(null);
let source = $state("");
let plugin = $state<any | null>(null);
let pluginNote = $state<any | null>(null);
let pluginBusy = $state(false);

const own = (s: any) => s.source === "built-in" || s.source === "builtin";
const fits = (s: any) => !words.trim()
  || `${s.name} ${s.desc ?? ""}`.toLowerCase().includes(words.trim().toLowerCase());
const yours = $derived(skills.filter((s) => !own(s) && fits(s)));
const everyday = $derived(skills.filter((s) => own(s) && s.everyday && fits(s)));
const rest = $derived(skills.filter((s) => own(s) && !s.everyday && fits(s)));

async function find() {
  if (!words.trim() || finding) return;
  finding = true; notes = []; hits = [];
  const d = await get(`${API}/find?q=${encodeURIComponent(words.trim())}`);
  if (d.ok) {
    hits = d.data.hits ?? [];
    notes = d.data.notes ?? (d.data.note ? [d.data.note] : []);
  } else notes = [`Couldn't search the public skills: ${d.error}`];
  finding = false;
}
async function read(name: string) {
  if (open === name) { open = ""; return; }
  open = name; text = null; checked = null;
  const d = await get(`${API}/skills/read?name=${encodeURIComponent(name)}`);
  if (open !== name) return;
  text = d.ok ? d.data : { texts: [], others: [], error: d.error };
}
async function flip(s: any, on: boolean) {
  const r = await post(`${API}/skills/switch`, { name: s.name, on });
  if (r?.ok) await reload();
}
function trust(s: any) {
  if (open !== s.name) void read(s.name);
  review(`Trust ${s.name}?`,
    "Aura will follow this skill's instructions. Its text is open below: read it first. If the skill changes later, Aura asks you again.",
    () => post(`${API}/skills/trust`, { name: s.name, trusted: true }));
}
function use(s: any) { ui.fillNext = `/${s.name} `; newChat(); }
function add(hit: any) {
  review(`Add ${hit.name}?`,
    `${hit.repo}/${hit.folder} · ${hit.description || "no description"}\nLicence: ${hit.license || hit.licence || "not stated"}\nIt is downloaded when you continue. Aura doesn't use it until you have read it and pressed Trust.`,
    async () => {
      const r = await post(`${API}/add`, { repo: hit.repo, folder: hit.folder });
      if (r?.ok) { words = ""; hits = []; notes = []; void read(r.name || hit.name); }
      return r;
    });
}
async function lookAtPlugin(from: string) {
  if (pluginBusy) return;
  pluginBusy = true; pluginNote = null;
  try {
    const r = await post(`${API}/skills/import`, from ? { source: from } : {}, true);
    if (r?.preview) { plugin = r.preview; source = r.preview.source || from; }
    else if (!r?.cancelled) pluginNote = { ok: false, error: r?.error || "Couldn't look at that folder" };
  } finally { pluginBusy = false; }
}
async function importPlugin() {
  if (!plugin || pluginBusy) return;
  pluginBusy = true;
  try {
    pluginNote = await post(`${API}/skills/import`, { source, confirm: true });
    if (pluginNote?.ok) { plugin = null; source = ""; await reload(); }
  } finally { pluginBusy = false; }
}
function about(s: any): string {
  const bits = [];
  if (!own(s)) bits.push(s.signed_by ? `Signed by ${s.signed_by}` : s.source === "pack" ? "Not signed" : "Your own");
  if (s.brings?.length) bits.push(`brings ${s.brings.join(", ")}`);
  if (s.outcome?.runs) bits.push(`worked ${s.outcome.ok} of ${s.outcome.runs} times`);
  if (s.pinned) bits.push("pinned");
  return bits.join(" · ");
}
</script>

{#snippet row(s: any)}
  <div class="skill" role="group" aria-label={`installed skill ${s.name}`}>
    <div class="line">
      <div class="who">
        <div><span class="name" class:dim={s.on === false}>{s.name}</span>
          {#if !s.trusted}<span class="tag">not trusted yet</span>{/if}</div>
        {#if s.desc}<div class="sm">{s.desc}</div>{/if}
        {#if about(s)}<div class="sm">{about(s)}</div>{/if}
      </div>
      <button class="act" aria-label={`read ${s.name}`} aria-expanded={open === s.name}
              onclick={() => read(s.name)}>{open === s.name ? "Close" : "Read"}</button>
      {#if !s.trusted}
        <button class="act strong" aria-label={`trust ${s.name}`} onclick={() => trust(s)}>Trust</button>
      {:else}
        <Switch on={s.on !== false} label={`use ${s.name}`} change={(on) => flip(s, on)} />
      {/if}
    </div>
    {#if open === s.name}
      <div class="reader" role="region" aria-label={`text of ${s.name}`}>
        {#if !text}<div class="sm">Opening…</div>
        {:else}
          {#if text.error}<div class="sm warn">{text.error}</div>{/if}
          {#each text.texts as t (t.path)}
            {#if text.texts.length > 1}<div class="path">{t.path}</div>{/if}
            <pre>{t.text}</pre>
            {#if t.cut}<div class="sm">This file is longer; only the start is shown.</div>{/if}
          {/each}
          {#if text.others?.length}
            <div class="sm">It also has {text.others.length} other {text.others.length === 1 ? "file" : "files"}: {text.others.join(", ")}</div>
          {/if}
          <div class="line">
            {#if s.trusted && s.on !== false && (own(s) || s.source !== "pack" || !s.brings?.length)}
              <button class="act strong" aria-label={`use ${s.name} in a chat`} onclick={() => use(s)}>Use in a chat</button>
            {/if}
            {#if s.source === "pack"}
              <button class="act" aria-label={`check signature of ${s.name}`}
                      onclick={async () => { checked = await post(`${API}/verify`, { name: s.name }, true); }}>Check its signature</button>
            {/if}
            {#if checked}<span class="sm">{checked.ok ? `Signed by ${checked.publisher}, and nothing has changed since.` : (checked.reason || checked.error)}</span>{/if}
          </div>
        {/if}
      </div>
    {/if}
  </div>
{/snippet}

<form class="findrow" onsubmit={(e) => { e.preventDefault(); void find(); }}>
  <input class="find" bind:value={words} oninput={() => { hits = []; notes = []; }}
         placeholder="Find a skill: pdf, letter, spreadsheet…" aria-label="find public skills" />
  <button class="go" disabled={finding || !words.trim()}>{finding ? "Searching…" : "Search public skills"}</button>
</form>
{#each notes as n}<div class="sm" role="status">{n}</div>{/each}
{#if hits.length}
  <h2>Public skills</h2>
  {#each hits as hit}
    <div class="line boxed">
      <div class="who"><div class="name">{hit.name}</div><div class="sm">{hit.description}</div>
        <div class="sm">{hit.repo}/{hit.folder}{hit.profile ? ` · profile: ${hit.profile}` : ""} · licence: {hit.license || hit.licence || "not stated"}</div></div>
      <button class="act strong" aria-label={`review add ${hit.name}`} onclick={() => add(hit)}>Add</button>
    </div>
  {/each}
{/if}

{#if yours.length}
  <h2>Yours</h2>
  {#each yours as s (s.name)}{@render row(s)}{/each}
{/if}
{#if everyday.length}
  <h2>For everyday work</h2>
  {#each everyday as s (s.name)}{@render row(s)}{/each}
{/if}
{#if rest.length}
  <details class="more" open={!!words.trim() || rest.some((s) => s.name === open)}>
    <summary>More that come with Aura ({rest.length})</summary>
    {#each rest as s (s.name)}{@render row(s)}{/each}
  </details>
{/if}
{#if ready && !skills.length}
  <div class="empty">No skills yet. Search for a public one above, or ask Aura to save how you do something.</div>
{:else if words.trim() && !yours.length && !everyday.length && !rest.length && !hits.length && !finding}
  <div class="empty">None of your skills match “{words.trim()}”. Search the public ones instead.</div>
{/if}

{#if aside.length}
  <h2>Put aside</h2>
  {#each aside as name}
    <div class="line boxed"><div class="who name">{name}</div>
      <button class="act" aria-label={`turn on ${name}`} onclick={() => review(`Bring ${name} back?`,
        "Aura can use this skill again.", () => post(`${API}/skills/trust`, { name, trusted: true }))}>Bring back</button></div>
  {/each}
{/if}
{#if note}<details class="more"><summary>What the tidy-up did</summary><div class="sm pre">{note}</div></details>{/if}

<h2>Bring in a Claude Code plugin</h2>
<div class="sm">See what a plugin brings before you add it. Aura doesn't use it until you press Trust.</div>
<div class="findrow">
  <input class="find" bind:value={source} aria-label="Claude plugin folder" placeholder="The plugin's folder" />
  {#if source.trim()}
    <button class="act" aria-label="Look inside — preview Claude plugin" disabled={pluginBusy}
            onclick={() => lookAtPlugin(source.trim())}>Look inside</button>
  {/if}
  <button class="act strong" disabled={pluginBusy} onclick={() => lookAtPlugin("")}>Choose a folder…</button>
</div>
{#if plugin}
  <div class="reader" role="alertdialog" aria-label="confirm Claude plugin import">
    <div class="name">{plugin.name} {plugin.version}</div>
    <div class="sm">{plugin.description}</div>
    <div class="sm">Brings: {(plugin.parts ?? []).join(", ") || "nothing Aura can use"}</div>
    {#if plugin.kept_not_run?.length}<div class="sm warn">Copied, but Aura never runs these: {plugin.kept_not_run.join(", ")}</div>{/if}
    {#if plugin.mcp_servers?.length}<div class="sm">Connects these apps once you trust it: {plugin.mcp_servers.join(", ")}</div>{/if}
    <div class="line">
      <button class="go accb" onclick={importPlugin} disabled={pluginBusy}>Add it</button>
      <button class="act" onclick={() => plugin = null} disabled={pluginBusy}>Not now</button>
    </div>
  </div>
{/if}
{#if pluginNote}<div class="sm" class:warn={!pluginNote.ok} role="status">{pluginNote.ok ? pluginNote.note : pluginNote.error}</div>{/if}
