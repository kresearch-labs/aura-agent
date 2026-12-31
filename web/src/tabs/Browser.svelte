<!-- Browser.svelte — B.13: url, the shot after each action, the actions list,
and which saved login filled (site + user — never the password). After the
browser closes, its last page stays. -->

<script lang="ts">
import { fetchApi } from "../lib/api";
import { onMount } from "svelte";
import { ui } from "../lib/state.svelte";
let { chatId = "", pollMs = 2000 }: { chatId?: string; pollMs?: number } = $props();

let running = $state<boolean | null>(null);
let elsewhere = $state(false);              // another chat is using it
let url = $state("");
let shot = $state("");
let actions = $state<string[]>([]);
let login = $state<{ site?: string; user?: string }>({});
let loadError = $state("");
let loadGeneration = 0;

const text = (value: unknown): string => typeof value === "string" ? value : "";

async function load() {
  const generation = ++loadGeneration;
  const sourceChat = chatId;
  try {
    const r = await fetchApi(`/api/v1/browser/view?chat=${encodeURIComponent(sourceChat)}`, { headers: { "X-Aura-App": "1" } });
    const d = await r.json().catch(() => ({}));
    if (generation !== loadGeneration || sourceChat !== chatId) return;
    if (!r.ok) {
      loadError = text(d?.error) || `request failed (${r.status})`;
      running = null;
      return;
    }
    loadError = "";
    running = d.running === true;
    elsewhere = running && d.yours === false;
    url = text(d.url);
    shot = text(d.shot);
    // view_state() names this list `last`. `actions` remains a read-compatible
    // fallback for older saved fixtures; no other payload keys are retained.
    const rows = Array.isArray(d.last) ? d.last : Array.isArray(d.actions) ? d.actions : [];
    actions = rows.filter((row: unknown): row is string => typeof row === "string");
    // Deliberately copy the public identity fields only. Dropping the response
    // here prevents vault/password/token extras surviving in hidden UI state.
    login = { site: text(d.login?.site), user: text(d.login?.user) };
  } catch (error) {
    if (generation === loadGeneration && sourceChat === chatId) {
      loadError = String(error);
      running = null;
    }
  }
}
$effect(() => {
  void chatId;
  running = null;
  url = ""; shot = ""; actions = []; login = {}; loadError = "";
  void load();
  return () => { loadGeneration++; };
});

// App's existing event subscription bumps panelGen for this chat's tool
// activity. Reuse it rather than opening a second /events connection. Polling
// covers reconnects and any browser action that finished while this tab was
// not listening; every accepted view still passes through the allowlist above.
let seenPanelGen: number | undefined;
$effect(() => {
  const generation = ui.panelGen;
  if (seenPanelGen !== undefined && generation !== seenPanelGen) void load();
  seenPanelGen = generation;
});
// Every API read carries Aura's own header, which a plain <img src> cannot
// send: fetch the picture, then show it from memory.
let picture = $state("");
$effect(() => {
  const id = shot;
  if (!id) { picture = ""; return; }
  let stale = false, made = "";
  void (async () => {
    try {
      const r = await fetchApi(`/api/v1/files/shots/${id}`, { headers: { "X-Aura-App": "1" } });
      if (!r.ok || stale) return;
      const blob = await r.blob();
      if (stale) return;
      made = URL.createObjectURL(blob);
      picture = made;
    } catch { /* the next refresh brings the next picture */ }
  })();
  return () => { stale = true; if (made) URL.revokeObjectURL(made); };
});
onMount(() => {
  const interval = setInterval(() => { void load(); }, pollMs);
  return () => clearInterval(interval);
});
</script>

<div class="bt">
  {#if loadError}
    <div class="empty" role="alert">{loadError}</div>
  {:else if elsewhere}
    <div class="empty">Another chat is using the browser now.</div>
  {:else if (!running && !shot) || url === "about:blank"}
    <div class="empty">When Aura opens a web page for this chat, you see it here.</div>
  {:else}
    <div class="top">
      <span class="url mono" title={url}>{url}</span>
      {#if /^https?:\/\//.test(url)}<a class="own" href={url} target="_blank" rel="noopener noreferrer">Open in your browser</a>{/if}
    </div>
    {#if !running}<div class="closed">Aura closed the browser. This is the last page it saw.</div>{/if}
    {#if picture}<img class="shot" src={picture} alt="the page Aura sees" />{/if}
    {#if actions.length}
    <details><summary>What Aura reads on the page</summary>
    <div class="acts">
      {#each actions as a}<div class="arow mono">{a}</div>{/each}
    </div>
    </details>
    {/if}
    {#if login.site}
      <div class="login mono">saved login used: {login.site} ({login.user})</div>
    {/if}
  {/if}
</div>

<style>
.bt { padding: 10px 14px; display: grid; gap: 8px; align-content: start; }
.top { display: flex; gap: 10px; align-items: center; }
.url { color: var(--text-2); font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.own { flex: none; margin-left: auto; color: var(--acc); font-size: 12.5px; }
.closed, summary { color: var(--muted); font-size: 12.5px; }
summary { cursor: pointer; }
.shot { max-width: 100%; border: 1px solid var(--line); border-radius: 6px; }
.acts { display: grid; gap: 2px; }
.arow { font-size: 12px; color: var(--muted); }
.login { color: var(--text-2); font-size: 12px; }
.empty { color: var(--muted); padding: 40px 0; text-align: center; }
.mono { font-family: var(--mono, monospace); }
</style>
