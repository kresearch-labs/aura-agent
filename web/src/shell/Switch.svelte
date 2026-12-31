<!-- Switch.svelte — on or off, nothing else. -->
<script lang="ts">
let { on, label, disabled = false, change }: {
  on: boolean; label: string; disabled?: boolean; change: (on: boolean) => void;
} = $props();
</script>

<button class="sw" class:on type="button" role="switch" aria-checked={on} aria-label={label}
        title={on ? "On" : "Off"} {disabled} onclick={() => change(!on)}></button>

<style>
.sw { position: relative; width: 34px; height: 20px; border-radius: 10px; border: 0; padding: 0;
  flex: none; background: var(--line-strong); cursor: pointer; transition: background var(--t-fast) var(--ease); }
.sw::after { content: ""; position: absolute; top: 2px; left: 2px; width: 16px; height: 16px;
  border-radius: 50%; background: var(--raised); transition: transform var(--t-fast) var(--ease); }
.sw.on { background: var(--acc); }
.sw.on::after { transform: translateX(14px); }
.sw:disabled { opacity: .5; cursor: default; }
</style>
