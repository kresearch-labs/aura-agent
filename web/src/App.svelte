<!-- App.svelte — the shell. Layout: rail 44 · sidebar 240 · centre | right 300 | status bar 28.
-->

<script lang="ts">
import { fetchApi } from "./lib/api";
import { onMount } from "svelte";
import { Dialog } from "bits-ui";
import { ui, persist, railItems, closeChatTab, togglePanel, toggleSide } from "./lib/state.svelte";
import { useHashRoute, nav, newChat } from "./lib/router";
import { comboWords, findAction, isAppWindow } from "./lib/keys";
import { api, hello } from "./lib/api";
import { applyCommandResult } from "./lib/commands";
import { subscribeAppEvents } from "./lib/app-events";
import { loadView, saveView, viewChanged } from "./lib/view.svelte";
import { openProject, places } from "./lib/places.svelte";
import { withoutInlineStyle } from "./lib/modal";
import Rail from "./shell/Rail.svelte";
import Sidebar from "./shell/Sidebar.svelte";
import SidebarChats from "./shell/SidebarChats.svelte";
import SettingsNav from "./shell/SettingsNav.svelte";
import { SETTINGS_PARTS, SETTINGS_RAILS } from "./lib/settings-parts";
import Tabs from "./shell/Tabs.svelte";
import RightPanel from "./shell/RightPanel.svelte";
import StatusBar from "./shell/StatusBar.svelte";
import Palette from "./shell/Palette.svelte";
import KeysLocked from "./shell/KeysLocked.svelte";
import ModelPicker from "./shell/ModelPicker.svelte";
import KeysSheet from "./shell/KeysSheet.svelte";
import NotifyAsk from "./shell/NotifyAsk.svelte";
import UndoLine from "./shell/UndoLine.svelte";
import Split from "./shell/Split.svelte";
import CentrePane from "./shell/CentrePane.svelte";
import type { PaletteRow } from "./shell/Palette.svelte";
import { applyAppearance } from "./theme/appearance";

let configuredMotion = false;
let systemMotion = false;
function syncMotion() { ui.motionReduced = configuredMotion || systemMotion; }

// "Match my computer" follows the OS live: a dark/light switch re-applies the look.
let systemDarkTick = $state(0);
$effect(() => {
  if (typeof matchMedia !== "function") return;
  const query = matchMedia("(prefers-color-scheme: dark)");
  const onChange = () => { systemDarkTick++; };
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
});
$effect(() => {
  void systemDarkTick;
  applyAppearance(document.documentElement, {
    theme: ui.theme, contrast: ui.contrast, motionReduced: ui.motionReduced,
    colourBlind: ui.colourBlind, screenReader: ui.access,
  });
});

let helloData = $state<{ profile: string; project: string; theme: string } | null>(null);
let helloError = $state<{ apiMismatch?: string;
                          signinLost?: boolean } | null>(null);
let availableCmds = $state<string[]>([]);
let availableCmdInfo = $state<Record<string, { desc?: string; usage?: string; shortcut?: string }>>({});
let availableChats = $state<{ id: string; title: string; outcome?: string; updated?: number; deleted?: boolean; trash?: boolean; fresh?: boolean;
  project?: string; project_id?: string }[]>([]);
let chatsRequest = 0;
let paletteRef = $state<{ runCommand: (line: string) => Promise<void> } | null>(null);

// Completion and usage belong to the chat shown, not the previous selection.
let activityChat = ui.currentChatId;
$effect(() => {
  const next = ui.currentChatId;
  if (next === activityChat) return;
  activityChat = next;
  ui.activity = { step: 0, phase: "", working: false, used: 0 };
  ui.lastRunEnd = null;
  ui.statusTok = 0;
  ui.statusCost = 0;
  ui.statusContextPct = 0;
});

// Which work tabs have something in them; asked again as the chat works.
let tabsAsked = 0;
let tabsChat = "";
$effect(() => {
  const chat = ui.currentChatId;
  void ui.panelGen;
  const asked = ++tabsAsked;
  if (chat !== tabsChat) { tabsChat = chat; ui.tabsUsed = []; ui.tabsOpened = []; }
  if (!chat) return;
  const wait = setTimeout(async () => {
    try {
      const r = await fetchApi(`/api/v1/chats/${chat}/tabs`, { headers: { "X-Aura-App": "1" } });
      const d = r.ok ? await r.json() : null;
      if (d && asked === tabsAsked) ui.tabsUsed = Object.keys(d).filter((t) => d[t] === true);
    } catch { /* the "+" still opens every tab */ }
  }, 150);
  return () => clearTimeout(wait);
});

