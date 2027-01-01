<!-- Stream.svelte — the message stream on virtua. Older pages land on top when
you scroll up (virtua's `shift` only while we're prepending), content batching
lives in lib/stream.ts, and "↓ new messages" floats when you scroll up. -->

<script lang="ts">
import { VList } from "virtua/svelte";
import { onMount, tick, untrack } from "svelte";
import { matchesKey } from "../lib/keys";
import type { Snippet } from "svelte";
import Message from "./Message.svelte";
import Queue from "./Queue.svelte";
import Box from "./Box.svelte";
import type { Msg } from "./Message.svelte";
import type { Step as StepType } from "./Step.svelte";
import type { Live } from "./Working.svelte";

let {
  items = [] as Msg[],
  queued = [] as string[],
  queuedKinds = [] as string[],
  onSend = async (_text: string) => {},
  onStop = () => {},
  onTakeBack = async (): Promise<string | null> => null,
  isRunning = false,
  reviewing = false,
  live = {} as Live,
  hasMore = false,
  onLoadOlder = async () => {},
  threadGeneration = 0,
  tail,
  boxPlaceholder = "Message Aura",
  chatId = "",
  assist = "L2",
  mode = "",
  legend = "",
  returned = null,
  onMode = () => {},
  onShowOutput,
  looking = false,
  onFixReview,
}: {
  items?: Msg[];
  queued?: string[];
  queuedKinds?: string[];
  onSend?: (text: string) => Promise<void>;
  onStop?: () => void;
  onTakeBack?: () => Promise<string | null>;
  isRunning?: boolean;
  reviewing?: boolean;
  live?: Live;
  hasMore?: boolean;
  onLoadOlder?: () => Promise<void>;
  threadGeneration?: number;
  tail?: Snippet;
  boxPlaceholder?: string;
  chatId?: string;
  assist?: string;
  mode?: string;
  legend?: string;
  returned?: { text: string } | null;
  onMode?: (assist: string, mode: string) => void;
  onShowOutput?: (step: StepType) => void;
  looking?: boolean;
  onFixReview?: () => void;
} = $props();

let list = $state<any>();
let searchInput = $state<HTMLInputElement>();
let searchOpen = $state(false);
let searchQuery = $state("");
let searchMatchIndex = -1;
const searchMatches = $derived.by(() => {
  const query = searchQuery.trim().toLowerCase();
  if (!query) return [] as { message: Msg; index: number }[];
  return items.map((message, index) => ({ message, index }))
    .filter(({ message }) => message.text.toLowerCase().includes(query));
});
// "Fix these" belongs to the newest review only
const lastReview = $derived([...items].reverse().find((message) => message.review));
const fixable = $derived(lastReview?.review === "found" ? lastReview.seq : null);
const legendBeforeSeq = $derived(items.find((message) => message.role === "user" && message.by === "aura")?.seq);
let nativeList = $state<HTMLDivElement>();
let atBottom = $state(true);
let atTop = $state(false);
let sentHere = false;                    // a message went out from this box and isn't in the list yet
let newCount = $state(0);
let seenGeneration = threadGeneration;
let previousCount = items.length;
let previousTailSeq = items.at(-1)?.seq ?? null;
let prepping = $state(false);
let tailAligned = $state(false);
let jumpingStart = $state(false);
let historyError = $state("");
type HistoryPreparation = { generation: number; completion: Promise<void> };
let preparation: HistoryPreparation | null = null;

function currentPreparation(): HistoryPreparation | null {
  if (preparation && preparation.generation !== threadGeneration) {
    preparation = null;
    prepping = false;
    jumpingStart = false;
  }
  return preparation;
}

