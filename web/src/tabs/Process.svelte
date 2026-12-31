<!-- Process.svelte — B.12: output follows the end, input line when waiting.
Search over the output buffer; Restart (same command, fresh process). -->

<script lang="ts">
import { fetchApi } from "../lib/api";
import { onMount } from "svelte";
import { ansiSegments } from "../lib/ansi";
import Secret from "../chat/cards/Secret.svelte";
import { programFailed, programWords } from "../lib/words";
import { selectionDetail, takePendingSelection } from "./process-selection";

let { chatId = "", pollMs = 2000 }: { chatId?: string; pollMs?: number } = $props();

type Proc = { id: string; name?: string; cmd?: string; pid?: number; port?: number | null;
              running?: boolean; waiting?: boolean; chat?: string; chat_id?: string;
              request?: string; request_id?: string;
              exit_code?: number | null; stopped?: boolean; prompt?: string; chat_title?: string };
type SecretRequest = { id: string; hash: string; chat?: string; process?: string; process_id?: string;
  payload: { prompt?: string; help_url?: string; steps?: string[]; hash?: string } };
type InputRoute = { kind: "none" | "plain" | "secret" | "unavailable";
  request?: SecretRequest; text?: string };

let procs = $state<Proc[]>([]);
let cur = $state("");
let lines = $state<string[]>([]);
let next = $state(0);
let draft = $state("");
let draftVersion = 0;
let needle = $state("");
let outEl = $state<HTMLPreElement>();
let secretRequests = $state<SecretRequest[]>([]);
let requestGeneration = 0;
let processGeneration = 0;
let viewGeneration = 0;
const pendingPulls = new Set<string>();
// output follows the end: fresh lines autoscroll only while the
// reader already sits at the bottom (a scroll up pins the view).
let atEnd = $state(true);
let operationResult = $state<{ ok: boolean; text: string } | null>(null);
let requestedProcess = "";

function onSelectProcess(event: Event) {
  const detail = selectionDetail(event);
  if (detail?.chatId !== chatId) return;
  requestedProcess = detail.processId;
  if (procs.some((process) => process.id === requestedProcess)) selectProcess(requestedProcess);
}

function onScroll() {
  if (!outEl) return;
  atEnd = outEl.scrollTop + outEl.clientHeight >= outEl.scrollHeight - 8;
}

const shown = $derived(
  needle ? lines.filter((l) => l.toLowerCase().includes(needle.toLowerCase())) : lines);

$effect(() => {
  void shown; void atEnd;
  const el = outEl;
  if (!el) return;
  el.addEventListener("scroll", onScroll);
  if (atEnd) el.scrollTop = el.scrollHeight;
  return () => el.removeEventListener("scroll", onScroll);
});

async function refreshProcs() {
  const generation = ++processGeneration;
  const sourceChat = chatId;
  try {
    const r = await fetchApi("/api/v1/processes", { headers: { "X-Aura-App": "1" } });
    if (!r.ok) return;
    const list = (((await r.json()).list ?? []) as Proc[]);
    if (generation !== processGeneration || sourceChat !== chatId) return;
    procs = list;
    if (requestedProcess) {
      if (procs.some((process) => process.id === requestedProcess)) {
        selectProcess(requestedProcess);
        requestedProcess = "";
      } else if (cur && !procs.some((process) => process.id === cur)) selectProcess("");
    } else if (!cur && procs.length) selectProcess((here[0] ?? procs[0])!.id);
    else if (cur && !procs.some((p) => p.id === cur)) selectProcess("");
  } catch { /* retain the last good process list until the next poll */ }
}

async function pull() {
  if (!cur) return;
  const id = cur;
  const sourceChat = chatId;
  const generation = viewGeneration;
  const after = next;
  const key = `${generation}:${sourceChat}:${id}:${after}`;
  if (pendingPulls.has(key)) return;
  pendingPulls.add(key);
  try {
    const r = await fetchApi(`/api/v1/processes/${id}/output?after=${after}`,
                          { headers: { "X-Aura-App": "1" } });
    if (!r.ok) return;
    const d = await r.json();
    if (generation !== viewGeneration || id !== cur || sourceChat !== chatId) return;
    lines = [...lines, ...(d.lines ?? [])].slice(-3000);
    next = d.next ?? next;
  } catch { /* a later cursor read retries after transport recovery */ }
  finally { pendingPulls.delete(key); }
}

async function refreshSecretRequest() {
  const generation = ++requestGeneration;
  const requestedChat = chatId;
  if (!requestedChat) { secretRequests = []; return; }
  try {
    const r = await fetchApi("/api/v1/requests", { cache: "no-store", headers: { "X-Aura-App": "1" } });
    if (!r.ok) return;
    const d = await r.json();
    if (generation !== requestGeneration || requestedChat !== chatId) return;
    // A chat tag alone does not associate a secret request with a process.
    secretRequests = (d.open ?? []).filter((request: SecretRequest & { kind?: string }) =>
      request.kind === "secret" && request.chat === requestedChat);
  } catch { /* the next process poll retries the shared request list */ }
}

