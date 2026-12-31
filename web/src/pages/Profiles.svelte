<!-- Profiles.svelte — make, open and delete profiles. -->
<script lang="ts">
import { onMount } from "svelte";
import { places, loadProfiles, openProfile, createProfile, deleteProfile } from "../lib/places.svelte";

let name = $state("");
let copy = $state(true);
let busy = $state(false);
let fault = $state("");
let removing = $state("");
onMount(() => { void loadProfiles(); });

async function make() {
  const wanted = name.trim();
  if (!wanted || busy) return;
  busy = true;
  const made = await createProfile(wanted, copy);
  fault = made.fault;
  busy = false;
  if (!fault) { name = ""; void openProfile(made.name); }
}
async function remove() {
  const gone = removing;
  removing = "";
  busy = true;
  fault = await deleteProfile(gone);
  busy = false;
}
</script>

<div class="pg">
  <section>
    <h2>Profiles</h2>
    <p>Each profile has its own projects, chats, models, keys and settings.</p>
    {#each places.profiles as p (p.name)}
      <div class="row">
        <div><div class="name">{p.name}{#if p.here}<span class="now">you are here</span>{/if}</div>
          <div class="sm">{p.projects} project{p.projects === 1 ? "" : "s"} · {p.models} model{p.models === 1 ? "" : "s"}</div></div>
        <span class="acts">
          {#if !p.here}<button onclick={() => openProfile(p.name)} disabled={!!places.opening} aria-label={`open profile ${p.name}`}>Open</button>{/if}
          {#if p.can_delete}<button onclick={() => (removing = p.name)} disabled={busy} aria-label={`delete profile ${p.name}`}>Delete</button>{/if}
        </span>
      </div>
    {/each}
    {#if removing}
      <div class="ask" role="alertdialog" aria-label={`delete profile ${removing}`}>
        <div class="name">Delete the profile “{removing}”?</div>
        <div class="sm">Its chats, projects' notes, models and settings move to Aura's trash folder. Your own project files are not touched.</div>
        <span class="acts"><button class="main" onclick={remove}>Yes — delete</button>
          <button onclick={() => (removing = "")}>Cancel</button></span>
      </div>
    {/if}
  </section>
  <section>
    <h2>New profile</h2>
    <form onsubmit={(e) => { e.preventDefault(); void make(); }}>
      <input bind:value={name} aria-label="new profile name" placeholder="Name, for example work" maxlength="40" />
      <label><input type="checkbox" bind:checked={copy} /> Copy my models and their keys, so it's ready to use</label>
      <button class="main" disabled={!name.trim() || busy || !!places.opening}>{busy ? "Making it…" : "Create and open"}</button>
    </form>
    {#if places.opening}<div class="sm" role="status">Opening {places.opening}…</div>{/if}
    {#if fault || places.fault}<div class="fault" role="alert">{fault || places.fault}</div>{/if}
  </section>
</div>

<style>
.pg { max-width: 720px; padding: 20px 24px; display: grid; gap: 28px; align-content: start; overflow: auto; }
section { display: grid; gap: 10px; }
h2 { margin: 0; font: 600 16px/1.3 var(--display); }
p { margin: 0; color: var(--text-2); font-size: 13.5px; }
.row { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 0; border-bottom: 1px solid var(--line); }
.name { color: var(--text); font-size: 14px; font-weight: 500; }
.now { margin-left: 8px; color: var(--acc); font-size: 12px; font-weight: 400; }
.sm { color: var(--muted); font-size: 12.5px; }
.acts { display: flex; gap: 8px; }
.ask { display: grid; gap: 8px; padding: 14px 16px; border: 1px solid var(--line-2); border-radius: var(--r-big); background: var(--raised); }
form { display: grid; gap: 10px; justify-items: start; }
form > input { width: min(320px, 100%); padding: 8px 12px; border: 1px solid var(--line-2); border-radius: var(--r-ctl); background: var(--bg); color: var(--text); font: inherit; font-size: 13.5px; }
label { display: flex; gap: 8px; align-items: center; color: var(--text-2); font-size: 13px; }
button { padding: 6px 12px; border: 1px solid var(--line-2); border-radius: var(--r-ctl); background: none; color: var(--text); font: inherit; font-size: 13px; cursor: pointer; }
button:hover:not(:disabled) { background: var(--hover); }
button:disabled { opacity: .55; cursor: default; }
button.main { border-color: transparent; background: var(--acc); color: var(--on-acc); font-weight: 600; }
.fault { color: var(--err); font-size: 13px; }
</style>
