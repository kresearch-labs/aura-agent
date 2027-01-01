<!-- ModelPicker.svelte — the one list of models: search, the one in use first,
only setups that exist, and what each model can do when the server says so.
Opened by /model (this chat) and by Settings → Models (this chat or new chats). -->

<script lang="ts">
import { api } from "../lib/api";
import { withoutInlineStyle } from "../lib/modal";
import { ui } from "../lib/state.svelte";
import { searchRows } from "../lib/search";
import { Command, Dialog } from "bits-ui";

type Choice = { setup: string; model: string; answers: boolean; why: string; cloud: boolean | null;
  tools: boolean | null; thinking: boolean | null; vision: boolean | null; context: number | null; uses?: number | null };
type Pick = { setup: string; model: string } | null;

let choices = $state<Choice[] | null>(null);
let using = $state<Pick>(null);
let search = $state("");
let picked = $state("");
let fault = $state("");
let busy = $state(false);
let turn = 0;

const open = $derived(ui.modelPicker !== "");
const forChat = $derived(ui.modelPicker === "chat");

async function load() {
  const mine = ++turn;
  const scope = ui.modelPicker, chat = ui.currentChatId;
  choices = null; fault = ""; search = ""; using = null;
  const r = await api<{ choices: Choice[]; chat: Pick; default: Pick }>(
    `/models/choices?chat=${encodeURIComponent(chat)}`);
  if (mine !== turn) return;
  if (r.error || !r.data) { choices = []; fault = "The models could not be read. Close this and try again."; return; }
  using = scope === "chat" ? r.data.chat ?? (chat ? null : ui.newChatPicks.model) ?? r.data.default : r.data.default;
  choices = r.data.choices;
}
$effect(() => { if (open) void load(); else turn++; });

const size = (n: number) => n >= 1_000_000 ? `${+(n / 1_048_576).toFixed(1)}M` : `${Math.round(n / 1024)}K`;
function about(c: Choice): string {
  if (!c.answers) return c.why;
  return [c.cloud ? "cloud" : "", c.tools ? "tools" : c.tools === false ? "no tools" : "",
    c.thinking ? "thinking" : "", c.vision ? "pictures" : "",
    c.uses ? `uses ${size(c.uses)}` : c.context ? `up to ${size(c.context)}` : ""].filter(Boolean).join(" · ");
}
const isUsed = (c: Choice) => c.model === using?.model && c.setup === using?.setup;
const rows = $derived((choices ?? []).map((c) => ({
  id: `${c.setup}|${c.model}`, label: c.model, words: c.setup, hint: about(c), choice: c,
  group: isUsed(c) ? "in use" : c.setup })));
const groups = $derived(["in use", ...new Set((choices ?? []).map((c) => c.setup))]);
const found = $derived(searchRows(rows, groups, search));
$effect(() => { picked = found[0]?.rows[0]?.id ?? ""; });

function close() { ui.modelPicker = ""; }

async function choose(c: Choice) {
  if (busy) return;
  if (!c.answers) { fault = `${c.setup} is ${c.why === "needs its key" ? "waiting for its key" : "not answering — start it, then open this list again"}.`; return; }
  if (isUsed(c)) { close(); return; }
  if (forChat && !ui.currentChatId) {      // The new chat takes it with its first message
    ui.newChatPicks = { ...ui.newChatPicks, model: { setup: c.setup, model: c.model } };
    close();
    return;
  }
  busy = true; fault = "";
  try {
    const r = await api<{ ok?: boolean }>("/models/use", { method: "POST", body: JSON.stringify(
      forChat ? { id: c.setup, model: c.model, scope: "chat", chat_id: ui.currentChatId }
              : { id: c.setup, model: c.model, scope: "default" }) });
    if (r.error || r.data?.ok !== true) { fault = r.error || "The model was not changed."; return; }
    ui.modelGen++;
    close();
  } finally { busy = false; }
}
</script>

