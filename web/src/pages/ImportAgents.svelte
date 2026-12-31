<!-- ImportAgents.svelte — bring settings over from another agent on this computer. Shows
what is there, moves only what is ticked, and leaves the other agent as it is. -->
<script lang="ts">
let { found, post }: { found: any[]; post: (u: string, b: any) => Promise<any> } = $props();

let open = $state("");
let look = $state<any>(null);
let notesOn = $state(false);
let ticked = $state<Record<string, boolean>>({});
let busy = $state(false);
let done = $state<any>(null);

const text = (a: any) => (a?.would_move ?? []).filter((w: any) => !/^(MCP|keys)/.test(w.kind));
const apps = (a: any) => [...new Set((a?.would_move ?? []).filter((w: any) => w.kind.startsWith("MCP")).flatMap((w: any) => w.names ?? []))] as string[];
const keys = (a: any) => (a?.would_move ?? []).filter((w: any) => w.kind.startsWith("keys")).flatMap((w: any) => w.names ?? []) as string[];
const any = $derived(!!look && (text(look).length > 0 || apps(look).length > 0 || keys(look).length > 0));
const items = $derived(["text", "mcp", "keys"].filter((i) => ticked[i]));

async function show(agent: string) {
  if (busy) return;
  if (open === agent) { open = ""; return; }
  busy = true; done = null; look = null;
  try {
    const d = await post("/api/v1/safety/import-preview", {});
    look = (d?.agents ?? []).find((a: any) => a.agent === agent) ?? { would_move: [], not_brought: [] };
    notesOn = !!d?.notes_on;
    ticked = { text: text(look).length > 0 && notesOn, mcp: apps(look).length > 0, keys: false };
    open = agent;
  } finally { busy = false; }
}
async function bring() {
  if (busy || !items.length) return;
  busy = true;
  try { done = await post("/api/v1/safety/import", { agent: open, items, confirm: true }); }
  catch { done = { ok: false, error: "Aura didn't answer. Look here again before you retry." }; }
  finally { busy = false; }
}
</script>

<div class="lab">Bring over from another agent</div>
<p>Aura copies only what you tick. The other agent keeps everything as it is.</p>
{#each found as c (c.agent)}
  <div class="agent">
    <div class="head"><b>{c.name}</b>
      <button class="quiet" aria-expanded={open === c.agent} aria-label={`preview ${c.name}`} disabled={busy}
              onclick={() => void show(c.agent)}>{open === c.agent ? "Close" : "See what can come over"}</button></div>
    {#if open === c.agent && look}
      <div class="card" role="region" aria-label="import preview">
        {#if text(look).length}
          <label><input type="checkbox" bind:checked={ticked.text} disabled={busy || !!done?.ok} />
            <span>Its instructions and what it knows about you
              <small>Saved in your notes file, USER.md.{#if !notesOn} Aura doesn't read that file now: "Notes files" in General is off.{/if}</small></span></label>
        {/if}
        {#if apps(look).length}
          <label><input type="checkbox" bind:checked={ticked.mcp} disabled={busy || !!done?.ok} />
            <span>Connected apps <small>{apps(look).join(", ")}</small></span></label>
        {/if}
        {#if keys(look).length}
          <label><input type="checkbox" bind:checked={ticked.keys} disabled={busy || !!done?.ok} />
            <span>Keys <small>{keys(look).join(", ")}. Copied into Aura's saved keys, never shown.</small></span></label>
        {/if}
        {#if !any}<p>Nothing here that Aura can bring over.</p>{/if}
        {#each look.not_brought ?? [] as n}<small>Stays there: {n.replace(/ or with aura [^)]*/, "")}</small>{/each}
        {#if any && !done?.ok}
          <div><button class="main" disabled={busy || !items.length} onclick={() => void bring()}>{busy ? "Bringing over…" : "Bring over"}</button></div>
        {/if}
        {#if done?.ok}
          <div role="status"><b>Done.</b>{#each done.done ?? [] as line}<small>{line}</small>{/each}</div>
        {:else if done}<div class="fault" role="alert">{done.error || "Nothing was brought over."}</div>{/if}
      </div>
    {/if}
  </div>
{:else}
  <p>No other agent was found on this computer. Aura looks for Claude Code, Codex, Hermes and OpenClaw.</p>
{/each}

<style>
.lab { font-weight: 600; color: var(--text); }
p { margin: 4px 0 8px; color: var(--muted); font-size: 12.5px; }
.agent { padding: 10px 0; border-top: 1px solid var(--line); }
.head { display: flex; align-items: center; justify-content: space-between; gap: 12px; font-size: 13.5px; }
.head b { font-weight: 500; color: var(--text); }
.card { display: grid; gap: 12px; margin-top: 10px; padding: 14px; background: var(--raised-2);
  border: 1px solid var(--line-2); border-radius: var(--r-ctl); }
label { display: flex; gap: 10px; align-items: flex-start; font-size: 13.5px; color: var(--text); cursor: pointer; }
label input { margin-top: 3px; accent-color: var(--acc); }
small { display: block; margin-top: 2px; color: var(--muted); font-size: 12.5px; overflow-wrap: anywhere; }
button { font: inherit; font-size: 13px; cursor: pointer; border-radius: var(--r-ctl); padding: 6px 12px; }
.quiet { background: none; color: var(--text-2); border: 1px solid var(--line-2); }
.main { background: var(--acc); color: var(--on-acc); border: 0; font-weight: 600; }
button:disabled { opacity: .5; cursor: default; }
button:focus-visible { outline: 2px solid var(--acc); outline-offset: 2px; }
.fault { color: var(--err); font-size: 12.5px; }
</style>
