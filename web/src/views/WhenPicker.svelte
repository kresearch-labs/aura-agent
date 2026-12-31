<script lang="ts">
// The simple time choices of a scheduled job.
import { DAY_NAMES, type When } from "../lib/when";

let { when = $bindable(), words = "", keep = "" }: { when: When; words?: string; keep?: string } = $props();
</script>

<div class="when">
  <label><span>When</span>
    <select bind:value={when.kind} aria-label="when it runs">
      {#if words}<option value="words">{words}</option>{/if}
      {#if keep}<option value="keep">{keep}</option>{/if}
      <option value="hour">Every hour</option>
      <option value="day">Every day</option>
      <option value="weekdays">Weekdays</option>
      <option value="week">Every week</option>
      <option value="once">Once</option>
    </select>
  </label>
  {#if when.kind === "week"}
    <label><span>on</span>
      <select bind:value={when.day} aria-label="day of the week">
        {#each DAY_NAMES as name, i}<option value={i}>{name}</option>{/each}
      </select>
    </label>
  {/if}
  {#if when.kind === "day" || when.kind === "weekdays" || when.kind === "week"}
    <label><span>at</span><input type="time" bind:value={when.time} aria-label="time of day" /></label>
  {:else if when.kind === "once"}
    <label><span>on</span><input type="datetime-local" bind:value={when.at} aria-label="date and time" /></label>
  {/if}
</div>

<style>
.when { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; font-size: 13px; }
label { display: inline-flex; gap: 6px; align-items: center; color: var(--text-2); }
select, input { background: var(--bg); color: var(--text); border: 1px solid var(--line-strong);
  border-radius: var(--r-ctl); font: inherit; font-size: 13px; padding: 5px 8px; color-scheme: inherit; }
</style>