// This chat's programs come first; another chat's are named after it.
const here = $derived(procs.filter((p) => !elsewhere(p)));
const others = $derived(procs.filter(elsewhere));
function elsewhere(p: Proc): boolean { return procChat(p) !== "" && procChat(p) !== chatId; }

function procChat(p: Proc): string { return p.chat ?? p.chat_id ?? ""; }
function procRequest(p: Proc): string { return p.request_id ?? p.request ?? ""; }
function requestProcess(r: SecretRequest): string { return r.process_id ?? r.process ?? ""; }

const inputRoute = $derived.by((): InputRoute => {
  const p = procOf(cur);
  if (!p?.waiting) return { kind: "none" };
  const ownerChat = procChat(p);
  const requestId = procRequest(p);
  const request = secretRequests.find((candidate) => {
    const processId = requestProcess(candidate);
    const linked = (requestId !== "" && requestId === candidate.id)
      || (processId !== "" && processId === p.id);
    return linked && (ownerChat === "" || ownerChat === chatId)
      && (requestId === "" || requestId === candidate.id)
      && (processId === "" || processId === p.id);
  });
  if (request) return { kind: "secret", request };
  if (ownerChat && ownerChat !== chatId) {
    return { kind: "unavailable", text:
      `This program waits for an answer in another chat${p.chat_title ? `, “${p.chat_title}”` : ""}. Open that chat to answer it.` };
  }
  if (ownerChat === chatId && chatId && requestId === ""
      && secretRequests.every((candidate) => {
        const processId = requestProcess(candidate);
        return processId !== "" && processId !== p.id;
      })) return { kind: "plain" };
  return { kind: "unavailable", text:
    "Aura can't tell which question this program is asking, so it can't be answered here." };
});

$effect(() => {
  void chatId;
  viewGeneration++;
  lines = [];
  next = 0;
  secretRequests = [];
  operationResult = null;
  requestedProcess = "";
  void refreshSecretRequest();
});

onMount(() => {
  requestedProcess = takePendingSelection(chatId);
  window.addEventListener("aura:select-process", onSelectProcess);
  void refreshProcs();
  const iv = setInterval(() => { void refreshProcs(); void pull(); void refreshSecretRequest(); }, pollMs);
  return () => {
    clearInterval(iv);
    window.removeEventListener("aura:select-process", onSelectProcess);
    viewGeneration++;
    processGeneration++;
    requestGeneration++;
  };
});

function selectProcess(id: string) {
  if (id === cur) return;
  viewGeneration++;
  cur = id;
  next = 0;
  lines = [];
  operationResult = null;
}

function editDraft(event: Event) {
  draft = (event.currentTarget as HTMLInputElement).value;
  draftVersion++;
}

async function mutation(id: string, action: "input" | "stop" | "restart", text?: string) {
  const sourceChat = chatId;
  const generation = viewGeneration;
  const startedDraftVersion = draftVersion;
  const r = await fetchApi(`/api/v1/processes/${id}/${action}`, {
    method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
    body: JSON.stringify(action === "input" ? { text } : {}),
  });
  const d = await r.json().catch(() => ({}));
  const accepted = r.ok && d?.ok === true;
  if (generation !== viewGeneration || sourceChat !== chatId || id !== cur) return null;
  operationResult = {
    ok: accepted,
    text: accepted ? String(d.note || (action === "input" ? "sent" : `${action} requested`))
      : String(d?.error || `request failed (${r.status})`),
  };
  if (action === "input" && accepted && draftVersion === startedDraftVersion) draft = "";
  return accepted;
}

async function send() {
  if (!draft || !cur || inputRoute.kind !== "plain") return;
  const id = cur;
  const sourceChat = chatId;
  const generation = viewGeneration;
  operationResult = { ok: true, text: "sending input…" };
  try { await mutation(id, "input", draft); }
  catch (error) {
    if (generation === viewGeneration && sourceChat === chatId && id === cur) {
      operationResult = { ok: false, text: String(error) };
    }
  }
}

async function stop(id: string) {
  const sourceChat = chatId;
  const generation = viewGeneration;
  operationResult = { ok: true, text: "requesting stop…" };
  try {
    const accepted = await mutation(id, "stop");
    if (accepted && generation === viewGeneration && sourceChat === chatId) await refreshProcs();
  } catch (error) {
    if (generation === viewGeneration && sourceChat === chatId && id === cur) {
      operationResult = { ok: false, text: String(error) };
    }
  }
}

async function restart(id: string) {
  const sourceChat = chatId;
  const generation = viewGeneration;
  operationResult = { ok: true, text: "requesting restart…" };
  try {
    const accepted = await mutation(id, "restart");
    if (!accepted || generation !== viewGeneration || sourceChat !== chatId || id !== cur) return;
    next = 0;
    lines = [];
    viewGeneration++;
    await refreshProcs();
  } catch (error) {
    if (generation === viewGeneration && sourceChat === chatId && id === cur) {
      operationResult = { ok: false, text: String(error) };
    }
  }
}

