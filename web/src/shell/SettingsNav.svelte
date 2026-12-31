<!-- SettingsNav.svelte — the parts of Settings, beside the page. -->
<script lang="ts">
import { ui } from "../lib/state.svelte";
import { SETTINGS_PARTS, settingsPart } from "../lib/settings-parts";
const now = $derived(settingsPart(ui.rail, ui.routePart));
</script>

<div class="title">Settings</div>
{#each SETTINGS_PARTS as p (p.id)}
  <a href={p.hash} class:on={now === p.id} class:apart={p.id === "advanced"}
     aria-current={now === p.id ? "page" : undefined}>{p.label}</a>
{/each}

<style>
.title { padding: 4px 10px 10px; color: var(--text); font: 600 16px/1.3 var(--display); }
a { display: block; padding: 8px 10px; border-radius: var(--r-ctl); color: var(--text-2); font-size: 13.5px;
  text-decoration: none; }
a:hover { background: var(--hover); color: var(--text); }
a.on { background: var(--press); color: var(--text); font-weight: 500; }
a.apart { margin-top: 12px; }
a:focus-visible { outline: 2px solid var(--acc); outline-offset: -2px; }
</style>
