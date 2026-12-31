<!-- LibraryApps.svelte — connected apps: what is added and whether it really
works, and adding one with its key or sign-in. -->
<script lang="ts">
import "./library.css";
import Switch from "../shell/Switch.svelte";

type Post = (url: string, body: any, preview?: boolean) => Promise<any>;
let { added, popular, ready, post, reload, review }: {
  added: any[]; popular: any[]; ready: boolean; post: Post; reload: () => Promise<void>;
  review: (title: string, detail: string, run: () => Promise<any>) => void;
} = $props();

const API = "/api/v1/library/mcp";
let words = $state("");
let hits = $state<any[]>([]);
let note = $state("");
let finding = $state(false);
let opening = $state("");              // the app whose card is being fetched
let card = $state<any | null>(null);   // {asked, ...preview}
let cardFault = $state("");
let project = $state(false);
let keys = $state<Record<string, string>>({});
let busy = $state(false);
let checking = $state<Record<string, boolean>>({});
let typed = $state<Record<string, string>>({});
let keyFault = $state<Record<string, string>>({});

const count = (a: any) => Array.isArray(a.tools) ? a.tools.length : (a.tools ?? 0);
function stateOf(a: any): [string, string] {
  if (checking[a.name]) return ["wait", "Checking…"];
  const n = count(a);
  switch (a.state) {
    case "works": return ["ok", `Works · ${n} tool${n === 1 ? "" : "s"}`];
    case "off": return ["", "Off"];
    case "needs-key": return ["bad", "Needs its key"];
    case "locked": return ["bad", "Your keys are locked. Open them in Settings › Safety"];
    case "failed": return ["bad", `Doesn't work: ${a.problem || "no reason given"}`];
    default: return ["", "Not checked yet"];
  }
}
function account(p: any): string {
  const words = String(p.account ?? "").replace(/ \([A-Z0-9_]+\)/, "").replace("sign-in in the browser", "a sign-in");
  return !words || words === "none" ? "" : words.startsWith("optional") ? ` · ${words}` : ` · needs ${words}`;
}
async function find() {
  if (!words.trim() || finding) return;
  finding = true; note = ""; hits = []; card = null; cardFault = "";
  const d = await post(`${API}/search`, { words: words.trim() });
  hits = d?.servers ?? [];
  note = d?.note ?? (!hits.length ? `No app matches “${words.trim()}”. Try another word.` : "");
  finding = false;
}
async function show(name: string) {
  if (opening) return;
  opening = name; card = null; cardFault = ""; keys = {}; project = false;
  const r = await post(`${API}/add`, { name, project: false }, true);
  if (r?.preview) card = { asked: name, ...r.preview };
  else { card = null; cardFault = r?.error || "Couldn't look this app up."; cardFor = name; }
  opening = "";
}
let cardFor = $state("");
async function check(name: string) {
  if (checking[name]) return;
  checking[name] = true;
  try { await post(`${API}/check`, { name }); await reload(); }
  finally { checking[name] = false; }
}
async function addIt() {
  const now = card;
  if (!now || busy) return;
  busy = true; cardFault = "";
  const given = Object.fromEntries(Object.entries(keys).filter(([, v]) => v.trim()));
  try {
    const r = await post(`${API}/add`, { name: now.asked, confirm: true, project,
      ...(Object.keys(given).length ? { keys: given } : {}) }, true);
    if (!r?.ok) { cardFault = r?.error || "It wasn't added."; return; }
    card = null; keys = {}; words = ""; hits = [];
    await reload();
    const local = r.added || now.local;
    if (local && !now.sign_in && !now.runner_missing) void check(local);
  } finally { busy = false; }
}
async function saveKey(a: any, key: string) {
  const id = `${a.name}/${key}`;
  const r = await post(`${API}/key`, { name: a.name, key, value: typed[id] ?? "" }, true);
  typed[id] = "";
  keyFault[a.name] = r?.ok ? "" : (r?.error || "The key wasn't saved.");
  if (r?.ok) { await reload(); if (!(a.keys?.length > 1)) void check(a.name); }
}
async function flip(a: any, on: boolean) {
  const r = await post(`${API}/switch`, { name: a.name, on });
  if (r?.ok) await reload();
}
function signIn(a: any) {
  review(`Sign in to ${a.title || a.name}?`,
    "Your browser opens the app's own sign-in page. Aura never sees your password.",
    async () => {
      const r = await post("/api/v1/mcp/sign-in", { name: a.name });
      if (r?.ok) setTimeout(() => { void check(a.name); }, 0);
      return r;
    });
}
function remove(a: any) {
  review(`Remove ${a.title || a.name}?`,
    `Aura forgets how to connect to it ${a.project ? "in this project" : "in all your projects"}. Your account there isn't touched. To pause it instead, turn it off.`,
    () => post(`${API}/remove`, { name: a.name }));
}
</script>

