<!-- Box.svelte — the message box (B.6). Paste big → chip; files dropped/pasted →
chips; images → thumbnails; `/` at the start → the command list (fuzzy, desc +
usage); `@path` → file fuzzy from the api; `!cmd` → shell. Shift+Tab assist cycle. -->

<script module lang="ts">
  export { forgetDrafts } from "../lib/drafts.svelte";   // tests only
</script>

<script lang="ts">
import { fetchApi } from "../lib/api";
import { onDestroy, onMount, tick, untrack } from "svelte";
import { ui } from "../lib/state.svelte";
import { draftOf, draftState, keepDraftOf, type Chip } from "../lib/drafts.svelte";
import Controls from "./Controls.svelte";
import FolderPick from "../shell/FolderPick.svelte";

let {
  placeholder = "Message Aura",
  chatId = "",
  assist: assistIn = "L2",
  mode: modeIn = "",
  running = false,
  onSend = async (_t: string, _a?: { name: string; blob?: Blob }[]) => {},
  onStop = () => {},
  onTakeBack = async (): Promise<string | null> => null,
  queuedCount = 0,
  returned = null,
  onMode = () => {},
  threadGeneration = 0,
  lastUserText = "",
}: {
  placeholder?: string;
  chatId?: string;
  assist?: string;
  mode?: string;
  running?: boolean;
  onSend?: (t: string, attachments?: { name: string; blob?: Blob }[]) => Promise<void>;
  onStop?: () => void;
  onTakeBack?: () => Promise<string | null>;
  queuedCount?: number;
  returned?: { text: string } | null;   // words taken back, or given back by a stop
  onMode?: (assist: string, mode: string) => void;
  threadGeneration?: number;     // failed sends restore only into their origin thread
  lastUserText?: string;   // for Esc-Esc "edit earlier"
} = $props();

let value = $state("");
// Taken back, or stopped before it was read: before anything typed since.
let lastReturned: { text: string } | null = null;
$effect(() => {
  if (!returned || returned === lastReturned) return;
  lastReturned = returned;
  value = [returned.text, untrack(() => value)].filter((part) => part.trim()).join("\n\n");
});
let tall = $state(false);
let buffered = $state.raw<Chip[]>([]);
let sendError = $state("");
let sending = $state(false);
// Text put in by Aura (given back, a suggestion, a draft) gets its room too.
$effect(() => { void value; void inputEl; void tick().then(autogrow); });

let history: string[] = $state([]);
let histIdx = -1;
let histStash = "";
let lastEsc = 0;
let vimEnabled = $state(false);
let vimMode = $state<"insert" | "normal">("insert");
let vimPending = "";
let vimCount = "";
let vimRegister = "";
let vimUndo: string[] = [];
let lastVimKeys: string[] = [];

// Each chat keeps its own draft. A new chat getting its id is still the same
// thread (threadGeneration doesn't move), so its text stays where it is.
let draftChat = untrack(() => chatId), draftThread = untrack(() => threadGeneration);
function keepDraft() {
  keepDraftOf(draftChat, value.trim() || buffered.length ? { value, buffered } : null);
}
function openDraft() {
  const kept = draftOf(draftChat);
  value = kept?.value ?? "";
  buffered = kept?.buffered ?? [];
}
if (untrack(() => draftOf(draftChat))) openDraft();
// Words from an earlier visit arrive a moment after the box
$effect.pre(() => {
  if (draftState.loaded) untrack(() => { if (!value && !buffered.length && draftOf(draftChat)) openDraft(); });
});
$effect.pre(() => {
  const chat = chatId, thread = threadGeneration;
  untrack(() => {
    if (thread !== draftThread) {
      keepDraft();
      draftChat = chat; draftThread = thread;
      histIdx = -1; sendError = "";
      openDraft();
    } else if (chat !== draftChat) {
      keepDraftOf(draftChat, null);
      draftChat = chat;
    }
  });
});
// Kept as it is typed: focus mode shows a new box before the old one is gone.
$effect(() => { void value; void buffered; untrack(keepDraft); });
onDestroy(keepDraft);

// Shift+Tab goes through the terminal's modes; the menu under the box picks one.
// In a new chat the pick waits for its first message.
const SHARED_MODE_NEXT: Record<string, { assist: string; mode: string }> = {
  "L2:act": { assist: "L1", mode: "act" },
  "L1:act": { assist: "L2", mode: "plan" },
  "L2:plan": { assist: "L3", mode: "act" },
  "L3:act": { assist: "L2", mode: "act" },
};
let assistLevel = $state("L2");
let chatMode = $state("act");
let assistPending = false;
$effect(() => {
  const level = chatId ? assistIn : ui.newChatPicks.assist ?? ui.newChat.assist;
  const wanted = chatId ? modeIn : ui.newChatPicks.mode ?? "act";
  assistLevel = ["L1", "L2", "L3"].includes(level) ? level : "L2";
  chatMode = ["act", "plan", "discuss"].includes(wanted) ? wanted : "act";
});

