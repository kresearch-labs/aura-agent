// state.svelte.ts — the app's shared bits: hello, theme, rail, sidebar width,
// right panel, window size. Svelte 5 runes; localStorage remembers layout.

// Svelte 5 runes in a plain module: this project is SPA-style, so a module
// works; keep imports relative so the file tests under vitest.
import { nav } from "./router";

export type RailItem = "chats" | "chats" | "projects" | "library" | "jobs" | "agents" | "team" | "safety" | "insights" | "settings" | "help";

export const railItems: { id: string; label: string; icon: string; key: number }[] = [
  { id: "chats", label: "Chats", icon: "▤", key: 1 },
  { id: "library", label: "Library", icon: "⊞", key: 2 },
  { id: "jobs", label: "Scheduled", icon: "◷", key: 3 },
  { id: "agents", label: "Agents", icon: "◆", key: 4 },
  { id: "team", label: "Team", icon: "⧉", key: 5 },
  { id: "settings", label: "Settings", icon: "⚙", key: 6 },
];

function _k(key: string, def: string): string {
  try { return localStorage.getItem(key) ?? def; } catch { return def; }
}

export const ui = $state({
  rail: _k("aura.rail", "chats"),
  routePart: "",
  railFocus: 0,
  sidebarWidth: Number(_k("aura.sidebarWidth", "240")) || 240,
  sidebarCollapsed: _k("aura.sidebarCollapsed", "0") === "1",
  rightPanelOpen: _k("aura.rightPanelOpen", "0") === "1",
  userMovedLeftInNarrow: false,     // user's own action while narrow → don't fold
  userMovedRightInNarrow: false,    // user's own action while narrow → don't fold
  focusMode: false,
  theme: _k("aura.theme", "auto"),           // auto | light | dark
  contrast: false, motionReduced: false,     // look.* options read at boot
  sendKey: "enter",                 // desktop.send_key
  notify: "all",                    // desktop.notify
  colourBlind: false, access: "off",        // look.colour_blind / look.screen_reader
  narrowRight: false, narrowLeft: false,     // < 1100 / < 800 (4.10)
  paletteOpen: false, keysOpen: false,
  modelPicker: "" as "" | "chat" | "default",   // the model list, and what it chooses for
  modelGen: 0,                               // bumps when a model was picked → the page reloads
  quitAskOpen: false,
  keysLocked: false, keysLockAsk: false,     // the keys need their password (KeysLocked.svelte)
  statusContextPct: 0,                       // ctx_state fed
  engine: "up",                              // up | reconnecting | stopped
  statusTok: 0, statusCost: 0,
  statusModel: "",                // the current chat's model (RightPanel loads it)
  chatSettings: {} as Record<string, unknown>,   // the open chat's settings (StatusBar loads them)
  // what a new chat starts with, and what was picked for it before its first message
  newChat: { model: "", assist: "L2", think: "auto" },
  newChatPicks: {} as { assist?: string; mode?: string; think?: string; model?: { setup: string; model: string } },
  fillNext: "",                   // words a button elsewhere puts in the box, not sent
  sendNext: "",                   // words a button elsewhere says in the chat it opens
  sandboxRequired: false,         // options.sandbox.required (App loads it at boot)
  offline: (typeof navigator !== "undefined") ? navigator.onLine === false : false,
  notifyAskOpen: false,
  notices: [] as { id: string; text: string; level: string }[],   // digest + silent home (11.2)
  currentChatId: _k("aura.lastChat", ""), currentChatTitle: "",
  // the separate git copy the open chat works in (/worktree), "" = the project folder
  currentChatCopy: "",
  settingsQuery: "",           // option deep-links: discovery → settings search
  chatsGen: 0,            // bumps when a chat starts, waits, ends or changes → the chat list refetches
  panelGen: 0,            // bumps on bus activity → the panel refetches
  activity: { step: 0, phase: "", working: false, used: 0 } as { step: number; phase: string; working: boolean; used?: number; stopping?: boolean },
  lastRunEnd: null as null | { receipt?: string; proof?: unknown; missing?: string[] },
  workTab: "" as "" | "diff" | "process" | "browser" | "report" | "transcript" | "checkpoints",   // The centre's work tabs
  workTabB: "" as "" | "diff" | "process" | "browser" | "report" | "transcript" | "checkpoints", // the split's right pane work tab
  changesFile: "",                         // the file "See changes" was pressed on
  tabsUsed: [] as string[],                // work tabs with something in them
  tabsOpened: [] as string[],              // work tabs opened from "+" in this chat
  splitOpen: false,                        // Ctrl+\ two-pane centre
  chatTabs: [] as { id: string; title: string }[],  // open chats, strip order
  expandOutputs: false,              // Ctrl+O — every step's output open
});