{#snippet adder(name: string)}
  {#if opening === name}<div class="sm inset" role="status">Looking it up…</div>{/if}
  {#if cardFault && !card && cardFor === name}<div class="sm warn inset" role="alert">{cardFault}</div>{/if}
  {#if card && card.asked === name}
    <form class="reader" role="alertdialog" aria-label="what this server runs"
          onsubmit={(e) => { e.preventDefault(); void addIt(); }}>
      <div class="name">Add {card.title || card.name}?</div>
      <div class="sm">{card.url
        ? "Aura connects to this app over the internet when you chat. Anything that changes or deletes something asks you first."
        : "Adding this downloads the app's own program and runs it on this computer when you chat. Anything that changes or deletes something asks you first."}</div>
      {#if card.guide}
        <div class="sm">Get {card.guide.what}: <a href={card.guide.url} target="_blank" rel="noreferrer">open the page</a></div>
        <ol class="sm">{#each card.guide.steps as s}<li>{s}</li>{/each}</ol>
      {/if}
      {#each card.keys ?? [] as k (k.name)}
        <label class="key"><span class="sm">{k.label}{k.saved ? " — already saved" : k.needed ? "" : " (optional)"}</span>
          <input type="password" autocomplete="off" class="find" bind:value={keys[k.name]} aria-label={`key ${k.name}`}
                 placeholder={k.saved ? "Leave empty to keep the saved one" : "Paste it here"} /></label>
      {/each}
      {#if card.sign_in}<div class="sm">After adding it, press Sign in.</div>{/if}
      {#if card.runner_missing}<div class="sm warn">It needs {card.runner_name || card.runner_missing}, which isn't on this computer. You can add it now, but it won't work until that is installed.</div>{/if}
      <label class="sm"><input type="checkbox" bind:checked={project} aria-label="add MCP to project scope" /> Only for this project</label>
      <details class="sm"><summary>What exactly runs</summary>
        <code>{card.url || [card.command, ...(card.args ?? [])].join(" ")}</code>
        <div>{card.name} {card.version || ""}</div></details>
      {#if cardFault}<div class="sm warn" role="alert">{cardFault}</div>{/if}
      <div class="line">
        <button class="go accb" disabled={busy}>{busy ? "Adding…" : "Add it"}</button>
        <button class="act" type="button" onclick={() => { card = null; cardFault = ""; keys = {}; }}>Not now</button>
      </div>
    </form>
  {/if}
{/snippet}

{#if added.length}<h2>Your apps</h2>{/if}
{#each added as a (a.name)}
  {@const [tone, words] = stateOf(a)}
  <div class="skill" role="group" aria-label={`app ${a.name}`}>
    <div class="line">
      <div class="who">
        <div class="name" class:dim={a.on === false}>{a.title || a.name}</div>
        <div class="sm"><span class="dot {tone}"></span>{words} · {a.project ? "only this project" : "all your projects"}</div>
      </div>
      {#if a.on !== false && a.signed_in === false && a.state !== "works"}
        <button class="act strong" aria-label={`sign in ${a.name}`} onclick={() => signIn(a)}>Sign in</button>
      {/if}
      {#if a.on !== false && a.state !== "needs-key" && a.state !== "locked"}
        <button class="act" aria-label={`check ${a.name}`} disabled={checking[a.name]} onclick={() => check(a.name)}>Check</button>
      {/if}
      <button class="act" aria-label={`remove MCP ${a.name}`} onclick={() => remove(a)}>Remove</button>
      <Switch on={a.on !== false} label={`use ${a.name}`} change={(on) => flip(a, on)} />
    </div>
    {#if a.state === "needs-key"}
      {#each a.keys ?? [] as k (k)}
        <form class="findrow" onsubmit={(e) => { e.preventDefault(); void saveKey(a, k); }}>
          <input type="password" autocomplete="off" class="find" aria-label={`key ${k} for ${a.name}`}
                 placeholder={`Paste ${k}`} bind:value={typed[`${a.name}/${k}`]} />
          <button class="act strong" disabled={!typed[`${a.name}/${k}`]?.trim()}>Save key</button>
        </form>
      {/each}
    {/if}
    {#if keyFault[a.name]}<div class="sm warn" role="alert">{keyFault[a.name]}</div>{/if}
  </div>
{:else}
  {#if ready}<div class="empty">No apps connected yet. Pick one below, or search for another.</div>{/if}
{/each}
{#if added.length}<div class="sm">Changes here apply to new chats.</div>{/if}

<h2>Add an app</h2>
<form class="findrow" onsubmit={(e) => { e.preventDefault(); void find(); }}>
  <input class="find" bind:value={words} aria-label="find MCP servers" placeholder="Search all apps: calendar, weather, database…" />
  <button class="go" aria-label="Find — search MCP registry" disabled={finding || !words.trim()}>{finding ? "Searching…" : "Find"}</button>
</form>
{#if note}<div class="sm" role="status">{note}</div>{/if}
{#if hits.length}<div class="sm">Anyone can publish here, so check who made an app before you add it.</div>{/if}
{#each hits as hit (hit.name)}
  <div class="skill">
    <div class="line">
      <div class="who"><div class="name">{hit.title || hit.name}</div><div class="sm">{hit.description}</div>
        <div class="sm">{hit.name}{hit.needs?.length ? ` · needs ${hit.needs.join(", ")}` : ""}</div></div>
      <button class="act strong" aria-label={`add MCP ${hit.name}`} disabled={!!opening} onclick={() => show(hit.name)}>Add</button>
    </div>
    {@render adder(hit.name)}
  </div>
{/each}

{#if popular.length}<h2>Popular</h2>{/if}
{#each popular as p (p.name)}
  <div class="skill">
    <div class="line">
      <div class="who"><div class="name">{p.title || p.short}</div>
        <div class="sm">{p.what}{account(p)}</div></div>
      {#if p.added}<span class="sm">Added</span>
      {:else}<button class="act strong" aria-label={`add MCP ${p.name}`} disabled={!!opening} onclick={() => show(p.name)}>Add</button>{/if}
    </div>
    {@render adder(p.name)}
  </div>
{/each}
