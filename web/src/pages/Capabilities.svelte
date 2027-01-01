<!-- Capabilities.svelte — the engine capability map (design targets 11/12,
workflow 4). One read-only aggregation of the existing app data (library,
commands/options, scheduled, agents, safety, models, settings, health), with
counts, representative rows and links into each home. Team keeps the design's
connection-state-only representation; its full screens come later. -->

<script lang="ts">
import { fetchApi } from "../lib/api";
import { onMount } from "svelte";
import { ui } from "../lib/state.svelte";
import { nav } from "../lib/router";
import { teamLine } from "../lib/team";

type Row = { text: string; to?: string; detail?: string };
type Section = { name: string; to: string; note: string; rows: Row[] };

let sections = $state<Section[]>([]);
let q = $state("");
let loaded = $state(false);

async function jget(u: string): Promise<any> {
  try {
    const r = await fetchApi(u, { headers: { "X-Aura-App": "1" } });
    return r.ok ? r.json() : null;
  } catch { return null; }
}
const count = (a: unknown[] | null | undefined) => Array.isArray(a) ? a.length : 0;

function jump(to: string) {
  ui.workTab = "";
  nav(to);
}

onMount(async () => {
  const [persona, cmds, opts, skills, mcp, tools, custom, hooks, jobs, agents,
         safety, models, team, channels] = await Promise.all([
    jget("/api/v1/persona"), jget("/api/v1/commands"), jget("/api/v1/options"),
    jget("/api/v1/library/skills"), jget("/api/v1/library/mcp"),
    jget("/api/v1/library/tools"), jget("/api/v1/library/commands"),
    jget("/api/v1/library/hooks"), jget("/api/v1/jobs"), jget("/api/v1/agents"),
    jget("/api/v1/safety"), jget("/api/v1/models"), jget("/api/v1/team/status"),
    jget("/api/v1/channels"),
  ]);

  const out: Section[] = [
    {
      name: "Persona", to: "persona",
      note: persona ? (persona.enabled ? "on — pblocks judge and learn" : "off — plain Aura") : "",
      rows: [ { text: "pblocks in the collection", detail: String(count(persona?.blocks)) },
              ...count(persona?.blocks) > 0 ? (persona.blocks as any[]).slice(0, 4).map((b) =>
                ({ text: b.name, detail: b.purpose })) : [] ],
    },
    {
      name: "Command & option discovery", to: "commands", note: "the live registries",
      rows: [ { text: "slash commands", detail: String(count(cmds?.commands)), to: "commands" },
              { text: "options with descriptions", detail: String(count(opts?.options)), to: "commands" },
              { text: "options changed from default",
                detail: String((opts?.options ?? []).filter((o: any) => o.changed).length), to: "settings" } ],
    },
    {
      name: "Library", to: "library", note: "skills, MCP, tools, custom commands, hooks",
      rows: [ { text: "skills installed", detail: String(count(skills?.skills)) },
              { text: "MCP servers added", detail: String(count(mcp?.added)),
                to: "library" },
              { text: "tool groups", detail: String(count(tools?.groups)) },
              { text: "custom commands", detail: String(count(custom?.commands)) },
              { text: "hooks", detail: String(count(hooks?.hooks)),
                to: hooks?.hooks?.[0]?.name ? "library" : undefined },
              ...(custom?.commands ?? []).slice(0, 3).map((c: any) =>
                ({ text: c.name, detail: c.what })) ],
    },
    {
      name: "Scheduled", to: "jobs", note: "when Aura works while you're away",
      rows: [ { text: "jobs on the schedule", detail: String(count(jobs?.jobs)) },
              ...(jobs?.jobs ?? []).slice(0, 3).map((j: any) =>
                ({ text: j.task, detail: j.next ? `next: ${j.next}` : "" })) ],
    },
    {
      name: "Background agents", to: "agents", note: "start subagents, message them, stop them, read their results",
      rows: [ { text: "agents running or waiting", detail: String(count(agents?.list)) },
              ...(agents?.list ?? []).slice(0, 3).map((a: any) =>
                ({ text: a.name, detail: a.status })) ],
    },
    {
      name: "Safety", to: "safety", note: "keys, grades, approvals, protected files",
      rows: [ { text: "doctor findings", detail: String(count(safety?.doctor)), to: "safety" },
              { text: "registered channels",
                detail: String(count(channels?.channels)), to: "safety" } ],
    },
    {
      name: "Insights", to: "insights", note: "what runs cost and learn",
      rows: [ { text: "context and cost cards", to: "insights" } ],
    },
    {
      name: "Models", to: "help", note: (models?.models?.[0]?.name ? `${count(models?.models)} configured` : ""),
      rows: (models?.models ?? []).slice(0, 4).map((m: any) =>
        ({ text: m.id || m.name, detail: m.scope || "" })),
    },
    {
      name: "Settings, gateway & health", to: "settings",
      note: "search first — options live beside the work",
      rows: [ { text: "all options with undo", to: "settings" },
              { text: "gateway and doctor", to: "safety" },
              { text: "developer health page", to: "dev" } ],
    },
  ];
  const t = team?.team ?? {};
  out.push({
    name: "Team", to: "team",
    note: teamLine(t),
    rows: [ { text: "the Teams app opens from the Team view; connection state lives here and in the right panel" } ],
  });

  sections = out;
  loaded = true;
});