<Dialog.Root bind:open={() => open, (v) => { if (!v) close(); }}>
  <Dialog.Portal>
    <Dialog.Overlay>
      {#snippet child({ props })}
        <div {...withoutInlineStyle(props)} class="paloverlay" onclick={close}></div>
      {/snippet}
    </Dialog.Overlay>
    <Dialog.Content preventScroll={false} preventOverflowTextSelection={false}>
      {#snippet child({ props })}
        <div {...withoutInlineStyle(props)} class="mpick">
          <Dialog.Title class="mptitle">{forChat ? "Model for this chat" : "Model for new chats"}</Dialog.Title>
          <Command.Root bind:value={picked} shouldFilter={false} label="models">
            <Command.Input autofocus class="mpin" placeholder="Search your models"
              oninput={(e) => (search = (e.target as HTMLInputElement).value)} />
            <Command.List aria-label="Models" tabindex={0}>
              {#each found as g (g.name)}
                <Command.Group>
                  <Command.GroupHeading class="mpgroup">{g.name}</Command.GroupHeading>
                  <Command.GroupItems>
                    {#each g.rows as row (row.id)}
                      <Command.Item value={row.id} onSelect={() => void choose(row.choice)}>
                        <span class="mpname" class:off={!row.choice.answers}>{row.label}</span><span class="mphint">{row.hint}</span>
                      </Command.Item>
                    {/each}
                  </Command.GroupItems>
                </Command.Group>
              {/each}
              {#if choices === null}
                <div class="mpempty" role="status">Looking for your models…</div>
              {:else if !rows.length && !fault}
                <div class="mpempty">No models yet. Add one in Settings → Models.</div>
              {:else if !found.length && search.trim()}
                <div class="mpempty">No model matches “{search}”.</div>
              {/if}
            </Command.List>
          </Command.Root>
          {#if fault}<div class="mpfault" role="alert">{fault}</div>{/if}
          <div class="mpfoot"><span>↑↓ move · Enter use · Esc close</span>
            <a href="#/help" onclick={close}>Add a model</a></div>
        </div>
      {/snippet}
    </Dialog.Content>
  </Dialog.Portal>
</Dialog.Root>

<style>
.mpick { position: fixed; left: 50%; top: 12%; transform: translateX(-50%); z-index: 50;
  pointer-events: auto; display: flex; flex-direction: column; max-height: min(640px, 76vh);
  width: min(640px, calc(100vw - 40px)); background: var(--raised); border: 1px solid var(--line);
  border-radius: 8px; overflow: hidden; box-shadow: 0 18px 60px rgba(0, 0, 0, 0.35); }
.mpick :global(.mptitle) { padding: 12px 16px 0; color: var(--text); font-weight: 600; font-size: 14px; }
.mpick :global([data-command-root]) { display: flex; flex-direction: column; min-height: 0; }
.mpick :global([data-command-list]) { min-height: 0; overflow-y: auto; padding-bottom: 6px; }
.mpick :global(.mpin) { width: 100%; padding: 10px 16px 12px; background: transparent; border: none;
  border-bottom: 1px solid var(--line); color: var(--text); font: inherit; outline: none; }
.mpick :global(.mpgroup) { padding: 8px 16px 2px; color: var(--muted); font-size: 12px; }
.mpick :global([data-command-item]) { padding: 8px 16px; display: flex; gap: 16px;
  justify-content: space-between; cursor: pointer; color: var(--text-2); }
.mpick :global([data-command-item][aria-selected="true"]) { background: var(--ok-bg); color: var(--text); }
.mpname { min-width: 0; overflow-wrap: anywhere; }
.mpname.off { color: var(--muted); }
.mphint { color: var(--muted); font-size: 12.5px; text-align: right; flex: none; max-width: 55%; }
.mpick :global([data-command-item][aria-selected="true"] .mphint) { color: var(--text-2); }
.mpempty { padding: 16px; color: var(--muted); text-align: center; }
.mpfault { padding: 8px 16px; color: var(--text); border-top: 1px solid var(--line); }
.mpfoot { display: flex; justify-content: space-between; padding: 8px 16px;
  border-top: 1px solid var(--line); color: var(--muted); font-size: 12px; }
.mpfoot a { color: var(--text-2); }
</style>