async function setAsking(next: string, nextMode: string) {
  if (!chatId) { ui.newChatPicks = { ...ui.newChatPicks, assist: next, mode: nextMode }; return; }
  if (assistPending) return;
  assistPending = true;
  sendError = "";
  try {
    const response = await fetchApi(`/api/v1/chats/${encodeURIComponent(chatId)}/settings`, {
      method: "POST",
      headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ set: { assist: next, mode: nextMode }, permanent: false }),
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    assistLevel = next;
    chatMode = nextMode;
    onMode(next, nextMode);
    ui.panelGen++;
  } catch (error) {
    sendError = `couldn't change how much Aura asks (${error instanceof Error ? error.message : "request failed"})`;
  } finally {
    assistPending = false;
  }
}
function assistCycle() {
  const next = SHARED_MODE_NEXT[`${assistLevel}:${chatMode}`] ?? { assist: "L2", mode: "act" };
  void setAsking(next.assist, next.mode);
}

onMount(() => {
  const onSuggest = (ev: Event) => {
    value = (ev as CustomEvent<string>).detail || "";
    inputEl?.focus();
  };
  window.addEventListener("aura.suggest", onSuggest);
  if (ui.fillNext) { value = ui.fillNext; ui.fillNext = ""; void tick().then(() => inputEl?.focus()); }
  if (ui.sendNext) { value = ui.sendNext; ui.sendNext = ""; void send(); }
  // the API's per-project history first, localStorage as the fallback
  fetchApi("/api/v1/history", { headers: { "X-Aura-App": "1" } })
    .then((r) => (r.ok ? r.json() : null))
    .then((d) => { if (d?.history?.length) history = [...d.history].reverse(); })
    .catch(() => {});
  try { history = JSON.parse(localStorage.getItem(`okc.history.${location.host}`) || "[]"); } catch {}
  try { const parked = localStorage.getItem("okc.draft");   // Ctrl+S park comes back
        if (parked && !value) { value = parked; localStorage.removeItem("okc.draft"); } } catch {}
  try { vimEnabled = localStorage.getItem("aura.desktop.vim") === "1"; } catch {}
  return () => {
    window.removeEventListener("aura.suggest", onSuggest);
    for (const url of previewUrls.values()) URL.revokeObjectURL(url);
    previewUrls.clear();
  };
});

const CHAR_LIMIT = 10_000;

function toggleVim() {
  vimEnabled = !vimEnabled;
  vimMode = "insert";
  vimPending = "";
  vimCount = "";
  vimUndo = [];
  try { localStorage.setItem("aura.desktop.vim", vimEnabled ? "1" : "0"); } catch {}
}

async function send() {
  if (value.trim() === "/vim") {
    value = "";
    toggleVim();
    return;
  }
  if (sending) return;
  const generation = threadGeneration;
  const t = value.trim();
  if (running ? !t : (!t && !buffered.length)) return;
  const steer = running;
  // Steer is text-only; normal sends turn chips into real /attachments uploads.
  const atts = steer ? [] : buffered.map((b) => ({
    name: b.name,
    blob: b.blob ?? (b.raw != null ? new Blob([b.raw], { type: "text/plain" }) : undefined),
  }));
  const text = value;
  const chips = buffered;
  sendError = "";
  sending = true;
  picks = [];
  completionRevision++;                 // A menu still on its way stays closed
  // Keep the composer's instant clear; an upload/queue failure restores both.
  value = "";
  if (!steer) buffered = [];
  try {
    if (!steer && atts.length) await onSend(text, atts);
    else await onSend(text);
    if (t) pushHistory(t);
  } catch (e) {
    if (generation === threadGeneration) {
      value = text;
      sendError = e instanceof Error ? e.message : String(e);
      if (!steer) buffered = chips;  // failed uploads never silently lose chips
    }
  } finally {
    sending = false;
  }
}

function pushHistory(t: string) {
  history = [t, ...history.filter((h) => h !== t)].slice(0, 100);
  try { localStorage.setItem(`okc.history.${location.host}`, JSON.stringify(history)); } catch {}
}

