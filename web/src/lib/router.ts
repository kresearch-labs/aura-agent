// No library — 30 lines, hashchange only, back/forward is the browser's own.

import { onMount } from "svelte";
import { ui, persist } from "./state.svelte";

export type Route = { view: string; chatId: string | null; part?: string };

// Only destinations mounted by CentrePane are public routes. In particular an
// unknown hash must not silently replace a usable page with an unrelated chat.
const VIEWS = new Set([
  "chats", "projects", "library", "jobs", "agents", "team", "persona",
  "commands", "capabilities", "safety", "insights", "settings", "help", "dev",
]);
const SUBROUTE_VIEWS = new Set(["projects", "library", "insights", "safety", "settings"]);

export function parseHash(hash: string): Route | null {
  const parts = hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  if (parts.length === 0) return { view: "chats", chatId: null };
  if ((parts[0] === "chats" || parts[0] === "chat") && parts.length <= 2) {
    return { view: "chats", chatId: parts[1] || null };
  }
  const view = parts[0] === "scheduled" ? "jobs" : parts[0];
  if (parts.length === 2 && SUBROUTE_VIEWS.has(view)) {
    return { view, chatId: null, part: parts[1] };
  }
  if (parts.length !== 1 || !VIEWS.has(view)) return null;
  return { view, chatId: null };
}

export function nav(view: string, chatId: string | null = null): void {
  if (typeof window === "undefined") return;
  const hash = chatId ? `#/${view}/${chatId}` : `#/${view}`;
  if (!parseHash(hash)) return;
  if (window.location.hash === hash) {
    window.dispatchEvent(new HashChangeEvent("hashchange"));  // idempotent
    return;
  }
  window.location.hash = hash;
}

export function useHashRoute(on: (r: Route) => void): () => void {
  if (typeof window === "undefined") return () => {};
  const apply = () => {
    const route = parseHash(window.location.hash || "#/");
    if (route) on(route);
  };
  window.addEventListener("hashchange", apply);
  apply();
  return () => window.removeEventListener("hashchange", apply);
}

/** An empty chat with the cursor in its message box. */
export function newChat() {
  ui.rail = "chats";
  ui.currentChatId = "";
  ui.currentChatTitle = "";
  persist();
  nav("chats");
  setTimeout(() => document.querySelector<HTMLElement>('[aria-label="message Aura"]')?.focus(), 0);
}
