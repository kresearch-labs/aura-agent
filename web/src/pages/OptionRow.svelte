<!-- OptionRow.svelte — one setting: its name, one sentence, and its control. A number or a
name is saved when you press Enter or leave the box; one that is refused goes back. -->
<script lang="ts">
import { choiceName, choicesFor, optionAbout, optionLink, optionName } from "../lib/option-words";

type Opt = { key: string; label?: string; about?: string; kind: string; choices: string[]; value: string;
             lo?: number | null; hi?: number | null };
let { o, onset }: { o: Opt; onset: (key: string, value: string) => Promise<string> } = $props();

const name = $derived(optionName(o));
const link = $derived(optionLink(o.key));
const on = $derived(o.value === "on" || o.value === "True");
let fault = $state("");

async function save(el: HTMLInputElement | HTMLSelectElement) {
  const value = el.value.trim();
  if (value === o.value) { fault = ""; el.value = o.value; return; }
  fault = o.kind === "int" && !/^-?\d+$/.test(value) ? "Type a whole number." : await onset(o.key, value);
  if (fault) el.value = o.value;
}
</script>

<div class="row" data-option={o.key}>
  <div class="words">
    <div class="name">{name}</div>
    {#if optionAbout(o)}<div class="about">{optionAbout(o)}</div>{/if}
    {#if fault}<div class="fault" role="alert">{fault}</div>{/if}
  </div>
  {#if link}
    <a class="go" href={link[1]} aria-label={`${name}: open ${link[0]}`}>Set in {link[0]}</a>
  {:else if o.kind === "bool"}
    <button class="sw" role="switch" aria-checked={on} aria-label={name}
            onclick={async () => { fault = await onset(o.key, on ? "off" : "on"); }}><span></span></button>
  {:else if o.kind === "choice"}
    <select aria-label={name} value={o.value} onchange={(e) => void save(e.currentTarget)}>
      {#each choicesFor(o.key, o.choices, o.value) as c (c)}<option value={c}>{choiceName(o.key, c)}</option>{/each}
    </select>
  {:else}
    <input class:num={o.kind === "int"} aria-label={name} value={o.value} autocomplete="off"
           inputmode={o.kind === "int" ? "numeric" : undefined}
           onkeydown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); }}
           onblur={(e) => void save(e.currentTarget)} />
  {/if}
</div>

<style>
.row { display: flex; align-items: center; justify-content: space-between; gap: 20px; padding: 12px 0;
  border-bottom: 1px solid var(--line); }
.row:last-child { border-bottom: none; }
.words { min-width: 0; display: grid; gap: 3px; }
.name { color: var(--text); font-size: 13.5px; font-weight: 500; }
.about { color: var(--muted); font-size: 12.5px; line-height: 1.45; }
.fault { color: var(--err); font-size: 12.5px; }
select, input { flex: none; max-width: 46%; background: var(--raised-2); color: var(--text); font: inherit; font-size: 13px;
  border: 1px solid var(--line-2); border-radius: var(--r-ctl); padding: 6px 10px; }
.num { width: 108px; text-align: right; font-variant-numeric: tabular-nums; }
select:hover, input:hover { border-color: color-mix(in oklch, var(--acc) 35%, var(--line-2)); }
.go { flex: none; color: var(--text); font-size: 13px; text-decoration: underline; text-underline-offset: 3px; }
.sw { flex: none; position: relative; width: 36px; height: 20px; padding: 0; cursor: pointer; border-radius: 999px;
  border: 1px solid var(--line-2); background: var(--raised-2); transition: background var(--t-fast) var(--ease); }
.sw span { position: absolute; top: 2px; left: 2px; width: 14px; height: 14px; border-radius: 50%; background: var(--muted);
  transition: transform var(--t-fast) var(--ease), background var(--t-fast) var(--ease); }
.sw[aria-checked="true"] { background: var(--acc); border-color: var(--acc); }
.sw[aria-checked="true"] span { transform: translateX(16px); background: var(--on-acc); }
:is(select, input, .sw, .go):focus-visible { outline: 2px solid var(--acc); outline-offset: 2px; }
@media (max-width: 640px) { .row { gap: 12px; } select, input { max-width: 52%; } }
</style>