function vimSet(text: string, caret: number, remember = true) {
  if (remember && text !== value) vimUndo = [...vimUndo.slice(-49), value];
  value = text;
  if (inputEl) {
    inputEl.value = text;
    const at = Math.max(0, Math.min(caret, text.length));
    inputEl.setSelectionRange(at, at);
  }
  autogrow();
}
function vimLineStart(at = vimCaret()) { return value.lastIndexOf("\n", Math.max(0, at - 1)) + 1; }
function vimLineEnd(at = vimCaret()) { const next = value.indexOf("\n", at); return next < 0 ? value.length : next; }
function vimCaret() { return inputEl?.selectionStart ?? value.length; }
function vimWordRight(at: number): number {
  const word = /\w/;
  let i = at;
  if (word.test(value[i] ?? "")) while (i < value.length && word.test(value[i])) i++;
  while (i < value.length && !word.test(value[i]) && value[i] !== "\n") i++;
  return Math.min(i, value.length);
}
function vimWordLeft(at: number): number {
  const word = /\w/;
  let i = Math.max(0, at - 1);
  while (i > 0 && !word.test(value[i]) && value[i] !== "\n") i--;
  while (i > 0 && word.test(value[i - 1])) i--;
  return i;
}
function vimWordEnd(at: number): number {
  const word = /\w/;
  let i = Math.min(at + 1, value.length);
  while (i < value.length && !word.test(value[i])) i++;
  while (i + 1 < value.length && word.test(value[i + 1])) i++;
  return Math.min(i, Math.max(0, value.length - 1));
}
function vimMotion(key: string, at = vimCaret()): number | null {
  if (key === "h") return Math.max(vimLineStart(at), at - 1);
  if (key === "l") return Math.min(Math.max(vimLineStart(at), vimLineEnd(at) - 1), at + 1);
  if (key === "w") return vimWordRight(at);
  if (key === "b") return vimWordLeft(at);
  if (key === "e") return vimWordEnd(at);
  if (key === "0") return vimLineStart(at);
  if (key === "^") {
    let i = vimLineStart(at);
    while (value[i] === " " || value[i] === "\t") i++;
    return i;
  }
  if (key === "$") return vimLineEnd(at);
  if (key === "G") return value.lastIndexOf("\n") + 1;
  return null;
}
function vimMoveLine(direction: number) {
  const at = vimCaret();
  const start = vimLineStart(at);
  const column = at - start;
  if (direction < 0) {
    if (start === 0) return;
    const previousEnd = start - 1;
    const previousStart = vimLineStart(previousEnd);
    vimSet(value, Math.min(previousStart + column, previousEnd), false);
  } else {
    const end = vimLineEnd(at);
    if (end >= value.length) return;
    const nextStart = end + 1;
    const nextEnd = vimLineEnd(nextStart);
    vimSet(value, Math.min(nextStart + column, nextEnd), false);
  }
}
function vimEdit(op: "d" | "c" | "y", motion: string, count: number) {
  const at = vimCaret();
  if (motion === op) {
    const start = vimLineStart(at);
    let end = vimLineEnd(at);
    for (let i = 1; i < count && end < value.length; i++) end = vimLineEnd(end + 1);
    const piece = value.slice(start, end);
    vimRegister = piece + "\n";
    if (op === "y") return;
    let removeEnd = end;
    if (op === "d") {
      if (end < value.length) removeEnd++;
      else if (start > 0) return vimSet(value.slice(0, start - 1) + value.slice(end), start - 1);
    }
    vimSet(value.slice(0, start) + value.slice(removeEnd), start);
    if (op === "c") vimMode = "insert";
    return;
  }
  let target = at;
  for (let i = 0; i < count; i++) {
    const motionKey = op === "c" && motion === "w" ? "e" : motion;
    target = vimMotion(motionKey, target) ?? at;
    if (motion === "e" || (op === "c" && motion === "w")) target++;
  }
  const start = Math.min(at, target), end = Math.max(at, target);
  vimRegister = value.slice(start, end);
  if (op !== "y") {
    vimSet(value.slice(0, start) + value.slice(end), start);
    if (op === "c") vimMode = "insert";
  }
}
function vimKey(key: string): boolean {
  if (vimMode === "insert") {
    if (key !== "Escape") return false;
    vimMode = "normal";
    vimSet(value, Math.max(vimLineStart(), vimCaret() - 1), false);
    return true;
  }
  if (key === "Enter") { void send(); return true; }
  if (key === "Escape") { vimPending = ""; vimCount = ""; return false; }
  if (/^[1-9]$/.test(key) || (key === "0" && vimCount)) {
    vimCount += key;
    return true;
  }
  const count = Math.max(1, Number(vimCount || 1));
  const sequence = vimPending + key;
  vimPending = "";
  vimCount = "";

  if (vimPending === "" && ["f", "F", "r"].includes(sequence[0]) && sequence.length === 2) {
    const command = sequence[0], target = sequence[1];
    if (command === "r") {
      const at = vimCaret();
      if (at < vimLineEnd()) vimSet(value.slice(0, at) + target + value.slice(at + 1), at);
      lastVimKeys = ["r", target];
    } else {
      const at = vimCaret();
      const found = command === "f"
        ? value.indexOf(target, at + 1)
        : value.lastIndexOf(target, at - 1);
      if (found >= vimLineStart() && found >= 0 && (command === "f" ? found < vimLineEnd() : true)) {
        vimSet(value, found, false);
      }
    }
    return true;
  }
  if (["f", "F", "r", "g", "d", "c", "y"].includes(sequence)) {
    vimPending = sequence;
    vimCount = count > 1 ? String(count) : "";
    return true;
  }
  if (sequence === "gg") { vimSet(value, 0, false); return true; }
  if (sequence.length === 2 && ["d", "c", "y"].includes(sequence[0])) {
    if (sequence[1] === sequence[0] || "web".includes(sequence[1])) {
      vimEdit(sequence[0] as "d" | "c" | "y", sequence[1], count);
      if (sequence[0] !== "y") lastVimKeys = [sequence[0], sequence[1]];
      return true;
    }
  }

  if ("hlwbe0^$G".includes(key) && key.length === 1) {
    let at = vimCaret();
    for (let i = 0; i < count; i++) at = vimMotion(key, at) ?? at;
    vimSet(value, at, false);
    return true;
  }
  if (key === "j" || key === "k") { vimMoveLine(key === "j" ? 1 : -1); return true; }
  if (key === "x" || key === "X") {
    const at = vimCaret();
    const start = key === "x" ? at : Math.max(0, at - count);
    const end = key === "x" ? Math.min(value.length, at + count) : at;
    vimRegister = value.slice(start, end);
    vimSet(value.slice(0, start) + value.slice(end), start);
    lastVimKeys = [key];
    return true;
  }
  if (key === "D" || key === "C") {
    const at = vimCaret(), end = vimLineEnd(at);
    vimRegister = value.slice(at, end);
    vimSet(value.slice(0, at) + value.slice(end), at);
    if (key === "C") vimMode = "insert";
    lastVimKeys = [key];
    return true;
  }
  if (key === "S") { vimEdit("c", "c", count); lastVimKeys = [key]; return true; }
  if ((key === "p" || key === "P") && vimRegister) {
    const at = vimCaret();
    if (vimRegister.endsWith("\n")) {
      const insertAt = key === "p" ? vimLineEnd(at) : vimLineStart(at);
      const prefix = key === "p" ? "\n" : "";
      const text = prefix + vimRegister;
      vimSet(value.slice(0, insertAt) + text + value.slice(insertAt), insertAt + prefix.length);
    } else {
      const insertAt = at + (key === "p" && value ? 1 : 0);
      vimSet(value.slice(0, insertAt) + vimRegister.repeat(count) + value.slice(insertAt), insertAt + vimRegister.length * count - 1);
    }
    return true;
  }
  if (key === "~") {
    const at = vimCaret();
    if (at < value.length) {
      const char = value[at];
      vimSet(value.slice(0, at) + (char === char.toUpperCase() ? char.toLowerCase() : char.toUpperCase()) + value.slice(at + 1), at + 1);
      lastVimKeys = [key];
    }
    return true;
  }
  if (key === "J") {
    const end = vimLineEnd();
    if (end < value.length) vimSet(value.slice(0, end) + " " + value.slice(end + 1).trimStart(), end);
    return true;
  }
  if (key === "u") {
    const previous = vimUndo.pop();
    if (previous != null) {
      const caret = Math.min(vimCaret(), previous.length);
      vimSet(previous, caret, false);
    }
    return true;
  }
  if (key === ".") {
    for (const change of lastVimKeys) vimKey(change);
    return true;
  }
  if ("iaIAoO".includes(key) && key.length === 1) {
    const at = vimCaret();
    if (key === "a") vimSet(value, Math.min(value.length, at + 1), false);
    if (key === "I") vimSet(value, vimLineStart(at), false);
    if (key === "A") vimSet(value, vimLineEnd(at), false);
    if (key === "o") {
      const end = vimLineEnd(at);
      vimSet(value.slice(0, end) + "\n" + value.slice(end), end + 1);
    }
    if (key === "O") {
      const start = vimLineStart(at);
      vimSet(value.slice(0, start) + "\n" + value.slice(start), start);
    }
    vimMode = "insert";
    return true;
  }
  return true; // NORMAL consumes ordinary characters instead of inserting them.
}

