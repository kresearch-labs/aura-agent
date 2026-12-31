// view.svelte.ts — what this window remembers between visits. Each project's
// Aura has its own address, so the browser would start empty in every one:
// Aura keeps the panes' sizes per profile, open chats and unsent words per project.
import { fetchApi } from "./api";
import { ui, whenPersisted } from "./state.svelte";
import { draftWords, loadDrafts, onDraftsChanged } from "./drafts.svelte";

let ready = false;                 // nothing is saved before the first answer
let saved = "";
let timer: ReturnType<typeof setTimeout> | undefined;

const now = () => ({
  layout: { sidebarWidth: ui.sidebarWidth, sidebarCollapsed: ui.sidebarCollapsed, rightPanelOpen: ui.rightPanelOpen },
  tabs: ui.chatTabs.map((t) => t.id),
  drafts: draftWords(),
});

export async function loadView() {
  try {
    const r = await fetchApi("/api/v1/view", { headers: { "X-Aura-App": "1" } });
    if (!r.ok) return;
    const d = await r.json();
    if (!Array.isArray(d?.tabs)) return;
    if (typeof d.layout?.sidebarWidth === "number") ui.sidebarWidth = d.layout.sidebarWidth;
    if (typeof d.layout?.sidebarCollapsed === "boolean") ui.sidebarCollapsed = d.layout.sidebarCollapsed;
    if (typeof d.layout?.rightPanelOpen === "boolean") ui.rightPanelOpen = d.layout.rightPanelOpen;
    const back = d.tabs as { id: string; title: string }[];
    ui.chatTabs = [...back, ...ui.chatTabs.filter((t) => !back.some((b) => b.id === t.id))];
    loadDrafts(d.drafts ?? {});
    saved = JSON.stringify(now());
    ready = true;
  } catch { /* the window starts plain */ }
}

export async function saveView() {
  clearTimeout(timer);
  const body = JSON.stringify(now());
  if (!ready || body === saved) return;
  saved = body;
  try {
    await fetchApi("/api/v1/view", { method: "POST", body, keepalive: body.length < 60_000,
      headers: { "X-Aura-App": "1", "Content-Type": "application/json" } });
  } catch { saved = ""; }
}
export function viewChanged() {
  clearTimeout(timer);
  if (ready) timer = setTimeout(() => { void saveView(); }, 500);
}
whenPersisted(viewChanged);
onDraftsChanged(viewChanged);
