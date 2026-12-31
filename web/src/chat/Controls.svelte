<!-- Controls.svelte — the row under the message box: the model, how hard it
thinks and how much Aura asks. The same lists as /model, /think and /mode; in a
new chat the picks wait until the first message is sent. -->

<script lang="ts">
import { tick } from "svelte";
import { fetchApi } from "../lib/api";
import { ui } from "../lib/state.svelte";
import { askWords } from "../lib/words";
import { SWITCH_ROWS } from "../panel/switchData";

let { chatId = "", assist = "L2", mode = "act", onAsk }: {
  chatId?: string; assist?: string; mode?: string;
  onAsk: (assist: string, mode: string) => void | Promise<void>;
} = $props();

type Row = { id: string; name: string; about: string };
const THINK: Row[] = SWITCH_ROWS.find((row) => row.key === "think")!.options
  .map((o) => ({ id: o.value, name: o.value, about: o.meaning }));
const ASK: Row[] = [
  { id: "L1:act", name: "Ask before every change", about: "every file change and command" },
  { id: "L2:act", name: "Ask before risky steps", about: "installs, git push, what can't be undone" },
  { id: "L3:act", name: "Work on its own", about: "still asks before sending something out" },
  { id: ":plan", name: "Plan only", about: "reads and plans, changes nothing" },
  { id: ":discuss", name: "Talk only", about: "starts nothing" },
];

let open = $state<"" | "think" | "ask">("");
let menu = $state<HTMLElement>();
let opener: HTMLElement | null = null;
let fault = $state("");

const think = $derived(String((chatId ? ui.chatSettings.think || ui.chatSettings.thinking : ui.newChatPicks.think ?? ui.newChat.think) || "auto"));
const model = $derived(chatId ? ui.statusModel : ui.newChatPicks.model?.model ?? ui.newChat.model);
const rows = $derived(open === "think" ? THINK : ASK);
const chosen = $derived(open === "think" ? think : mode === "act" ? `${assist}:act` : `:${mode}`);

// What a new chat starts with, until something is picked here
$effect(() => {
  void ui.modelGen;
  if (chatId) return;
  void (async () => {
    try {
      const r = await fetchApi("/api/v1/new-chat", { headers: { "X-Aura-App": "1" } });
      if (r.ok) { const d = await r.json(); if (typeof d?.assist === "string") ui.newChat = d; }
    } catch { /* the usual start is shown */ }
  })();
});

async function show(which: "think" | "ask", e: MouseEvent) {
  if (open === which) { close(); return; }
  opener = e.currentTarget as HTMLElement;
  open = which; fault = "";
  await tick();
  (menu?.querySelector<HTMLElement>('[aria-checked="true"]') ?? menu?.querySelector<HTMLElement>("button"))?.focus();
}
function close(back = false) { open = ""; if (back) opener?.focus(); }
function keys(e: KeyboardEvent) {
  const all = [...(menu?.querySelectorAll<HTMLElement>("button") ?? [])];
  const at = all.indexOf(document.activeElement as HTMLElement);
  if (e.key === "Escape") close(true);
  else if (e.key === "ArrowDown") all[(at + 1) % all.length]?.focus();
  else if (e.key === "ArrowUp") all[(at <= 0 ? all.length : at) - 1]?.focus();
  else return;
  e.preventDefault(); e.stopPropagation();       // Esc here never stops the task
}
function left(e: FocusEvent) {
  const to = e.relatedTarget as Node | null;
  if (open && to && !(e.currentTarget as HTMLElement).contains(to)) close();
}
async function pick(id: string) {
  const which = open;
  close(true);
  if (which === "ask") {
    const [level, next] = id.split(":") as [string, string];
    await onAsk(level || assist, next);
    return;
  }
  if (!chatId) { ui.newChatPicks = { ...ui.newChatPicks, think: id }; return; }
  try {
    const r = await fetchApi(`/api/v1/chats/${encodeURIComponent(chatId)}/settings`, {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ set: { think: id }, permanent: false }) });
    if (!r.ok) throw new Error();
    ui.chatSettings = { ...ui.chatSettings, think: id };
    ui.panelGen++;
  } catch { fault = "thinking was not changed — try again"; }
}
</script>

<svelte:window onclick={(e) => { if (open && !(e.target as Element).closest?.(".ctl")) close(); }} />

<span class="ctl" onfocusout={left}>
  {#if open}
    <span class="menu" role="menu" tabindex="-1" bind:this={menu} onkeydown={keys}
          aria-label={open === "think" ? "how hard the model thinks" : "how much Aura asks"}>
      {#each rows as row (row.id)}
        <button role="menuitemradio" aria-checked={row.id === chosen} onclick={() => void pick(row.id)}>
          <span class="tick" aria-hidden="true">{row.id === chosen ? "✓" : ""}</span>
          <span class="nm">{row.name}</span><span class="ab">{row.about}</span>
        </button>
      {/each}
    </span>
  {/if}
  <button class="pick model" title="The model of this chat" onclick={() => { close(); ui.modelPicker = "chat"; }}>
    <span class="cut">{model || "choose a model"}</span><span aria-hidden="true">▾</span></button>
  <button class="pick think" aria-haspopup="menu" aria-expanded={open === "think"}
          title="How hard the model thinks" onclick={(e) => void show("think", e)}>
    thinking: {think}<span aria-hidden="true">▾</span></button>
  <button class="pick assist" aria-haspopup="menu" aria-expanded={open === "ask"}
          data-assist={assist} data-mode={mode} title="How much Aura asks (Shift+Tab)"
          onclick={(e) => void show("ask", e)}>
    {askWords(mode, assist).toLowerCase()}<span aria-hidden="true">▾</span></button>
</span>
{#if fault}<span class="fault" role="alert">{fault}</span>{/if}

<style>
/* the menu is placed by the whole row (Box.svelte .hint), so it never leaves the window */
.ctl { display: inline-flex; flex-wrap: wrap; gap: 2px; min-width: 0; }
.pick { display: inline-flex; align-items: center; gap: 5px; max-width: 100%; background: none; border: none;
  color: var(--text-2); cursor: pointer; border-radius: var(--r-ctl); padding: 3px 8px; font: inherit; font-size: 12.5px; }
.pick:hover, .pick[aria-expanded="true"] { background: var(--hover); color: var(--text); }
.cut { max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.menu { position: absolute; bottom: calc(100% + 6px); left: 0; z-index: 25; display: grid; padding: 5px;
  width: min(440px, 100%); background: var(--raised); border: 1px solid var(--line-2);
  border-radius: var(--r-card); box-shadow: var(--pop); }
.menu button { display: grid; grid-template-columns: 14px auto 1fr; gap: 8px; align-items: baseline;
  background: none; border: none; cursor: pointer; text-align: left; padding: 7px 9px; font: inherit;
  font-size: 13px; color: var(--text); border-radius: var(--r-ctl); }
.menu button:hover, .menu button:focus-visible { background: var(--hover); outline: none; }
.tick { color: var(--acc); }
.ab { color: var(--muted); font-size: 12px; text-align: right; }
.fault { color: var(--err); }
</style>