function handleVim(e: KeyboardEvent): boolean {
  if (!vimEnabled || e.ctrlKey || e.metaKey || e.altKey || (e.shiftKey && e.key === "Tab")) return false;
  if (e.key.length !== 1 && !["Escape", "Enter"].includes(e.key)) return false;
  return vimKey(e.key);
}

function onKeyDown(e: KeyboardEvent) {
  if (e.altKey && e.key.toLowerCase() === "v") {
    e.preventDefault();
    e.stopPropagation();       // Alt+Enter remains the documented newline chord
    void attachClipboard();
    return;
  }
  if (picks.length && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
    pickIdx = e.key === "ArrowDown" ? (pickIdx + 1) % picks.length
      : (pickIdx <= 0 ? picks.length : pickIdx) - 1;
    e.preventDefault(); return;
  }
  // A fully typed command runs on Enter; anything else takes the pick (as in the terminal)
  if (picks.length && e.key === "Enter" && pickKind === "cmd"
      && (pickIdx < 0 || value.toLowerCase().split(" ").at(-1) === picks[pickIdx]?.label.toLowerCase())) picks = [];
  if (picks.length && pickIdx < 0 && e.key === "Tab") pickIdx = 0;
  if (picks.length && (e.key === "Tab" || e.key === "Enter")) { applyPick(); e.preventDefault(); return; }
  if (e.key === "Escape" && picks.length) { picks = []; e.preventDefault(); return; }
  if (handleVim(e)) { e.preventDefault(); return; }
  if (e.key === "Enter" && ui.sendKey === "ctrl-enter" && !e.ctrlKey && !e.metaKey) return;    // newline
  if (e.key === "Enter" && !e.shiftKey && !e.altKey) {
    if (value.endsWith("\\")) {           // 5.6.1 trailing '\' = a soft wrap
      value = value.slice(0, -1) + "\n";
      e.preventDefault(); return;
    }
    send(); e.preventDefault(); return;
  }
  if (e.key === "Enter" && (e.shiftKey || e.altKey)) {
    return;    // newline
  }
  if (e.key === "Escape") {
    const now = Date.now();
    const secondEscape = now - lastEsc < 600;
    if (secondEscape && value.trim()) {
      value = "";
      lastEsc = 0;
      e.preventDefault();
      return;
    }
    if (value.trim()) {
      if (e.shiftKey) { value = ""; e.preventDefault(); }
      lastEsc = now;
      return;
    }
    if (running) { lastEsc = 0; onStop(); e.preventDefault(); return; }
    // 5.6.2 Esc-Esc (quick double) — edit the latest real user message
    if (secondEscape && lastUserText) {
      value = lastUserText;
      lastEsc = 0;
      e.preventDefault();
      return;
    }
    lastEsc = now;
    e.preventDefault();
    return;
  }
  if (e.ctrlKey && e.key === "r") {        // 5.6.3 Ctrl+R searches the history
    const hit = history.find((h, i) => i > histIdx && h.toLowerCase().includes(value.toLowerCase()));
    if (hit) { value = hit; histIdx = history.indexOf(hit); }
    e.preventDefault(); return;
  }
  if (e.key === "ArrowUp" || e.key === "ArrowDown") {
    if (e.shiftKey || e.ctrlKey || e.metaKey || e.altKey) return;
    // Inside a message the arrows move the cursor; only when it can't move
    // further do they go through what you sent before (as in the terminal).
    if (value) {
      const field = inputEl, at = field?.selectionStart, end = field?.selectionEnd, was = value;
      const up = e.key === "ArrowUp";
      setTimeout(() => {
        if (field && was === value && field.selectionStart === at && field.selectionEnd === end) browse(up);
      });
      return;
    }
    if (e.key === "ArrowDown") return;
    if (queuedCount > 0) {
      sendError = "";
      void onTakeBack().catch(() => { sendError = "couldn't take the queued message back"; });
      e.preventDefault();
      return;
    }
    browse(true);
    e.preventDefault();
    return;
  }
  if (e.ctrlKey && e.key === "s") { parkDraft(); e.preventDefault(); return; }
  if (e.ctrlKey && e.key === "g") { tall = !tall; e.preventDefault(); return; }
  if (e.shiftKey && e.key === "Tab") { assistCycle(); e.preventDefault(); return; }
}

