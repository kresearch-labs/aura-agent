<!-- KeysLocked.svelte — the keys are behind a password: Aura asks for it here,
once each time it starts. The keys stay locked on disk. -->

<script lang="ts">
import { fetchApi } from "../lib/api";
import { ask } from "../lib/ask";
import { ui } from "../lib/state.svelte";

let password = $state("");
let busy = $state(false);
let fault = $state("");

async function open() {
  if (busy) return;
  if (!password) { fault = "Type the password first."; return; }
  busy = true;
  fault = "";
  try {
    const r = await fetchApi("/api/v1/safety/keystore", {
      method: "POST",
      headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ op: "open", password }),
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok || !data?.ok) { fault = data?.error || "The keys could not be opened."; return; }
    password = "";
    ui.keysLocked = false;
    ui.keysLockAsk = false;
    ui.modelGen++;
  } catch {
    fault = "Couldn't reach Aura. Try again.";
  } finally {
    busy = false;
  }
}
</script>

{#if ui.keysLocked && ui.keysLockAsk}
  <div class="ecard" use:ask role="alertdialog" aria-label="your keys are locked">
    <div class="etitle">Your keys are locked</div>
    <div class="sm">Enter the password you chose for them. Until then, Aura can't use saved keys or logins.</div>
    <input type="password" autocomplete="off" aria-label="password for your keys" bind:value={password}
           onkeydown={(e) => { if (e.key === "Enter") void open(); }} />
    {#if fault}<div class="fault" role="alert">{fault}</div>{/if}
    <div class="ebtns">
      <button class="accb" onclick={open} disabled={busy}>{busy ? "Opening…" : "Open keys"}</button>
      <button class="dis" onclick={() => { password = ""; fault = ""; ui.keysLockAsk = false; }}>Not now</button>
    </div>
  </div>
{/if}

<style>
.ecard { display: grid; gap: 10px; }
.etitle { font-weight: 600; }
.sm { color: var(--text-2); font-size: 13px; }
input { background: var(--bg); color: var(--text); border: 1px solid var(--line-strong);
  border-radius: var(--r-ctl); padding: 7px 10px; font: inherit; }
.fault { color: var(--err); font-size: 13px; }
.ebtns { display: flex; gap: 8px; }
.accb { background: var(--acc); color: var(--on-acc); border: none; border-radius: var(--r-ctl);
  padding: 6px 14px; cursor: pointer; font: inherit; font-weight: 600; }
.dis { background: none; border: 1px solid var(--line-strong); border-radius: var(--r-ctl);
  color: var(--text-2); padding: 6px 14px; cursor: pointer; font: inherit; }
</style>
