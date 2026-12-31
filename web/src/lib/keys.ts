// keys.ts — ONE key table. The sheet lists this; every handler reads it.
// Browser-in-a-tab limits (4.R.2): Ctrl+N/Ctrl+W are window-only; the palette
// rows for those actions exist for plain-tab users.

export type KeyDef = {
  combo: string; action: string; when: string; note?: string;
};

// What the shortcuts list says; an action not named here reads well as it is.
const SAY: Record<string, string> = {
  "toggle sidebar": "Show or hide the chat list", "toggle right panel": "Show or hide the right panel",
  "focus mode": "Show only the chat (Esc to leave)", "palette": "Search chats, pages and commands",
  "new chat": "New chat", "close chat tab": "Close this chat's tab",
  "next chat tab": "Next open chat", "previous chat tab": "Previous open chat",
  "split centre": "Show two things side by side", "open all outputs": "Open or fold every result",
  "search messages": "Find in this chat", "keys sheet": "Show this list",
  "rail item 1–6": "Open a page from the left bar", "stop running · close overlay": "Stop Aura, or close what is open",
  "send": "Send", "new line": "New line", "next diff file or hunk": "Next change",
  "previous diff file or hunk": "Previous change", "next diff file": "Next file", "previous diff file": "Previous file",
  "keep diff hunk": "Keep this change", "drop diff hunk": "Drop this change",
  "comment on diff hunk": "Comment on this change", "undo diff step": "Undo Aura's last edit",
  "toggle inline/split diff": "One column or two",
};
export const actionWords = (def: KeyDef): string => SAY[def.action] ?? def.action;

/** The list's parts: everywhere, while writing, and on the Changes page. */
export const keyGroup = (def: KeyDef): string =>
  def.when === "diff" ? "On the Changes page" : def.when === "in the message box" ? "While writing" : "Everywhere";

export const isMac = (): boolean =>
  typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform ?? "");

/** The keys as they are printed on this computer. Ctrl+Tab is Ctrl on a Mac too. */
export function comboWords(combo: string): string {
  if (!isMac() || combo.includes("Tab")) return combo;
  return combo.startsWith("Alt+") ? "Cmd+Option+" + combo.slice(4) : combo.replace("Ctrl+", "Cmd+");
}

export const KEYS: KeyDef[] = [
  { combo: "Ctrl+B", action: "toggle sidebar", when: "always" },
  { combo: "Ctrl+J", action: "toggle right panel", when: "always" },
  { combo: "Ctrl+.", action: "focus mode", when: "always" },
  { combo: "Ctrl+K", action: "palette", when: "always" },
  { combo: "Ctrl+N", action: "new chat", when: "always", note: "only in Aura's own window" },
  { combo: "Ctrl+W", action: "close chat tab", when: "chat open", note: "only in Aura's own window" },
  { combo: "Ctrl+Tab", action: "next chat tab", when: "tabs open" },
  { combo: "Ctrl+Shift+Tab", action: "previous chat tab", when: "tabs open" },
  { combo: "Ctrl+\\", action: "split centre", when: "chat open" },
  { combo: "Ctrl+O", action: "open all outputs", when: "chat open" },
  { combo: "Ctrl+F", action: "search messages", when: "chat open" },
  { combo: "Ctrl+/", action: "keys sheet", when: "always" },
  { combo: "?", action: "keys sheet", when: "always" },
  { combo: "Alt+1…6", action: "rail item 1–6", when: "always" },
  { combo: "Esc", action: "stop running · close overlay", when: "always" },
  { combo: "Enter", action: "send", when: "in the message box" },
  { combo: "Shift+Enter", action: "new line", when: "in the message box" },
  { combo: "j", action: "next diff file or hunk", when: "diff" },
  { combo: "k", action: "previous diff file or hunk", when: "diff" },
  { combo: "Shift+J", action: "next diff file", when: "diff" },
  { combo: "Shift+K", action: "previous diff file", when: "diff" },
  { combo: "[", action: "previous diff file", when: "diff" },
  { combo: "]", action: "next diff file", when: "diff" },
  { combo: "a", action: "keep diff hunk", when: "diff" },
  { combo: "x", action: "drop diff hunk", when: "diff" },
  { combo: "c", action: "comment on diff hunk", when: "diff" },
  { combo: "u", action: "undo diff step", when: "diff" },
  { combo: "s", action: "toggle inline/split diff", when: "diff" },
];

export function comboLabel(def: KeyDef): string { return def.combo; }

export function isAppWindow(): boolean {
  return typeof window !== "undefined" &&
    window.matchMedia("(display-mode: standalone)").matches;
}

export function matchesKey(e: KeyboardEvent, combo: string): boolean {
  // Handlers may name their registered chord, not a private copy of it. If the
  // row is absent from the shared table, that binding does not exist.
  if (!KEYS.some((def) => def.combo === combo)) return false;
  const want = combo.replace(/\s/g, "");
  // On a Mac the Cmd key does what Ctrl does elsewhere, and Ctrl stays free for
  // editing text. Option+number types a character there, so pages use Cmd+Option.
  const mac = isMac();
  const main = mac ? e.metaKey : e.ctrlKey, other = mac ? e.ctrlKey : e.metaKey;
  const mods =
    (main ? "Ctrl+" : "") + (e.altKey ? "Alt+" : "") +
    (e.shiftKey ? "Shift+" : "") + (other ? "Meta+" : "");
  let key = e.key;
  if (key === " ") key = "Space";
  if (key === "Escape") key = "Esc";
  if (key.length === 1) key = key.toUpperCase();
  const got = mods + key;
  // "?" is Shift+/ on most keyboards, so Shift is allowed
  if (want === "?") return key === "?" && !e.ctrlKey && !e.altKey && !e.metaKey;
  if (want === "Ctrl+\\") return got === "Ctrl+\\";
  if (/^[a-z]$/.test(want)) return e.key === want && !mods;
  if (want === "Ctrl+Tab") return e.ctrlKey && e.key === "Tab" && !e.shiftKey;
  if (want === "Ctrl+Shift+Tab") return e.ctrlKey && e.key === "Tab" && e.shiftKey;
  if (want.startsWith("Alt+")) {
    const m = want.match(/^Alt\+(\d)…(\d)$/);
    if (m) {
      const lo = m[1], hi = m[2];
      // Ctrl+Alt is AltGr on many keyboards: it types a character
      if (mac) return e.altKey && e.metaKey && !e.ctrlKey && e.code >= `Digit${lo}` && e.code <= `Digit${hi}`;
      return e.altKey && !e.ctrlKey && e.key >= lo && e.key <= hi;
    }
    const n = Number(want.slice(4));
    return e.altKey && Number.isInteger(n) && e.key === String(n);
  }
  return got === want;
}

export function findAction(e: KeyboardEvent, when: string): KeyDef | undefined {
  return KEYS.find((k) =>
    (k.when === "always" || k.when === when || k.when.split("|").includes(when)) &&
    matchesKey(e, k.combo));
}