// ↑ older / ↓ newer among what you sent before; typed text narrows it to messages
// that start the same, and comes back after the newest one.
function browse(up: boolean) {
  if (histIdx < 0 || history[histIdx] !== value) { histIdx = -1; histStash = value; }
  if (!up && histIdx < 0) return;
  const prefix = histStash.trim();
  let i = histIdx + (up ? 1 : -1);
  while (i >= 0 && i < history.length && (!history[i].startsWith(prefix) || history[i] === histStash)) i += up ? 1 : -1;
  if (i >= history.length) return;
  histIdx = i;
  value = i < 0 ? histStash : history[i];
}

function parkDraft() {
  try {
    localStorage.setItem("okc.draft", value);
    value = "";
  } catch {}
}

async function onPaste(e: ClipboardEvent) {
  const items = e.clipboardData?.items;
  if (!items) return;
  const text = e.clipboardData?.getData("text") ?? "";
  const files = [...items].filter((i) => i.kind === "file");
  for (const f of files) {
    const blob = f.getAsFile();
    if (!blob) continue;
    e.preventDefault();
    buffered = [...buffered, {
      kind: blob.type.startsWith("image/") ? "image" : "file",
      name: blob.name || "pasted.bin", size: blob.size, blob }];
  }
  if (text.length > CHAR_LIMIT) {
    buffered = [...buffered, { kind: "text", name: `Pasted text #${buffered.length + 1}`,
                              size: text.length, raw: text }];
    e.preventDefault();
  }
}

