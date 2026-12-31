<!-- FolderPick.svelte — where a new chat works: a project, no project, or a
folder opened now. A chat keeps its folder once it has started. -->
<script lang="ts">
import { onMount } from "svelte";
import { Folder, FolderPlus, MessageCircle, Check, ChevronDown } from "@lucide/svelte";
import Menu from "./Menu.svelte";
import OpenFolder from "./OpenFolder.svelte";
import { places, loadProjects, openProject, openFolder } from "../lib/places.svelte";

onMount(() => { if (!places.projects.length) void loadProjects(); });
const here = $derived(places.projects.find((p) => p.here));
</script>

{#if here}
<div class="where">
  <Menu label={`works in: ${here.name}`} title={here.folder || "This chat has no project folder"}
        buttonClass="where-button" side="up" onOpen={() => { void loadProjects(); }}>
    {#snippet button()}
      {#if here.folder}<Folder size={14} />{:else}<MessageCircle size={14} />{/if}
      <span class="wname">{here.name}</span><ChevronDown size={14} />
    {/snippet}
    {#snippet items(close)}
      {#each places.projects.filter((p) => !p.missing) as p (p.id)}
        <button role="menuitemradio" aria-checked={p.here} title={p.folder}
                onclick={() => { close(); if (!p.here) void openProject(p); }}>
          {#if p.folder}<Folder size={16} />{:else}<MessageCircle size={16} />{/if}
          <span class="cut">{p.name}</span>
          {#if p.here}<span class="tick"><Check size={16} /></span>{/if}
        </button>
      {/each}
      <hr />
      <button role="menuitem" onclick={() => { close(); void openFolder(); }}><FolderPlus size={16} />Open a folder…</button>
    {/snippet}
  </Menu>
  {#if places.opening}<span class="busy" role="status">Opening {places.opening}…</span>{/if}
</div>
<OpenFolder />
{/if}

<style>
.where { display: flex; align-items: center; gap: 10px; padding: 8px 4px 0; }
:global(.where-button) { display: inline-flex; align-items: center; gap: 6px; max-width: 260px; padding: 5px 10px;
  border: 1px solid var(--line-2); border-radius: var(--r-ctl); background: none; color: var(--text-2);
  font: inherit; font-size: 12.5px; cursor: pointer; }
:global(.where-button:hover) { background: var(--hover); color: var(--text); }
.wname { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.busy { color: var(--muted); font-size: 12px; }
</style>