// The work tabs in strip order — one list for the header strip and the split
// panes' own bars, so they can never drift apart.
export const WORKTABS: [string, string][] = [
  ["diff", "Changes"], ["process", "Process"], ["browser", "Browser"],
  ["report", "Report"], ["checkpoints", "Saved copies"], ["transcript", "Transcript"],
];

export type WorkTab = NonNullable<(typeof ui)["workTab"]>;

// Shared DOM identities keep the outer strip and each split pane's dynamic
// tabpanel associated without duplicating IDs when both panes are mounted.
export function chatTabDomId(id: string): string {
  return `aura-chat-tab-${encodeURIComponent(id)}`;
}
export function workTabDomId(pane: "a" | "b", tab: string, outer = false): string {
  return `${outer ? "outer-" : ""}aura-${pane}-work-tab-${tab}`;
}
export function chatPanelDomId(pane: "a" | "b"): string {
  return `${pane}-chat-panel`;
}
export function workPanelDomId(pane: "a" | "b"): string {
  return `${pane}-work-panel`;
}

// --- 4.4.1 chat tab strip ---------------------------------------------------
// Chats register here whenever they become current (sidebar click, hash route,
// restore-on-boot). Titles ride along so the strip never needs its own fetch.

// Which side panels are on screen. From 800 to 1100 px there is room for one
// beside the chat, so opening one puts the other away; under 800 they lie over it.
export const panelShown = () => ui.rightPanelOpen && !(ui.narrowRight && !ui.userMovedRightInNarrow);
export const sideShown = () => !ui.sidebarCollapsed && !(ui.narrowLeft && !ui.userMovedLeftInNarrow)
  && !(ui.narrowRight && !ui.narrowLeft && panelShown());
export function toggleSide() {
  const open = !sideShown();
  if (open && ui.narrowRight && !ui.narrowLeft && panelShown()) ui.rightPanelOpen = false;
  ui.sidebarCollapsed = !open;
  ui.userMovedLeftInNarrow ||= ui.narrowLeft;
  persist();
}
export function togglePanel() {
  ui.rightPanelOpen = !panelShown();
  ui.userMovedRightInNarrow ||= ui.narrowRight;
  persist();
}

export function ensureChatTab(id: string, title: string) {
  if (!id) return;
  const i = ui.chatTabs.findIndex((t) => t.id === id);
  if (i === -1) ui.chatTabs = [...ui.chatTabs, { id, title }];
  else if (title && ui.chatTabs[i].title !== title) {
    ui.chatTabs = ui.chatTabs.map((t, j) => (j === i ? { ...t, title } : t));
  }
}

export function selectChatTab(id: string) {
  const t = ui.chatTabs.find((x) => x.id === id);
  if (!t) return;
  ui.rail = "chats";
  ui.currentChatId = t.id;
  ui.currentChatTitle = t.title;
  persist();
  nav("chats", t.id);
}

export function closeChatTab(id: string) {
  const i = ui.chatTabs.findIndex((t) => t.id === id);
  if (i === -1) return;
  ui.chatTabs = ui.chatTabs.filter((t) => t.id !== id);
  if (ui.currentChatId === id) {
    // editor convention: closing the active tab lands on its neighbour
    const next = ui.chatTabs[i] ?? ui.chatTabs[i - 1];
    ui.currentChatId = next?.id ?? "";
    ui.currentChatTitle = next?.title ?? "";
    persist();
    nav("chats", next?.id ?? null);
  }
}

export function cycleChatTab(back: boolean) {
  const n = ui.chatTabs.length;
  if (n === 0) return;
  const i = ui.chatTabs.findIndex((t) => t.id === ui.currentChatId);
  const at = i === -1 ? 0 : (((back ? i - 1 : i + 1) % n) + n) % n; // both directions wrap
  selectChatTab(ui.chatTabs[at].id);
}

// --- 4.4.2 split centre -----------------------------------------------------

export function toggleSplit() {
  ui.splitOpen = !ui.splitOpen;
}

let persisted = () => {};
export const whenPersisted = (run: () => void) => { persisted = run; };
export function persist() {
  persisted();
  try {
    localStorage.setItem("aura.rail", ui.rail);
    localStorage.setItem("aura.sidebarWidth", String(ui.sidebarWidth));
    localStorage.setItem("aura.sidebarCollapsed", ui.sidebarCollapsed ? "1" : "0");
    localStorage.setItem("aura.rightPanelOpen", ui.rightPanelOpen ? "1" : "0");
    localStorage.setItem("aura.theme", ui.theme);
    if (ui.currentChatId) localStorage.setItem("aura.lastChat", ui.currentChatId);
    else localStorage.removeItem("aura.lastChat");
  } catch { /* no storage (private window) — fine */ }
}

// online/offline ride module scope: the listeners must exist before any page
// code dispatches (an onMount-attached pair raced the app's first dispatch)
if (typeof window !== "undefined") {
  window.addEventListener("online", () => { ui.offline = false; });
  window.addEventListener("offline", () => { ui.offline = true; });
}