async function onDrop(e: DragEvent) {
  if (!e.dataTransfer) return;
  for (const it of [...e.dataTransfer.items]) {
    if (it.kind !== "file") continue;
    const f = it.getAsFile();
    if (f) buffered = [...buffered, {
      kind: f.type.startsWith("image/") ? "image" : "file", name: f.name, size: f.size, blob: f }];
  }
  e.preventDefault();
}

async function pickFiles(e: Event) {
  const input = e.target as HTMLInputElement;
  for (const f of Array.from(input.files ?? [])) {
    buffered = [...buffered, {
      kind: f.type.startsWith("image/") ? "image" : "file", name: f.name, size: f.size, blob: f }];
  }
  input.value = "";   // picking the same file twice is still an intentional action
}
let fileEl = $state<HTMLInputElement>();
const previewUrls = new Map<Blob, string>();
function previewUrl(blob: Blob): string {
  let url = previewUrls.get(blob);
  if (!url) {
    url = URL.createObjectURL(blob);
    previewUrls.set(blob, url);
  }
  return url;
}

async function attachClipboard() {
  sendError = "";
  try {
    if (!navigator.clipboard || typeof navigator.clipboard.read !== "function") {
      throw new Error("clipboard images are unavailable");
    }
    const items = await navigator.clipboard.read();
    let attached = 0;
    for (const item of items) {
      for (const type of item.types.filter((kind) => kind.startsWith("image/"))) {
        const blob = await item.getType(type);
        const extension = type.slice("image/".length).replace(/[^a-z0-9]/gi, "") || "img";
        buffered = [...buffered, {
          kind: "image", name: `clipboard-${Date.now()}.${extension}`, size: blob.size, blob,
        }];
        attached++;
      }
    }
    if (!attached) sendError = "there is no image on the clipboard";
  } catch {
    sendError = "couldn't read a clipboard image; check clipboard permission or paste the image directly";
  }
}

// the "/" command menu and "@" file fuzzy, live from the API
type Pick = { label: string; note: string; insert?: string; kind?: string };
let picks = $state<Pick[]>([]);
let pickIdx = $state(0);
let pickKind = $state<"" | "cmd" | "file">("");

function fuzzyScore(candidate: string, fragment: string): number | null {
  const text = candidate.toLowerCase();
  const query = fragment.toLowerCase();
  if (!query) return 0;
  if (text.startsWith(query)) return candidate.length;
  const contained = text.indexOf(query);
  if (contained >= 0) return 100 + contained + candidate.length / 1000;
  let at = 0;
  let first = -1;
  let last = -1;
  for (const char of query) {
    const found = text.indexOf(char, at);
    if (found === -1) return null;
    if (first === -1) first = found;
    last = found;
    at = found + 1;
  }
  return 200 + (last - first) + candidate.length / 1000;
}

function fuzzyLabels(labels: string[], fragment: string): string[] {
  return labels.map((label) => ({ label, score: fuzzyScore(label, fragment) }))
    .filter((entry): entry is { label: string; score: number } => entry.score !== null)
    .sort((a, b) => a.score - b.score || a.label.localeCompare(b.label))
    .map((entry) => entry.label);
}

