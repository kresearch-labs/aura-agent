
<script lang="ts">
import { fetchApi } from "../../lib/api";
import { onMount } from "svelte";
let { id, hash, payload }: {
  id: string; hash?: string;
  payload: { prompt?: string; login?: string; plain_http?: boolean; help_url?: string; steps?: string[]; hash?: string };
} = $props();

let answer = $state("");
// a sign-in: name, password and code in one card, sent together
let login = $state({ user: "", password: "", totp: "" });
const ready = $derived(payload.login ? !!login.user.trim() && !!login.password : !!answer);
let sent = $state(false);
let cleared = $state(false);
let skipped = $state(false);
let pending = $state(false);
let answerError = $state("");
let showMore = $state(false);
let cardEl = $state<HTMLElement>();
onMount(() => { cardEl?.focus(); });

async function send(skip = false) {
  if (!skip && !ready || pending || cleared) return;
  const requestId = id;
  const requestHash = hash || (payload as { hash?: string }).hash || "";
  const a = skip ? "{}" : payload.login ? JSON.stringify(login) : answer;
  pending = true;
  answerError = "";
  try {
    const r = await fetchApi(`/api/v1/requests/${requestId}`, {
      method: "POST",
      headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ hash: requestHash, answer: a }),
    });
    if (!r.ok) throw new Error("answer rejected");
    const currentHash = hash || (payload as { hash?: string }).hash || "";
    if (id !== requestId || currentHash !== requestHash) return;
    sent = true;
    answer = "";
    login = { user: "", password: "", totp: "" };
    skipped = skip;
    cleared = true;
    document.querySelector<HTMLTextAreaElement>(".field")?.focus();
  } catch {
    const currentHash = hash || (payload as { hash?: string }).hash || "";
    if (id === requestId && currentHash === requestHash) {
      answerError = "The answer was not accepted. Try again.";
    }
  } finally {
    pending = false;
  }
}
</script>

{#if cleared}
  <div class="note mono">{skipped ? "(skipped — no login given)" : payload.login ? "(login sent — the AI never sees it)" : "(done — the answer went to Aura's code, not the page)"}</div>
{:else}
  <div class="card" bind:this={cardEl} role="alertdialog" aria-label="hidden box" tabindex="-1">
    <div class="q">{payload.prompt || "Aura needs a secret"}</div>
    {#if payload.steps?.length}
      <ol class="secret-steps">
        {#each payload.steps as step}<li>{step}</li>{/each}
      </ol>
    {/if}
    {#if payload.login}
      {#if payload.plain_http}<div class="answererr">⚠ This page isn't encrypted. Others on the network could read what you send it.</div>{/if}
      <div class="login">
        <input class="pw" bind:value={login.user} aria-label="user name or email" placeholder="user name or email" autocomplete="off" disabled={pending} />
        <input type="password" class="pw" bind:value={login.password} aria-label="password" placeholder="password" autocomplete="off"
               disabled={pending} onkeydown={(e) => { if (e.key === "Enter") void send(); }} />
        {#if showMore}<input type="password" class="pw" bind:value={login.totp} aria-label="one-time-code secret" placeholder="one-time-code secret"
               autocomplete="off" disabled={pending} />
        {:else}<button class="more" onclick={() => showMore = true}>This site also asks for a code from an app</button>{/if}
      </div>
      <button class="btn" onclick={() => void send()} disabled={pending || !ready}>Save and sign in</button>
      <button class="skip" onclick={() => void send(true)} disabled={pending}>Not now</button>
    {:else}
      <input type="password" class="pw mono" bind:value={answer} aria-label="the hidden box"
             autocomplete="off" disabled={pending} onkeydown={(e) => { if (e.key === "Enter") void send(); }} />
      <button class="btn" onclick={() => void send()} disabled={pending || !ready}>Send</button>
    {/if}
    {#if answerError}<div class="answererr" role="alert">{answerError}</div>{/if}
    <div class="why mono">
      <span>{payload.login
        ? `The AI never sees it. Aura saves it with your keys and uses it only on ${payload.login}; remove it in Settings, under Safety and keys.`
        : "What you type goes to Aura's code, never to the model."}</span>
      {#if payload.help_url}
        <a href={payload.help_url} onclick={(e) => { e.preventDefault(); void fetchApi("/api/v1/open-link", { method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" }, body: JSON.stringify({ url: payload.help_url }) }); }}>how?</a>
      {/if}
    </div>
  </div>
{/if}

<style>
.card { border: 1px solid var(--line-strong); border-radius: 6px; padding: 10px 12px; margin: 6px 0; background: var(--raised); }
.q { color: var(--text); margin-bottom: 6px; }
.secret-steps { margin: 6px 0 10px; padding-left: 22px; color: var(--text-2);
  font-size: 12.5px; white-space: pre-wrap; }
.pw { width: 100%; background: var(--bg); border: 1px solid var(--line-strong); color: var(--text); border-radius: 4px; padding: 6px 10px; letter-spacing: 0; font: inherit; }
.btn { background: var(--accent); color: var(--on-accent); border: none; border-radius: 4px; padding: 4px 14px; margin-top: 6px; cursor: pointer; }
.login { display: grid; gap: 6px; }
.more { justify-self: start; background: none; border: none; padding: 2px 0; color: var(--text-2); cursor: pointer;
  font: inherit; font-size: 12.5px; text-decoration: underline; }
.skip { background: none; border: 1px solid var(--line-strong); color: var(--text-2); border-radius: 4px;
  padding: 4px 14px; margin: 6px 0 0 6px; cursor: pointer; font: inherit; }
.why { color: var(--muted); font-size: 12px; margin-top: 6px; }
.note { color: var(--muted); padding: 4px 0; }
</style>
