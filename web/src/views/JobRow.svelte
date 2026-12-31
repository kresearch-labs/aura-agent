<script lang="ts">
// One scheduled job: what it does, when, how it went, and everything you can do to it.
import { ask } from "../lib/ask";
import { scheduleOf, whenOf, type Schedule, type When } from "../lib/when";
import WhenPicker from "./WhenPicker.svelte";

export type Run = { ts: number; ok: boolean; note?: string; chat_id?: string; secs?: number | null };
export type Job = { id: string; task: string; when: string; next: string; paused: boolean; last: string;
  schedule?: Schedule; last_ok?: boolean | null; last_ts?: number | null; chat_id?: string; running?: boolean;
  waiting?: { id: string; tool?: string; target?: string; why?: string; args?: Record<string, string> } | null;
  history?: Run[] };

let { job, post, reload, openChat }: {
  job: Job;
  post: (url: string, body: unknown) => Promise<any>;
  reload: () => Promise<void>;
  openChat: (id: string) => void;
} = $props();

let busy = $state(false);
let error = $state("");
let removing = $state(false);
let showRuns = $state(false);
let editing = $state(false);
let text = $state("");
let when = $state<When>(whenOf());

const runs = $derived(job.history ?? []);
const clock = (ts: number) => new Date(ts * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const took = (secs?: number | null) => secs == null ? "" : secs < 60 ? ` · ${Math.max(1, Math.round(secs))}s` : ` · ${Math.round(secs / 60)} min`;

async function op(body: Record<string, unknown>): Promise<boolean> {
  if (busy) return false;
  busy = true;
  error = "";
  try {
    const out = await post(`/api/v1/jobs/${job.id}`, body);
    if (!out?.ok) { error = out?.error || "That didn't work."; return false; }
    await reload();
    return true;
  } finally { busy = false; }
}
function edit() {
  text = job.task;
  when = whenOf(job.schedule);
  error = "";
  editing = true;
}
async function save() {
  const schedule = when.kind === "keep" ? job.schedule : scheduleOf(when);
  if (!schedule) { error = "Choose when it should run."; return; }
  if (await op({ op: "edit", text, schedule })) editing = false;
}
</script>

<article class="job" aria-label={`scheduled job: ${job.task}`}>
  {#if editing}
    <form onsubmit={(e) => { e.preventDefault(); void save(); }}>
      <textarea rows={3} bind:value={text} maxlength={4000} aria-label="what the job does"></textarea>
      <WhenPicker bind:when keep={`Keep: ${job.when}`} />
      <div class="acts">
        <button class="go" disabled={busy || !text.trim()}>Save</button>
        <button type="button" class="dis" onclick={() => { editing = false; error = ""; }}>Cancel</button>
      </div>
    </form>
  {:else}
    <div class="top">
      <div class="what">{job.task}</div>
      <div class="acts">
        <button onclick={() => op({ op: "run" })} disabled={busy || job.running}>{job.running ? "Running…" : "Run now"}</button>
        <button onclick={edit} disabled={busy}>Edit</button>
        <button onclick={() => op({ op: job.paused ? "resume" : "pause" })} disabled={busy}>{job.paused ? "Resume" : "Pause"}</button>
        <button onclick={() => removing = true} disabled={busy}>Remove</button>
      </div>
    </div>
    <div class="info">
      {#if job.paused}<span class="tag">Paused</span>{/if}
      <span>{job.when}{job.paused || job.next === "—" ? "" : ` · next ${job.next}`}</span>
    </div>
  {/if}
  {#if error}<div class="bad" role="alert">{error}</div>{/if}

  {#if job.waiting}
    <div class="needs" role="group" aria-label="this job needs your OK">
      <b>Needs your OK{job.waiting.why ? `: ${job.waiting.why}` : ""}</b>
      <code>{job.waiting.tool}{job.waiting.target ? ` — ${job.waiting.target}` : ""}</code>
      {#each Object.entries(job.waiting.args ?? {}) as [name, value]}
        {#if value !== job.waiting.target}<div class="arg"><span>{name}</span> {value}</div>{/if}
      {/each}
      <div class="acts">
        <button class="go" disabled={busy} onclick={() => op({ op: "approve", approval: job.waiting?.id })}>Yes, this once</button>
        <button class="dis" disabled={busy} onclick={() => op({ op: "reject", approval: job.waiting?.id })}>No, skip it</button>
      </div>
    </div>
  {/if}

  {#if job.last}
    <div class="last">
      <span class={job.last_ok === false ? "bad" : ""}>{job.last_ok === false ? "✕ Last run failed" : job.last_ok ? "✓ Last run worked" : "Last run"}{job.last_ts ? `, ${clock(job.last_ts)}` : ""}</span>
      <span class="note">{job.last}</span>
      {#if job.chat_id}<button aria-label={`open run ${job.chat_id}`} onclick={() => openChat(job.chat_id!)}>Open run</button>{/if}
      {#if runs.length > 1}
        <button aria-expanded={showRuns} onclick={() => showRuns = !showRuns}>{showRuns ? "Hide past runs" : `Past runs (${runs.length})`}</button>
      {/if}
    </div>
  {/if}
  {#if showRuns}
    <ul class="runs" aria-label="past runs">
      {#each runs as run}
        <li>
          <span class={run.ok ? "" : "bad"}>{run.ok ? "✓" : "✕"} {clock(run.ts)}{took(run.secs)}</span>
          <span class="note">{run.note}</span>
          {#if run.chat_id}<button aria-label={`open the run of ${clock(run.ts)}`} onclick={() => openChat(run.chat_id!)}>Open</button>{/if}
        </li>
      {/each}
    </ul>
  {/if}

  {#if removing}
    <div class="ecard sure" role="alertdialog" aria-label="confirm removing this job" tabindex="-1" use:ask>
      <b>Remove this job?</b>
      <div>{job.task}</div>
      <div class="sub">It won't run again. The chats of its past runs stay.</div>
      <div class="acts">
        <button class="go" disabled={busy} onclick={async () => { if (await op({ op: "remove" })) removing = false; }}>Remove</button>
        <button class="dis" disabled={busy} onclick={() => removing = false}>Keep it</button>
      </div>
    </div>
  {/if}
</article>

<style>
.job { border: 1px solid var(--line); border-radius: var(--r-big); background: var(--raised); padding: 12px 16px;
  display: grid; gap: 6px; font-size: 13px; color: var(--text-2); min-width: 0; }
form { display: grid; gap: 10px; }
textarea { background: var(--bg); color: var(--text); border: 1px solid var(--line-strong); border-radius: var(--r-ctl);
  font: inherit; padding: 8px 10px; resize: vertical; }
.top { display: flex; gap: 16px; align-items: flex-start; justify-content: space-between; }
.what { color: var(--text); font-size: 14px; min-width: 0; overflow-wrap: anywhere; display: -webkit-box;
  -webkit-line-clamp: 3; line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
.acts { display: flex; gap: 4px; flex-shrink: 0; flex-wrap: wrap; }
button { background: none; border: 1px solid transparent; border-radius: var(--r-ctl); color: var(--text-2);
  cursor: pointer; font: inherit; font-size: 12.5px; padding: 4px 9px; }
button:hover:not(:disabled) { background: var(--hover); color: var(--text); }
button:disabled { opacity: .55; cursor: default; }
.go { background: var(--acc); color: var(--on-acc); font-weight: 600; }
.go:hover:not(:disabled) { background: var(--acc); color: var(--on-acc); filter: brightness(1.08); }
.dis { border-color: var(--line-strong); }
.info, .last { display: flex; gap: 8px; align-items: center; min-width: 0; color: var(--muted); font-size: 12.5px; }
.last > span:first-child, .runs li > span:first-child { flex-shrink: 0; }
.note { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tag { border: 1px solid var(--line-strong); border-radius: 999px; padding: 0 8px; font-size: 11.5px; }
.bad { color: var(--warn); }
.needs { border: 1px solid var(--warn); border-radius: var(--r-ctl); padding: 10px 12px; display: grid; gap: 6px; color: var(--text); }
.needs code, .arg { font-family: var(--mono, monospace); font-size: 12px; white-space: pre-wrap; overflow-wrap: anywhere; }
.arg span { color: var(--muted); }
.runs { list-style: none; margin: 0; padding: 6px 0 0; border-top: 1px solid var(--line); display: grid; gap: 2px; }
.runs li { display: flex; gap: 10px; align-items: center; font-size: 12.5px; }
.sure { display: grid; gap: 8px; color: var(--text); font-size: 13.5px; padding: 18px 20px; border: 1px solid var(--line); border-radius: var(--r-big); background: var(--raised); box-shadow: var(--shadow); }
.sub { color: var(--muted); font-size: 12.5px; }
</style>