const flatCount = $derived(sections.reduce((n, s) => n + s.rows.length, 0));
const shown = $derived.by(() => {
  const ql = q.trim().toLowerCase();
  if (!ql) return sections;
  return sections.map((s) => ({
    ...s,
    rows: s.rows.filter((r) => `${r.text} ${r.detail ?? ""} ${s.name}`.toLowerCase().includes(ql)),
  })).filter((s) => s.rows.length > 0 || s.name.toLowerCase().includes(ql));
});
</script>

<div class="measure">
  <header>
    <h1>Capability map</h1>
    <p class="muted">The engine's homes in one map, with what actually exists behind each. Team opens the team's own Teams app.</p>
  </header>
  <div class="bar">
    <input bind:value={q} placeholder="filter capability rows…" aria-label="filter capability rows" />
    <span class="muted sm">{flatCount} rows</span>
  </div>

  {#if !loaded}<div class="muted">reading the engine…</div>{/if}
  {#each shown as s (s.name)}
    <section>
      <h2><button class="jump" onclick={() => jump(s.to)}>{s.name} ↗</button>
        {#if s.note}<span class="note muted">{s.note}</span>{/if}</h2>
      {#each s.rows as r, i (r.text + i)}
        <div class="row">
          {#if r.to}<button class="jump rowtext" onclick={() => jump(r.to!)}>{r.text}</button>
          {:else}<span class="rowtext">{r.text}</span>{/if}
          {#if r.detail}<span class="detail">{r.detail}</span>{/if}
        </div>
      {/each}
    </section>
  {:else}
    {#if loaded}<div class="muted">nothing matches.</div>{/if}
  {/each}
</div>

<style>
.measure { max-width: 780px; margin: 0 auto; padding: 24px 20px 64px; color: var(--text); }
h1 { font-size: 20px; margin: 0 0 4px; }
h2 { font-size: 14px; margin: 20px 0 2px; display: flex; align-items: baseline; gap: 10px; }
p { margin: 0; }
.muted { color: var(--muted); }
.sm { font-size: 12px; }
.bar { display: flex; gap: 12px; align-items: center; margin: 14px 0 4px; }
.bar input { flex: 1; background: var(--bg); color: var(--text); border: 1px solid var(--line);
             border-radius: 4px; padding: 6px 9px; font: inherit; font-size: 12.5px; }
input:focus-visible, button:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
section { border-top: 1px solid var(--line); padding-top: 6px; margin-top: 14px; }
.note { font-size: 11.5px; font-weight: 400; }
.row { display: flex; gap: 10px; align-items: baseline; padding: 3px 0; }
.rowtext { font-size: 12.5px; }
.detail { color: var(--muted); font-size: 12px; margin-left: auto; text-align: right; min-width: 80px; }
.jump { background: none; border: none; padding: 0; font: inherit; cursor: pointer;
        color: var(--accent); text-align: left; }
.jump:hover { text-decoration: underline; }
h2 .jump { color: var(--text); font-weight: 600; }
h2 .jump:hover { color: var(--accent); }
</style>
