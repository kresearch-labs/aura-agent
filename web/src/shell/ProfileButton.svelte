<!-- ProfileButton.svelte — which profile this window is in, and the others. -->
<script lang="ts">
import { onMount } from "svelte";
import { Check, Plus, Power } from "@lucide/svelte";
import Menu from "./Menu.svelte";
import { ui } from "../lib/state.svelte";
import { places, loadProfiles, openProfile } from "../lib/places.svelte";

onMount(() => { void loadProfiles(); });
const letter = (name: string) => (name[0] ?? "?").toUpperCase();
const amount = (n: number) => `${n} project${n === 1 ? "" : "s"}`;
</script>

{#if places.profile}
<Menu label={`profile: ${places.profile}`} title={`Profile: ${places.profile}`} buttonClass="profile-button"
      side="up" onOpen={() => { void loadProfiles(); }}>
  {#snippet button()}{letter(places.profile)}{/snippet}
  {#snippet items(close)}
    {#each places.profiles as p (p.name)}
      <button role="menuitemradio" aria-checked={p.here}
              onclick={() => { close(); if (!p.here) void openProfile(p.name); }}>
        <span class="face">{letter(p.name)}</span>
        <span class="cut">{p.name}<span class="sub">{amount(p.projects)}</span></span>
        {#if p.here}<span class="tick"><Check size={16} /></span>{/if}
      </button>
    {/each}
    <hr />
    <button role="menuitem" onclick={() => { close(); window.location.hash = "#/settings/profiles"; }}>
      <Plus size={16} />New profile…</button>
    <hr />
    <button role="menuitem" onclick={() => { close(); ui.quitAskOpen = true; }}>
      <Power size={16} />Quit Aura…</button>
  {/snippet}
</Menu>
{/if}

<style>
:global(.profile-button) { width: 32px; height: 32px; border-radius: 50%; border: 1px solid var(--line-2);
  background: var(--raised-2); color: var(--text); font: 600 13px/1 var(--display); cursor: pointer; }
:global(.profile-button:hover) { border-color: var(--acc); }
:global(.profile-button:focus-visible) { outline: 2px solid var(--acc); outline-offset: 2px; }
.face { width: 26px; height: 26px; flex: none; display: grid; place-items: center; border-radius: 50%;
  background: var(--raised-2); font-size: 12px; font-weight: 600; }
</style>