function prependOlder(): Promise<void> {
  const active = currentPreparation();
  if (active) return active.completion;
  if (!hasMore || !tailAligned) return Promise.resolve();
  const generation = threadGeneration;
  const operation = { generation, completion: Promise.resolve() } as HistoryPreparation;
  preparation = operation;
  prepping = true;
  operation.completion = (async () => {
    try {
      // A previous tail scrollToIndex can still be retrying asynchronously.
      // Replace it with the real top-edge request before Virtua prepends/shifts,
      // otherwise it shifts the stale bottom viewport back to the newest rows.
      if (list) await list.scrollTo(0);
      if (generation !== threadGeneration || preparation !== operation) return;
      await onLoadOlder();
      if (generation !== threadGeneration) return;
      await tick(); // Virtua applies shift against the newly measured first rows.
    } catch { /* ChatView keeps the same cursor for a later retry */ }
    finally {
      if (preparation === operation) {
        preparation = null;
        prepping = false;
      }
    }
  })();
  return operation.completion;
}

function onscroll(offset: number) {
  if (!list) return;
  atBottom = list.getScrollSize() - offset - list.getViewportSize() < 40;
  atTop = offset <= 0;
  if (atBottom) newCount = 0;
  // Virtua reports the actual top edge; use its existing prepend/shift path,
  // not a second list or a proximity-based scroll heuristic.
  if (offset === 0) void prependOlder();
}

function nativeScroll() {
  const scroller = nativeList;
  if (!scroller) return;
  atBottom = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 40;
  atTop = scroller.scrollTop <= 0;
  if (atBottom) newCount = 0;
  if (scroller.scrollTop === 0) void prependOlder();
}

function isStreaming(item: Msg, index: number): boolean {
  const conveyance = (item as Msg & { streamed?: boolean }).streamed;
  return isRunning && index === items.length - 1 && item.role === "assistant" && conveyance !== false;
}

function jumpStart(toStart = true): Promise<void> {
  const active = currentPreparation();
  if (jumpingStart) return active?.completion ?? Promise.resolve();
  const generation = threadGeneration;
  const operation = { generation, completion: Promise.resolve() } as HistoryPreparation;
  // Claim the shared prep state before joining the older operation.
  preparation = operation;
  jumpingStart = true;
  prepping = true;
  if (toStart) { atBottom = false; newCount = 0; }
  historyError = "";
  operation.completion = (async () => {
    try {
      if (active) await active.completion;
      while (hasMore && generation === threadGeneration && preparation === operation) {
        const previousFirst = items[0]?.seq;
        const previousLength = items.length;
        await onLoadOlder();
        await tick();
        if (generation !== threadGeneration || preparation !== operation) return;
        if (items.length === previousLength && items[0]?.seq === previousFirst) {
          historyError = "couldn't load the earlier messages yet";
          return;
        }
      }
      if (generation !== threadGeneration || preparation !== operation) return;
      await tick();
      if (generation !== threadGeneration || preparation !== operation) return;
      if (!toStart) return;
      if (list) list.scrollToIndex(0);
      else if (nativeList) nativeList.scrollTop = 0;
    } finally {
      if (preparation === operation) {
        preparation = null;
        prepping = false;
        jumpingStart = false;
      }
    }
  })();
  return operation.completion;
}

async function jumpEnd() {
  newCount = 0;
  atBottom = true;
  const generation = threadGeneration;
  await tick();
  if (generation !== threadGeneration || !items.length) return;
  if (list) list.scrollToIndex(items.length - 1, { align: "end" });
  else if (nativeList) nativeList.scrollTop = nativeList.scrollHeight;
  tailAligned = true;
}

function closeSearch() {
  searchOpen = false;
  marks()?.delete("aura-find");
  searchMatchIndex = -1;
}
function nextSearchMatch() {
  if (!searchMatches.length) return;
  searchMatchIndex = (searchMatchIndex + 1) % searchMatches.length;
  const target = searchMatches[searchMatchIndex].index;
  atBottom = target === items.length - 1;
  if (atBottom) newCount = 0;
  if (list) list.scrollToIndex(target);
  else nativeList?.children.item(target)?.scrollIntoView({ block: "center" });
}
// The found words are marked by the browser itself (nothing is written into the
// messages), and again when more of the chat comes into view.
type Marks = { set(name: string, value: unknown): void; delete(name: string): void };
const marks = (): Marks | undefined =>
  typeof CSS === "undefined" ? undefined : (CSS as unknown as { highlights?: Marks }).highlights;