let completionRevision = 0;

// The menu is the terminal's own (same names, skills, own commands, choices).
async function commandPicks(line: string, revision: number) {
  try {
    const r = await fetchApi(`/api/v1/complete/commands?q=${encodeURIComponent(line)}`,
                             { headers: { "X-Aura-App": "1" } });
    if (!r.ok) return;
    const d = await r.json() as { items?: Pick[] };
    if (revision !== completionRevision) return;
    picks = d.items ?? [];
    // "/mode " runs as it is: a choice is taken only once it is picked
    pickIdx = line.endsWith(" ") ? -1 : 0;
  } catch { /* offline — the menu stays closed */ }
}

function updatePicks() {
  const t = value;
  const revision = ++completionRevision;
  if (/^\/[^\n]*$/.test(t)) {                // A command starts the message
    pickKind = "cmd";
    void commandPicks(t, revision);
    return;
  }
  const file = /(?:^|\s)@([\w.-]*)$/.exec(t);
  if (!file) { picks = []; pickKind = ""; return; }
  pickKind = "file";
  pickIdx = 0;
  const frag = file[1].toLowerCase();
  void (async () => {
    try {
      const r = await fetchApi(`/api/v1/complete/files?q=${encodeURIComponent(frag)}&chat=${encodeURIComponent(ui.currentChatId)}`,
                            { headers: { "X-Aura-App": "1" } });
      if (r.ok) {
        const d = await r.json();
        if (revision !== completionRevision || pickKind !== "file") return;
        picks = fuzzyLabels((d.files ?? []).filter((f: unknown): f is string => typeof f === "string"), frag)
          .slice(0, 6).map((f: string) => ({ label: f, note: "file" }));
      }
    } catch { /* ignore */ }
  })();
}

function applyPick() {
  const sel = picks[pickIdx];
  if (!sel) return;
  picks = [];
  if (pickKind === "cmd") {
    value = value.replace(/\S*$/, () => sel.insert ?? sel.label + " ");
    if (sel.kind === "cmd") updatePicks();      // Its choices, if it has any
  } else {
    value = value.replace(/@[\w.-]*$/, () => "@" + sel.label + " ");
  }
  inputEl?.focus();
}

let inputEl = $state<HTMLTextAreaElement>();
function onInput() {
  updatePicks();
  autogrow();
}
function autogrow() {
  if (!inputEl) return;
  inputEl.style.height = "auto";
  inputEl.style.height = Math.min(inputEl.scrollHeight, tall ? 400 : 120) + "px";
  inputEl.style.overflowY = inputEl.scrollHeight > currentMax() ? "auto" : "hidden";
}
function currentMax() { return tall ? 400 : 120; }
</script>