function procOf(id: string): Proc | undefined { return procs.find((p) => p.id === id); }
</script>

<div class="ptab">
  {#snippet head(p: Proc)}
    <button class="head" class:sel={p.id === cur} data-process-id={p.id} title={p.cmd}
            onclick={() => { requestedProcess = ""; selectProcess(p.id); }}>
      {p.name || p.cmd}{#if p.port} · port {p.port}{/if}
      · <span class:bad={programFailed(p)}>{programWords(p)}</span>
    </button>
  {/snippet}
  <div class="heads">
    {#each here as p (p.id)}{@render head(p)}
    {:else}<div class="none">Nothing has been started in this chat. Programs Aura leaves running, like a local website, show here.</div>
    {/each}
  </div>
  {#if others.length}
    <div class="none">In other chats</div>
    <div class="heads">
      {#each others as p (p.id)}
        <span class="other">{@render head(p)}{#if p.chat_title}<span class="none">{p.chat_title}</span>{/if}</span>
      {/each}
    </div>
  {/if}

  {#if cur}
    <div class="bar">
      {#if procOf(cur)?.running}<button class="stp" onclick={() => stop(cur)}>Stop</button>{/if}
      <button class="rst" onclick={() => restart(cur)}>{procOf(cur)?.running ? "Restart" : "Start again"}</button>
      <input class="srch mono" bind:value={needle} placeholder="search the output…"
             aria-label="search the process output" />
    </div>
    {#if operationResult}
      <div class="operation" class:operation-error={!operationResult.ok}
           role={operationResult.ok ? "status" : "alert"}>{operationResult.text}</div>
    {/if}
    <pre class="out mono" role="log" aria-label="process output" data-following={atEnd}
         bind:this={outEl}>{#each shown as ln, i (i)}<div class="ln">{#each ansiSegments(ln) as s}{#if s.cls}<span class={s.cls}>{s.t}</span>{:else}{s.t}{/if}{/each}</div>{/each}</pre>
    {#if procOf(cur)?.waiting}
      {#if inputRoute.kind === "secret" && inputRoute.request}
        {#key `${inputRoute.request.id}:${inputRoute.request.hash}`}
          <Secret id={inputRoute.request.id} hash={inputRoute.request.hash} payload={inputRoute.request.payload} />
        {/key}
      {:else if inputRoute.kind === "plain"}
        <div class="wait">
          <span class="wa">{procOf(cur)?.prompt || "The program is waiting for an answer:"}</span>
          <input class="in mono" value={draft} aria-label="type to the program"
                 oninput={editDraft}
                 onkeydown={(e) => { if (e.key === "Enter") void send(); }} />
          <button class="snd" onclick={send}>send</button>
        </div>
      {:else if inputRoute.kind === "unavailable"}
        <div class="wait input-unavailable" role="status">{inputRoute.text}</div>
      {/if}
    {/if}
  {/if}
</div>

<style>
.ptab { padding: 10px 16px; display: grid; gap: 8px; align-content: start; }
.heads { display: flex; gap: 6px; flex-wrap: wrap; }
.head { background: none; border: 1px solid var(--line); border-radius: 4px;
  color: var(--text-2); padding: 2px 8px; cursor: pointer; font: inherit; font-size: 12px; }
.head .bad { color: var(--err); }
.other { display: inline-flex; gap: 6px; align-items: center; }
.head.sel { color: var(--accent); border-color: var(--accent); }
.none { color: var(--muted); font-size: 12.5px; }
.bar { display: flex; gap: 8px; align-items: center; }
.stp, .rst { background: none; border: 1px solid var(--line-strong); color: var(--text-2);
  border-radius: 4px; padding: 2px 10px; cursor: pointer; font: inherit; font-size: 12px; }
.srch { flex: 1; background: var(--bg); border: 1px solid var(--line); color: var(--text);
  border-radius: 4px; padding: 3px 8px; font: inherit; font-size: 12px; }
.operation { color: var(--text-2); font-size: 12px; }
.operation-error { color: var(--err); }
.out { background: var(--raised); border: 1px solid var(--line); border-radius: 4px;
  padding: 8px 10px; max-height: 50vh; overflow: auto; color: var(--text-2);
  font-size: 12px; white-space: pre-wrap; margin: 0; }
.ln { min-height: 1.45em; }
.ln:empty::after { content: "\a0"; }
.ok { color: var(--ok); }
.err { color: var(--err); }
.dim { color: var(--muted); }
.info { color: var(--info, var(--accent)); }
.wait { display: flex; gap: 8px; align-items: center; }
.wa { color: var(--muted); font-size: 12.5px; }
.in { flex: 1; background: var(--bg); border: 1px solid var(--line-strong); color: var(--text);
  border-radius: 4px; padding: 4px 8px; font: inherit; }
.snd { background: var(--accent); color: var(--on-accent); border: none; border-radius: 4px;
  padding: 3px 12px; cursor: pointer; font: inherit; font-size: 12px; }
</style>
