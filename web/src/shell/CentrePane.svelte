<!-- CentrePane.svelte — the centre's content chooser (work tabs over the chat /
views / pages), extracted from App.svelte so the 4.4.2 split can host two
independent copies. Pane A is the shell's own workTab; pane B carries its own
selection in ui.workTabB. -->

<script lang="ts">
import { ui } from "../lib/state.svelte";
import ChatView from "../chat/ChatView.svelte";
import Diff from "../tabs/Diff.svelte";
import Checkpoints from "../tabs/Checkpoints.svelte";
import Process from "../tabs/Process.svelte";
import Browser from "../tabs/Browser.svelte";
import Report from "../tabs/Report.svelte";
import Transcript from "../tabs/Transcript.svelte";
import WorkTabs from "./WorkTabs.svelte";
import Views from "../views/Views.svelte";
import Profiles from "../pages/Profiles.svelte";
import { settingsPart } from "../lib/settings-parts";
import Pages from "../pages/Pages.svelte";
import Persona from "../pages/Persona.svelte";
import Discovery from "../pages/Discovery.svelte";
import Capabilities from "../pages/Capabilities.svelte";
import { WORKTABS, workTabDomId, chatTabDomId, chatPanelDomId, workPanelDomId } from "../lib/state.svelte";

let {
  pane = "a",
  localBar = false,     // split panes: show this pane's own work-tab bar
}: {
  pane?: "a" | "b";
  localBar?: boolean;
} = $props();

const isA = $derived(pane === "a");
const place = $derived(settingsPart(ui.rail, ui.routePart));
const paneName = $derived(pane === "a" ? "left" : "right");
const wt = $derived(isA ? ui.workTab : ui.workTabB);
const tab = $derived(WORKTABS.find(([name]) => name === wt));

function setSel(v: string) {
  if (isA) ui.workTab = v as typeof ui.workTab;
  else ui.workTabB = v as typeof ui.workTabB;
}

</script>

<div class="panefill" class:bar={localBar}>
  {#if localBar && ui.rail === "chats" && (ui.currentChatId || wt)}
    <div class="panebar"><WorkTabs pane={pane} selected={wt} onSelect={setSel} /></div>
  {/if}

  {#if ui.currentChatId && (ui.rail !== "chats" || wt)}
    <div id={chatPanelDomId(pane)} role="tabpanel" aria-labelledby={chatTabDomId(ui.currentChatId)} hidden></div>
  {/if}

  {#if ["projects", "library", "jobs", "agents", "team"].includes(ui.rail) && !wt}
    <Views view={ui.rail} part={ui.routePart} pane={pane} />
  {:else if ui.rail === "persona" && !wt}
    <Persona pane={pane} />
  {:else if ui.rail === "commands" && !wt}
    <Discovery />
  {:else if ui.rail === "capabilities" && !wt}
    <Capabilities />
  {:else if ui.rail === "settings" && place === "profiles" && !wt}
    <Profiles />
  {:else if ui.rail === "settings" && ["connections", "import", "advanced"].includes(place) && !wt}
    <div class="stacked">
      {#key place}<Pages view="safety" area={place} pane={pane} />{/key}
      {#if place === "advanced"}
        <Pages view="insights" area="advanced" pane={pane} />
        <a class="devlink" href="#/dev">Developer page</a>
      {/if}
    </div>
  {:else if ["safety", "insights", "settings", "help", "dev"].includes(ui.rail) && !wt}
    {#key ui.rail}<Pages view={ui.rail} part={ui.routePart} area={place} pane={pane} />{/key}
  {:else if tab}
    <div class="tabwrap" id={workPanelDomId(pane)} role="tabpanel" aria-labelledby={workTabDomId(pane, wt, !localBar)}>
      <div class="tabbar">
        <span class="tt">{tab[1]}</span>
        {#if !localBar}<button class="tx" onclick={() => setSel("")} aria-label="close tab">✕</button>{/if}
      </div>
      {#if wt === "diff"}<Diff chatId={ui.currentChatId} />
      {:else if wt === "process"}<Process chatId={ui.currentChatId} />
      {:else if wt === "browser"}<Browser chatId={ui.currentChatId} />
      {:else if wt === "report"}<Report chatId={ui.currentChatId} />
      {:else if wt === "checkpoints"}<Checkpoints chatId={ui.currentChatId} />
      {:else}<Transcript chatId={ui.currentChatId} />{/if}
    </div>
  {:else}
    {#if ui.rail === "chats" && ui.currentChatId}
      <div id={workPanelDomId(pane)} role="tabpanel" aria-label="inactive work tab panel" hidden></div>
    {/if}
    {#if ui.rail === "chats"}
      <div class="chat-panel" id={chatPanelDomId(pane)} role="tabpanel"
           aria-labelledby={ui.currentChatId ? chatTabDomId(ui.currentChatId) : undefined}
           aria-label={ui.currentChatId ? undefined : `${paneName} new chat`}>
        <ChatView chatId={ui.currentChatId} />
      </div>
    {:else}
      <ChatView chatId={ui.currentChatId} />
    {/if}
  {/if}
</div>

<style>
.stacked { overflow: auto; min-height: 0; }
.stacked > :global(.pg) { height: auto; overflow: visible; }
.devlink { display: inline-block; padding: 0 24px 24px; color: var(--acc); font-size: 13px; }
.panefill { display: grid; grid-template-rows: 1fr; grid-template-columns: minmax(0, 1fr); min-height: 0; height: 100%;
  overflow: auto; }
.panefill.bar { grid-template-rows: auto 1fr; overflow: hidden; }
/* A page with its own tools row (Refresh): the row takes its own height and
   the page the rest, instead of the tools row eating the empty space. */
.panefill:has(> :global(.viewtools)) { grid-template-rows: auto 1fr; }
/* A column: the empty-chat card (and the away line) take their own height,
   the chat below takes the rest, so the message box always stays on screen. */
.chat-panel { min-height: 0; height: 100%; display: flex; flex-direction: column; }
.chat-panel > :global(*) { flex: 0 0 auto; }
.chat-panel :global(.chat) { flex: 1 1 0; min-height: 0; height: auto; }
.panebar { display: flex; align-items: center; gap: 4px; padding: 3px 10px;
  border-bottom: 1px solid var(--line); }

.tabwrap { display: grid; grid-template-rows: auto 1fr; min-height: 0; height: 100%; }
.tabbar { display: flex; align-items: center; gap: 8px; padding: 4px 14px;
  border-bottom: 1px solid var(--line); }
.tt { font-weight: 600; color: var(--text-2); font-size: 12.5px; }
.tx { background: none; border: none; color: var(--muted); cursor: pointer; margin-left: auto; }
</style>