// Open chats are kept for the next visit.
$effect(() => { void ui.chatTabs; viewChanged(); });

// The answer on the screen has been seen: no "new answer" mark for it.
let looked = $state(0);
$effect(() => {
  void looked; void ui.lastRunEnd;
  const chat = ui.currentChatId;
  if (!chat || ui.rail !== "chats" || document.hidden) return;
  const wait = setTimeout(async () => {
    try {
      await fetchApi(`/api/v1/chats/${chat}/seen`, { method: "POST", body: "{}",
        headers: { "X-Aura-App": "1", "Content-Type": "application/json" } });
      ui.chatsGen++;
    } catch { /* the mark goes the next time */ }
  }, 400);
  return () => clearTimeout(wait);
});

$effect(() => {
  if (!ui.currentChatId) { ui.workTab = ""; ui.workTabB = ""; }
});

function useEvents() {
  return subscribeAppEvents(refreshChats);
}

const projectOf = (c: { project_id?: string; project?: string }) =>
  places.projects.find((p) => p.id === c.project_id)?.name ?? c.project ?? "another project";
const paletteRows = $derived(() => {
  const rows: PaletteRow[] = [
    ...availableChats.filter((c) => !c.deleted && !c.trash).map((c) => ({
      id: "chat:" + c.id, group: "chats", label: c.title || "(untitled)",
      hint: (c.project_id ? projectOf(c) + " · " : "") + (c.outcome ? c.outcome + " · " : "") + (c.updated
        ? new Date(c.updated * 1000).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" }) : ""),
      onPick: () => { if (c.project_id) void openProject({ id: c.project_id, name: projectOf(c) }, `#/chats/${c.id}`); else openChat(c.id); },
    })),
    ...availableChats.filter((c) => c.deleted || c.trash).map((c) => ({
      id: "trash:" + c.id, group: "trash", label: c.title || "(untitled)",
      hint: "trash · restore", onPick: () => { void restoreChat(c.id, c.project_id); },
    })),
    { id: "rail:chats", group: "sections", label: "Chats", hint: comboWords("Alt+1"), onPick: () => go("chats") },
    { id: "rail:projects", group: "sections", label: "Project", hint: "this project's memory, rules and to-do", onPick: () => go("projects") },
    { id: "rail:library", group: "sections", label: "Library", onPick: () => go("library") },
    { id: "rail:jobs", group: "sections", label: "Scheduled jobs", onPick: () => go("jobs") },
    { id: "rail:agents", group: "sections", label: "Agents", onPick: () => go("agents") },
    { id: "rail:team", group: "sections", label: "Team", onPick: () => go("team") },
    { id: "rail:safety", group: "sections", label: "Safety and keys", hint: "settings", onPick: () => go("safety") },
    { id: "rail:insights", group: "sections", label: "Usage", hint: "settings", onPick: () => go("insights") },
    { id: "rail:settings", group: "sections", label: "Settings", words: "appearance theme dark light mode colours", onPick: () => go("settings") },
    ...SETTINGS_PARTS.filter((p) => p.hash.startsWith("#/settings/")).map((p) => ({
      id: "rail:" + p.id, group: "sections", label: p.label, hint: "settings",
      onPick: () => { window.location.hash = p.hash; } })),
    { id: "rail:models", group: "sections", label: "Models", hint: "endpoints & defaults", onPick: () => go("help") },
    // the expansion homes: full Persona, discovery, and the capability map.
    // These go through nav() so the hash stays in sync with the centre.
    { id: "rail:persona", group: "sections", label: "Persona", hint: "what Aura learned, and your pblocks", onPick: () => go("persona") },
    { id: "rail:commands", group: "sections", label: "Commands & options", hint: "discovery", onPick: () => go("commands") },
    { id: "rail:capabilities", group: "sections", label: "Capability map", hint: "every engine home", onPick: () => go("capabilities") },
  ];
  rows.push(
    { id: "cmd:new-chat", group: "commands", label: "/new", hint: "fresh chat", onPick: newChat },
    { id: "cmd:keys", group: "commands", label: "/keys", hint: "shortcuts", onPick: () => { ui.keysOpen = true; } },
    { id: "cmd:quit", group: "commands", label: "/exit", hint: "quit Aura", onPick: () => { ui.quitAskOpen = true; } },
    // the developer page is reachable only through this palette command
    { id: "cmd:dev", group: "commands", label: "dev", hint: "developer page",
      onPick: () => { ui.rail = "dev"; persist(); window.location.hash = "#/dev"; } },
  );
  const localCommands = new Set(["/new", "/keys", "/exit", "dev"]);
  for (const name of availableCmds) {
    // Local controls already carry their UI action; don't show a second,
    // differently behaving copy of the same slash command from the registry.
    if (localCommands.has(name)) continue;
    rows.push({ id: "cmd:" + name, group: "commands", label: name, keepOpen: true,
                hint: [availableCmdInfo[name]?.desc, availableCmdInfo[name]?.usage,
                  availableCmdInfo[name]?.shortcut].filter(Boolean).join(" · "),
                onPick: () => { void paletteRef?.runCommand(name); } });
  }
  return rows;
});

function moveRail(id: string) { ui.rail = id; persist(); }
function go(id: string) { moveRail(id); nav(id); }

async function refreshChats() {
  const request = ++chatsRequest;
  try {
    const r = await fetchApi("/api/v1/chats?all=1&trash=1", { headers: { "X-Aura-App": "1" } });
    const d = r.ok ? await r.json() : null;
    if (d && request === chatsRequest) availableChats = d.chats ?? [];
  } catch { /* chat results unavailable; sections and commands still work */ }
}
function openChat(id: string) {
  ui.rail = "chats";
  ui.currentChatId = id;
  ui.currentChatTitle = availableChats.find((c) => c.id === id)?.title ?? "";
  persist();
  nav(`chats/${id}`);
}

async function restoreChat(id: string, project?: string) {
  try {
    const r = await fetchApi(`/api/v1/chats/${id}/restore`, {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" }, body: JSON.stringify(project ? { project } : {}),
    });
    if (r.ok) { ui.chatsGen++; await refreshChats(); }
  } catch { /* unavailable engine leaves the existing trash row in place */ }
}

const paletteGroups = $derived(() => {
  const out = ["chats", "sections"];
  if (availableChats.some((c) => c.deleted || c.trash)) out.push("trash");
  if (availableCmds.length) out.push("commands");
  return out;
});

function paletteMiss(q: string) {
  try {
    const misses = JSON.parse(localStorage.getItem("aura.paletteMisses") || "[]");
    misses.push({ q, at: Date.now() });
    localStorage.setItem("aura.paletteMisses", JSON.stringify(misses.slice(-100)));
  } catch { /* no storage */ }
}

function closedByBrowser(e: KeyboardEvent): boolean {
  if (isAppWindow()) return false;
  if ((e.ctrlKey || e.metaKey) && ["n", "N"].includes(e.key) && (ui.workTab || ui.workTabB)) return false;
  return e.key === "F5" || ((e.ctrlKey || e.metaKey) && ["n", "N", "t", "T", "w", "W"].includes(e.key));
}

function globalKeys(e: KeyboardEvent) {
  if (closedByBrowser(e)) return;                 // browser owns these in a plain tab
  const tag = (document.activeElement as HTMLElement | null)?.tagName;
  const inInput = tag === "INPUT" || tag === "TEXTAREA";
  if (inInput && e.defaultPrevented) return;      // the field used this key itself
  const def = findAction(e, ui.currentChatId ? "chat open" : "always");
  if (!def) return;
  // While typing, plain keys are text; every shortcut with Ctrl or Alt still works.
  if (inInput && def.combo === "?") return;
  // An open window (search, quit question) keeps the page behind it still.
  if ((ui.paletteOpen || ui.quitAskOpen) && !["Esc", "Ctrl+K", "Ctrl+N"].includes(def.combo)) return;

  switch (def.action) {
    case "toggle sidebar":
      toggleSide();
      break;
    case "toggle right panel":
      togglePanel();
      break;
    case "focus mode":         ui.focusMode = !ui.focusMode; break;
    case "palette":            ui.paletteOpen = !ui.paletteOpen; break;
    case "new chat":           newChat(); break;
    case "close chat tab":     closeChatTab(ui.currentChatId); break;
    case "next chat tab":      /* Tabs.svelte listens for Ctrl+Tab itself */ break;
    case "previous chat tab":  break;
    case "split centre":       /* Split.svelte listens for Ctrl+\ itself */ break;
    case "open all outputs":   ui.expandOutputs = !ui.expandOutputs; break;
    case "keys sheet":
      ui.keysOpen = !ui.keysOpen;
      break;
    default:
      if (def.action.startsWith("rail item")) {
        const n = Number(e.code.replace("Digit", "")) || Number(e.key);
        if (Number.isInteger(n) && n >= 1 && n <= railItems.length) {
          const item = railItems[n - 1];
          if (item) {
            ui.rail = item.id; ui.railFocus = n - 1; persist();
            const hash = "#/" + item.id;
            if (window.location.hash !== hash) window.location.hash = hash;
          }
        }
      }
      break;
    case "stop running · close overlay":
      if (ui.paletteOpen) { ui.paletteOpen = false; break; }
      if (ui.keysOpen) { ui.keysOpen = false; break; }
      if (ui.quitAskOpen) { ui.quitAskOpen = false; break; }
      break;
  }
  e.preventDefault();
}

// Esc always leaves focus mode, before the message box or a running task sees
// it; a second Esc then does its usual work. An open window closes first.
function leaveFocus(e: KeyboardEvent) {
  if (e.key !== "Escape" || !ui.focusMode || ui.paletteOpen || ui.keysOpen || ui.quitAskOpen) return;
  ui.focusMode = false;
  e.preventDefault();
  e.stopPropagation();
}

// Retry asks Aura itself, without reloading: what you typed stays. It is for a
// lost connection; `aura app` starts a new Aura at a new address, in a new window.
let retrying = $state(false);
let retryNote = $state("");
let stopEvents = () => {};
async function retryEngine() {
  if (retrying) return;
  retrying = true;
  retryNote = "";
  const r = await api("/hello");
  retrying = false;
  if (r.data && !r.error) {
    stopEvents();
    stopEvents = useEvents();
    ui.panelGen++;
    void refreshChats();
  } else if (r.status === 0) retryNote = "No answer.";
  else retryNote = "This window is signed out.";
}
$effect(() => { if (ui.engine === "up") retryNote = ""; });

function trackWidth() {
  const w = window.innerWidth;
  ui.narrowRight = w < 1100;
  ui.narrowLeft = w < 800;
}

// Boot I/O is separate so onMount can return its cleanup synchronously.
async function boot(): Promise<void> {
  const h = await hello().catch(() => { return { error: "hello failed", kind: "unavailable" as const }; });
  if (typeof h === "object" && "api" in h) {
    ui.keysLocked = ui.keysLockAsk = (h as { keys_locked?: boolean }).keys_locked === true;
    helloData = { profile: h.profile, project: h.project.name, theme: h.theme };
    // a stored user choice wins; hello's "auto" means "nothing chosen" —
    // it must never stomp the user's persisted light/dark (boot-time bug)
    if (h.theme && h.theme !== "auto" && h.theme !== ui.theme) { ui.theme = h.theme; persist(); }
  } else if (typeof h === "object" && "kind" in h && h.kind === "api_mismatch") {
    helloError = { apiMismatch: h.error };
  }

  // Commands are independent of the optional sandbox display setting: a slow
  // settings read must not leave the interactive palette with page rows only.
  try {
    const res = await fetchApi("/api/v1/commands", { headers: { "X-Aura-App": "1" } });
    if (res.ok) {
      const body = await res.json() as { commands: { name: string; desc?: string; usage?: string; shortcut?: string }[] };
      availableCmds = [...new Set(body.commands.map((c) => c.name))];
      availableCmdInfo = Object.fromEntries(body.commands.map((c) => [c.name, c]));
    }
  } catch { /* commands unreachable — palette shows sections only */ }

  try {
    const ores = await fetchApi("/api/v1/options", { headers: { "X-Aura-App": "1" } });
    if (ores.ok) {
      const ob = await ores.json() as { options: { key: string; value: string }[] };
      const sb = ob.options.find((o) => o.key === "sandbox.required");
      ui.sandboxRequired = sb?.value === "on" || sb?.value === "true" || sb?.value === "yes";
      const sharedTheme = ob.options.find((o) => o.key === "look.theme")?.value;
      if (ui.theme === "auto" && ["light", "dark"].includes(sharedTheme ?? "")) {
        ui.theme = sharedTheme as "light" | "dark";
      }
      const sharedContrast = ob.options.find((o) => o.key === "look.contrast")?.value;
      if (sharedContrast !== undefined) {
        ui.contrast = ["on", "true", "yes"].includes(sharedContrast);
      }
      const colourBlind = ob.options.find((o) => o.key === "look.colour_blind")?.value;
      ui.colourBlind = colourBlind !== undefined && ["on", "true", "yes"].includes(colourBlind);
      ui.access = ob.options.find((o) => o.key === "look.screen_reader")?.value ?? "off";
      ui.sendKey = ob.options.find((o) => o.key === "desktop.send_key")?.value ?? "enter";
      ui.notify = ob.options.find((o) => o.key === "desktop.notify")?.value ?? "all";
      const motion = ob.options.find((o) => o.key === "look.reduce_motion");
      configuredMotion = motion?.value === "on" || motion?.value === "true" || motion?.value === "yes";
      syncMotion();
    }
  } catch { /* options unreachable — the status bar shows the default */ }
  await refreshChats();
}

onMount(() => {
  const stopRoute = useHashRoute((r) => {
    ui.rail = r.view;
    ui.routePart = r.part ?? "";
    if (r.view !== "chats") { ui.workTab = ""; ui.workTabB = ""; }
    if (r.view === "chats") {
      const id = r.chatId ?? "";
      // Back, forward or a link: the name belongs to the chat it goes to.
      if (id !== ui.currentChatId) ui.currentChatTitle = ui.chatTabs.find((t) => t.id === id)?.title
        || availableChats.find((c) => c.id === id)?.title || "";
      ui.currentChatId = id;
      if (!id) ui.currentChatTitle = "";
    }
  });
  window.addEventListener("keydown", leaveFocus, true);
  window.addEventListener("keydown", globalKeys);
  window.addEventListener("resize", trackWidth);
  trackWidth();

  const reduceQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
  const contrastQuery = window.matchMedia("(prefers-contrast: more)");
  systemMotion = reduceQuery.matches;
  ui.contrast = contrastQuery.matches;
  syncMotion();
  const motionChanged = (event: MediaQueryListEvent) => { systemMotion = event.matches; syncMotion(); };
  const contrastChanged = (event: MediaQueryListEvent) => { ui.contrast = event.matches; };
  reduceQuery.addEventListener("change", motionChanged);
  contrastQuery.addEventListener("change", contrastChanged);

  // The event stream FIRST: engine state, notices and panelGen must never be hostage to a boot
  // fetch failing
  stopEvents = useEvents();
  void loadView();
  void boot();
  const look = () => { if (document.hidden) void saveView(); else looked++; };
  document.addEventListener("visibilitychange", look);

  return () => {
    stopRoute();
    stopEvents();
    document.removeEventListener("visibilitychange", look);
    window.removeEventListener("keydown", leaveFocus, true);
    window.removeEventListener("keydown", globalKeys);
    window.removeEventListener("resize", trackWidth);
    reduceQuery.removeEventListener("change", motionChanged);
    contrastQuery.removeEventListener("change", contrastChanged);
  };
});
</script>

<div class="shell" tabindex="-1">
  {#if ui.engine === "stopped"}
    <div class="stopped" data-state-frame="engine-stopped" role="alert">
      <span>Aura isn't running here. <code>aura app</code> starts it in a new window; your unsent text stays here to copy.</span>
      {#if retryNote}<span>{retryNote}</span>{/if}
      <button onclick={retryEngine} disabled={retrying}>{retrying ? "Trying…" : "Retry"}</button>
    </div>
  {/if}
  {#if helloError?.apiMismatch}
    <div class="mismatch" role="alert">
      Aura and the app don't match. Restart Aura
      <span class="why">{helloError.apiMismatch}</span>
    </div>
  {:else}
    {#if ui.focusMode}
      <!-- focus mode: centre only, retaining the shell landmark and heading -->
      <main class="centre-focus" aria-label="centre">
        <h1 class="sr-only">aura — the shell</h1>
        <Split />
      </main>
    {:else}
      <Rail />
      {#if ["chats", "projects", "commands", "capabilities", ...SETTINGS_RAILS].includes(ui.rail)}
      <Sidebar>
        {#if ui.rail === "chats" || ui.rail === "projects"}
          <SidebarChats />
        {:else if SETTINGS_RAILS.includes(ui.rail)}
          <SettingsNav />
        {:else}
          <div class="asidehint">Filter in the centre; each row opens its home. Commands run in the current chat.</div>
        {/if}
      </Sidebar>
      {/if}
      <div class="centre">
        <Tabs project={helloData?.project ?? ""} />
        <main class="centre-body" aria-label="centre">
          <h1 class="sr-only">aura — the shell</h1>
          <Split />
        </main>
      </div>
      <RightPanel />
    {/if}
    {#if ui.keysOpen}<KeysSheet onClose={() => (ui.keysOpen = false)} />{/if}
    <StatusBar />
    <Palette bind:this={paletteRef} rows={paletteRows()} groups={paletteGroups()}
             onMiss={paletteMiss} onAction={applyCommandResult} />
    <ModelPicker />
    <KeysLocked />
    <NotifyAsk />
    <UndoLine />

    <Dialog.Root bind:open={ui.quitAskOpen}>
      <Dialog.Portal>
        <Dialog.Overlay>
          {#snippet child({ props })}
            <div {...withoutInlineStyle(props)} class="paloverlay"></div>
          {/snippet}
        </Dialog.Overlay>
        <!-- The fixed shell and full-screen overlay own scrolling and outside
             interaction. Keep focus trapping without redundant body style writes. -->
        <Dialog.Content preventScroll={false} preventOverflowTextSelection={false}>
          {#snippet child({ props })}
            <div {...withoutInlineStyle(props)} class="quitdlg">
          <Dialog.Title>Quit Aura?</Dialog.Title>
          <p class="quitnote">Running work stops and scheduled jobs pause until Aura starts again.</p>
          <div class="quitrow">
            <button class="btn-primary" onclick={() => { ui.quitAskOpen = false; }}>Keep running</button>
            <button class="btn" onclick={async () => { ui.quitAskOpen = false; try { await fetchApi("/api/v1/quit", { method: "POST", headers: { "X-Aura-App": "1" } }); } catch { /* it stopped before it could answer */ } }}>Quit</button>
            </div>
          </div>
          {/snippet}
          </Dialog.Content>
          </Dialog.Portal>
    </Dialog.Root>
  {/if}
</div>

<style>
.shell { display: grid; height: 100vh;
  grid-template-columns: 60px auto 1fr auto;
  grid-template-rows: auto minmax(0, 1fr) 28px; outline: none;
  background: var(--win); color: var(--text); }
/* Row 1 is only for the warning banners; everything else sits in row 2 and
   the status bar in row 3, so an absent banner never shifts the layout. */
.shell > :global(*) { grid-row: 2; }
.shell > :global(footer) { grid-row: 3; }
/* Fixed columns too: a page without the sidebar must not put the centre
   into the sidebar's narrow column and leave the wide one empty. */
.shell > :global(nav.rail) { grid-column: 1; }
.shell > :global(.sidebar-wrap) { grid-column: 2; }
.shell > .centre { grid-column: 3; }
.shell > :global(aside.rpanel:not(.overlay)) { grid-column: 4; }
.shell > .stopped { grid-row: 1; }
.stopped { grid-column: 1 / -1; display: flex; justify-content: center; gap: 12px;
  align-items: center; padding: 6px 12px; border-bottom: 1px solid var(--err);
  background: var(--raised); color: var(--err); }
/* The two panel buttons stay in the top bar when this line pushes it down. */
.stopped { height: 36px; white-space: nowrap; overflow: hidden; }
.shell:has(> .stopped) :global(.rpanel-toggle), .shell:has(> .stopped) :global(.side-toggle) { top: 56px; }
.shell:has(> .stopped) :global(.rpanel.overlay) { top: 96px; }
.stopped button { border: 1px solid currentColor; background: var(--bg); color: inherit;
  border-radius: var(--radius-ctl); padding: 1px 8px; cursor: pointer; }
/* The content sits on an inset sheet over the dim window, as in Teams. */
.centre { display: grid; grid-template-rows: 52px 1fr; grid-template-columns: minmax(0, 1fr); min-width: 0; overflow: hidden; min-width: 0;
  margin: 8px 8px 0 0; background: var(--sheet); border-radius: var(--r-panel);
  box-shadow: 0 0 0 1px var(--line), 0 2px 12px rgba(0, 0, 0, .08); }
.centre-body { overflow: auto; }
.centre-focus { grid-column: 1 / -1; overflow: auto; }
.mismatch { display: grid; place-items: center; height: 100vh; color: var(--err); }
.why { margin-top: 8px; color: var(--muted); }
:global(.quitdlg) { position: fixed; left: 50%; top: 40%; transform: translateX(-50%);
  background: var(--raised); border: 1px solid var(--line); border-radius: 8px;
  padding: 18px; z-index: 60; pointer-events: auto;
  --bits-dialog-depth: 0; --bits-dialog-nested-count: 0; contain: layout style; }
.quitnote { color: var(--text-2); margin: 8px 0 14px; }
.quitrow { display: flex; gap: 10px; justify-content: flex-end; }

.views-host { height: 100%; overflow: hidden; }
.asidehint { padding: 10px; color: var(--muted); font-size: 12.5px; }
</style>