<div class="box" class:tall class:running data-vim={vimEnabled ? vimMode : undefined}>
  {#if picks.length}
    <div class="picks" role="listbox" aria-label="completions">
      {#each picks as p, i (p.label)}
        <button class="pick" class:sel={i === pickIdx} role="option"
                {@attach (el) => { if (i === pickIdx) el.scrollIntoView({ block: "nearest" }); }} aria-selected={i === pickIdx}
                onclick={() => { pickIdx = i; applyPick(); }}>
          <span class="pl mono">{p.label}</span><span class="pn">{p.note}</span>
        </button>
      {/each}
    </div>
  {/if}
  <div class="box-inner">
    <span class="prompt mono">›</span>
    <textarea bind:this={inputEl} bind:value
      placeholder={placeholder} class="field" aria-label="message Aura"
      rows={tall ? 10 : 2} onkeydown={onKeyDown} oninput={onInput}
      onpaste={onPaste} ondrop={onDrop}></textarea>
    {#if running}
      <button class="stop" onclick={() => onStop()} disabled={!!ui.activity.stopping} title="Stop Aura (Esc)">
        <span class="sq" aria-hidden="true"></span>{ui.activity.stopping ? "Stopping…" : "Stop"}</button>
    {/if}
    {#if !running || value.trim()}
      <button class="send" onclick={send} disabled={!value.trim() && !buffered.length}
              title={running ? "Aura reads it at its next step (Enter)" : "Enter"}>Send</button>
    {/if}
  </div>
  {#if buffered.length}
    <div class="chips">
      {#each buffered as b}
        <span class="chip mono" title={`${b.name} (${b.size} B)`}>
          {#if b.kind === "image" && b.blob}
            <img class="chip-thumb" src={previewUrl(b.blob)} alt={b.name} />
          {/if}
          [{b.kind} · {b.name}]
          <button class="chipx" onclick={() => buffered = buffered.filter((x) => x !== b)} aria-label={`remove ${b.name}`}>×</button>
        </span>
      {/each}
    </div>
  {/if}
  {#if sendError}<div class="senderr" role="alert">{sendError}</div>{/if}
  {#if !chatId}<FolderPick />{/if}
  <div class="hint">
    <button class="attach" onclick={() => fileEl?.click()}>＋ Attach</button>
    <input class="filepick" bind:this={fileEl} type="file" multiple onchange={pickFiles} tabindex="-1" aria-label="choose files to attach" />
    <Controls {chatId} assist={assistLevel} mode={chatMode} onAsk={setAsking} />
  </div>
</div>

<style>
.box { background: transparent; padding: 10px 20px 14px; }
.picks { border: 1px solid var(--line-2); border-radius: var(--r-card); background: var(--raised); box-shadow: var(--pop);
  margin-bottom: 4px; overflow: hidden auto; max-height: 300px; }
.pick { display: flex; gap: 10px; width: 100%; text-align: left; background: none;
  border: none; padding: 4px 10px; cursor: pointer; font: inherit; color: var(--text-2); }
.pick.sel, .pick:hover { background: var(--bg); }
.pl { color: var(--accent); }
.pn { color: var(--muted); font-size: 11.5px; overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap; }
/* The composer: a raised, rounded panel like Teams' (soft focus ring, no hard frame). */
.box-inner { display: flex; align-items: flex-end; gap: 10px;
  background: var(--glass-composer, var(--raised)); border: 1px solid var(--line-2);
  border-radius: var(--r-panel); padding: 10px 10px 10px 16px; box-shadow: var(--shadow);
  backdrop-filter: var(--blur-composer, none);
  transition: border-color var(--t-fast) var(--ease), box-shadow var(--t-fast) var(--ease); }
.box-inner:focus-within { border-color: color-mix(in oklch, var(--acc) 45%, transparent);
  box-shadow: 0 0 0 3px color-mix(in oklch, var(--acc) 14%, transparent); }
.field { flex: 1; background: transparent; border: none; outline: none; resize: none;
  color: var(--text); font: inherit; font-size: 14.5px; min-height: 40px; line-height: 1.5; padding: 6px 0; }
.field::placeholder { color: var(--muted); }
.field:focus-visible { outline: none; }
.send { background: var(--acc); color: var(--on-acc); border: none; font-weight: 600;
  border-radius: var(--r-card); padding: 7px 16px; cursor: pointer; font-size: 13.5px;
  transition: filter var(--t-fast) var(--ease), transform var(--t-press) var(--spring); }
.send:hover:not(:disabled) { filter: brightness(1.08); }
.send:active:not(:disabled) { transform: scale(.97); }
.send:disabled { opacity: 0.55; cursor: default; }
.stop { display: inline-flex; align-items: center; gap: 7px; background: none; color: var(--text); cursor: pointer;
  border: 1px solid var(--line-strong); border-radius: var(--r-card); padding: 6px 14px; font: inherit; font-size: 13.5px; }
.stop:hover:not(:disabled) { background: var(--hover); }
.stop:disabled { color: var(--muted); cursor: default; }
.sq { width: 9px; height: 9px; border-radius: 2px; background: currentColor; }
.prompt { display: none; }
.chips { padding-top: 6px; display: flex; gap: 6px; flex-wrap: wrap; }
.chip { background: var(--bg); border: 1px solid var(--line); border-radius: 999px;
  padding: 0 8px; font-size: 11.5px; color: var(--text-2); display: inline-flex;
  align-items: center; gap: 5px; }
.chip-thumb { width: 28px; height: 28px; object-fit: cover; border-radius: 50%;
  margin-left: -6px; }
.chipx { background: none; border: none; color: var(--muted); cursor: pointer; padding: 0 0 0 5px; }
.chipx:hover { color: var(--err); }
.senderr { padding-top: 5px; color: var(--err); font-size: 12px; }
.attach { background: none; border: none; cursor: pointer; color: var(--text-2); padding: 2px 8px; margin: 0 2px 0 -8px;
  border-radius: var(--r-ctl); font: inherit; font-size: 12.5px; }
.attach:hover { background: var(--hover); color: var(--text); }
.filepick { display: none; }
.hint { position: relative; padding: 6px 8px 0; color: var(--muted); font-size: 12px; display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
.box.tall .field { min-height: 200px; }
.box.running .prompt { animation: pulse 1s infinite; }
@keyframes pulse { from { opacity: 1; } 50% { opacity: 0.4; } to { opacity: 1; } }
</style>