let listBox = $state<HTMLElement>();
function markFound() {
  const Highlight = (globalThis as { Highlight?: new (...r: Range[]) => unknown }).Highlight;
  const words = searchQuery.trim().toLowerCase();
  if (!marks() || !Highlight || !listBox) return;
  const found: Range[] = [];
  if (words) for (const part of listBox.querySelectorAll(".utext, .md, .cmdout, .cblock-pre")) {
    const walk = document.createTreeWalker(part, NodeFilter.SHOW_TEXT);
    for (let node = walk.nextNode(); node; node = walk.nextNode()) {
      const text = (node.nodeValue ?? "").toLowerCase();
      for (let at = text.indexOf(words); at !== -1; at = text.indexOf(words, at + words.length)) {
        const range = new Range();
        range.setStart(node, at); range.setEnd(node, at + words.length);
        found.push(range);
      }
    }
  }
  marks()!.set("aura-find", new Highlight(...found));
}
$effect(() => {
  if (!searchOpen || !listBox) return;
  void searchQuery;
  let waiting = 0;
  const again = () => { if (!waiting) waiting = requestAnimationFrame(() => { waiting = 0; markFound(); }); };
  again();
  const seen = new MutationObserver(again);
  seen.observe(listBox, { childList: true, subtree: true, characterData: true });
  return () => { seen.disconnect(); cancelAnimationFrame(waiting); marks()?.delete("aura-find"); };
});
// The whole chat is searched, so its older messages are read first.
$effect(() => { if (searchOpen && searchQuery.trim() && hasMore) untrack(() => void jumpStart(false)); });

async function openSearch() {
  searchOpen = true;
  searchMatchIndex = -1;
  await tick();
  searchInput?.focus();
  searchInput?.select();
}
function searchKeys(e: KeyboardEvent) {
  if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeSearch(); }
  if (e.key === "Enter") { e.preventDefault(); nextSearchMatch(); }
}
function globalSearchKeys(e: KeyboardEvent) {
  if (!items.length || !matchesKey(e, "Ctrl+F")) return;
  e.preventDefault();
  void openSearch();
}
onMount(() => {
  window.addEventListener("keydown", globalSearchKeys);
  return () => window.removeEventListener("keydown", globalSearchKeys);
});

$effect(() => {
  const generation = threadGeneration;
  const count = items.length;
  const tailSeq = items.at(-1)?.seq ?? null;
  if (generation !== seenGeneration) {
    seenGeneration = generation;
    previousCount = count;
    previousTailSeq = tailSeq;
    newCount = 0;
    atBottom = true;
    return;
  }
  // A message sent here comes into view, wherever you had scrolled to.
  if (sentHere && count > previousCount && previousTailSeq !== null && tailSeq !== null && tailSeq > previousTailSeq
      && items.slice(previousCount).some((item) => item.role === "user" && item.by !== "aura")) {
    sentHere = false;
    untrack(() => void jumpEnd());
  } else if (count > previousCount && previousTailSeq !== null && tailSeq !== null
      && tailSeq > previousTailSeq && !atBottom) {
    newCount += count - previousCount;
  }
  previousCount = count;
  previousTailSeq = tailSeq;
});

$effect(() => {
  threadGeneration;
  currentPreparation();
  tailAligned = false;
  closeSearch();
  searchQuery = "";
});

$effect(() => {
  // A small thread is a plain scrolling box, so nothing moves it by itself:
  // while the person is at the end, keep the newest words in view. Watching the
  // written content (not its size) leaves the view alone when a fold is opened.
  const box = nativeList;
  if (!box) return;
  const follow = () => { atTop = box.scrollTop <= 0; if (atBottom && !prepping) box.scrollTop = box.scrollHeight; };
  const observer = new MutationObserver(follow);
  observer.observe(box, { childList: true, subtree: true, characterData: true });
  untrack(follow);
  return () => observer.disconnect();
});

$effect(() => {
  // Small threads are followed above; don't make virtua jump an item index it is
  // still measuring — that can leave only the previous row mounted.
  if (items.length <= 10) return;
  if (items.length && atBottom && !prepping) {
    void tick().then(() => {
      // The user may have scrolled away while this alignment was queued.
      if (!atBottom || prepping) return;
      list?.scrollToIndex(items.length - 1, { align: "end" });
      tailAligned = true;
    });
  }
});
</script>

{#snippet messageRow(item: Msg, i: number)}
  <div class="stream-row">
    {#if legend && item.seq === legendBeforeSeq}<div class="legend mono">{legend}</div>{/if}
    <Message msg={item} streaming={!item.review && isStreaming(item, i)} {live} onShowOutput={onShowOutput}
             onFix={item.seq === fixable ? onFixReview : undefined}
             continued={i > 0 && item.role !== "user" && items[i - 1]?.role !== "user"} />
    {#if isRunning && i === items.length - 1 && item.role === "user"}
      <!-- Sent, and nothing back yet: Aura is already on it -->
      <Message msg={{ seq: -1, role: "assistant", by: "aura", text: "" }} streaming {live} />
    {/if}
  </div>
{/snippet}

<div class="chat">
  <div class="list" bind:this={listBox}>
    {#if items.length && !searchOpen && (hasMore || !(atTop && atBottom))}
      <nav class="chat-nav" aria-label="chat navigation">
        <button class="jump-start" onclick={() => jumpStart()} disabled={jumpingStart} title="Go to the start"
                aria-label="jump to start" aria-busy={jumpingStart}>↑</button>
        <button class="jump-end" onclick={jumpEnd} title="Go to the end" aria-label="jump to end">↓</button>
      </nav>
    {/if}
    {#if searchOpen}
      <div class="chat-search" role="search" aria-label="search chat messages">
        <input class="chat-search-input" bind:this={searchInput} value={searchQuery}
               aria-label="search messages" placeholder="Find in this chat"
               oninput={(e) => { searchQuery = (e.target as HTMLInputElement).value; searchMatchIndex = -1; }}
               onkeydown={searchKeys} />
        <span class="search-count" role="status">{jumpingStart ? "reading older messages…" : `in ${searchMatches.length} message${searchMatches.length === 1 ? "" : "s"}`}</span>
        <button class="search-next" onclick={nextSearchMatch} disabled={!searchMatches.length}
                aria-label="next message match">↓</button>
        <button class="search-close" onclick={closeSearch} aria-label="close message search">×</button>
      </div>
    {/if}
    {#if historyError}<div class="history-error" role="alert">{historyError}</div>{/if}
    {#if items.length <= 20}
      <!-- Small threads don't need virtualization; virtua can retain one stale
      row while a fast step updates its neighbour. Real-world streaming stays
      correct here, long history keeps the indexed viewport below. -->
      <div class="vlist" bind:this={nativeList} onscroll={nativeScroll}>
        {#each items as item, i (item.seq + item.role)}
          {@render messageRow(item, i)}
        {/each}
      </div>
    {:else}
      <VList bind:this={list} data={[...items]} {onscroll} shift={prepping}
             getKey={(message: Msg) => message.seq} class="vlist">
        <!-- Session sequence ids, not array indexes: prepending keeps row identity. -->
        {#snippet children(item: Msg, i: number)}
          {@render messageRow(item, i)}
        {/snippet}
      </VList>
    {/if}
    {#if newCount}
      <button class="new-messages" aria-label={`${newCount} new message${newCount === 1 ? "" : "s"}; jump to latest`}
              onclick={jumpEnd}>↓ {newCount} new message{newCount === 1 ? "" : "s"}</button>
    {/if}
  </div>

  {#if reviewing}
    <div class="checking" role="status">◌ Reviewing the changes <span>— Esc stops it</span></div>
  {:else if looking}
    <div class="checking" role="status">◌ Reviewing the change <span>— you can go on working</span>
      {#if !isRunning}<button class="stoplook" onclick={onStop}>Stop the review</button>{/if}</div>
  {/if}
  {@render tail?.()}

  {#if queued.length}
    <Queue items={queued} kinds={queuedKinds} onTakeBack={onTakeBack} />
  {/if}

  <Box
    placeholder={boxPlaceholder}
    {chatId}
    {assist}
    {mode}
    running={isRunning}
    onSend={(...sent) => { sentHere = true; return onSend(...sent); }}
    onStop={onStop}
    onTakeBack={onTakeBack}
    {returned}
    {onMode}
    {threadGeneration}
    queuedCount={queued.length}
    lastUserText={[...items].reverse().find((item) => item.role === "user")?.text ?? ""} />
</div>

<style>
.chat { display: grid; grid-template-rows: 1fr auto auto; grid-template-columns: minmax(0, 1fr); height: 100%; }
.legend { margin: 4px 24px 0; color: var(--muted); font-size: 11px; }
.list { min-height: 0; position: relative; }
.vlist { height: 100%; overflow: auto; position: relative; } /* relative: hidden labels inside scroll with it */
.new-messages { position: absolute; left: 50%; bottom: 10px; transform: translateX(-50%);
  border: 1px solid var(--accent); border-radius: 999px; background: var(--raised);
  color: var(--accent); padding: 4px 12px; cursor: pointer; font-size: 12px;
  box-shadow: 0 3px 12px var(--bg); z-index: 3; }
.new-messages:hover, .new-messages:focus-visible { color: var(--text); }
:global(::highlight(aura-find)) { background-color: #ffd54a; color: #1a1a1a; }
/* Jump buttons: a small pair in the margin beside the messages, never over them. */
.chat-nav { position: absolute; bottom: 12px; right: 15px; display: flex; flex-direction: column;
  gap: 4px; z-index: 3; }
.chat-nav button { border: 1px solid var(--line-2); border-radius: var(--r-pill);
  background: var(--raised); color: var(--text-2); cursor: pointer; padding: 0;
  width: 25px; height: 25px; font-size: 13px; box-shadow: var(--shadow); }
.chat-nav button:hover, .chat-nav button:focus-visible { color: var(--text);
  border-color: color-mix(in oklch, var(--acc) 45%, transparent); }
.chat-nav button:disabled { cursor: progress; }
.history-error { position: absolute; top: 42px; right: 12px; z-index: 3;
  background: var(--raised); border: 1px solid var(--err); color: var(--err);
  padding: 3px 8px; font-size: 12px; }
.chat-search { position: absolute; top: 7px; left: 12px; right: 12px; z-index: 4;
  display: flex; align-items: center; gap: 8px; background: var(--raised);
  border: 1px solid var(--line-strong); border-radius: 6px; padding: 4px 8px; }
.chat-search-input { flex: 1; min-width: 0; background: var(--bg); color: var(--text);
  border: 1px solid var(--line); border-radius: 4px; padding: 3px 7px; outline: none; }
.chat-search-input:focus { border-color: var(--accent); }
.search-count { color: var(--muted); font-size: 11.5px; white-space: nowrap; }
.chat-search button { color: var(--text-2); cursor: pointer; padding: 2px 5px; }
.checking { padding: 6px 24px; color: var(--accent); font-size: 12.5px; border-top: 1px dashed var(--line); }
.stoplook { background: none; border: none; color: var(--text-2); font: inherit; text-decoration: underline; cursor: pointer; margin-left: 8px; }
.checking span { color: var(--text-2); }
</style>
