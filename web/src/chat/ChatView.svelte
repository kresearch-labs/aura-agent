<!-- ChatView.svelte — the chat body: Stream for the thread, Box for the
composer, request cards when open, RunEnd at the end of a turn. -->

<script module lang="ts">
  let nextOutputId = 0;
</script>

<script lang="ts">
import { fetchApi } from "../lib/api";
import { onMount, tick } from "svelte";
import Stream from "./Stream.svelte";
import Approval from "./cards/Approval.svelte";
import Question from "./cards/Question.svelte";
import Secret from "./cards/Secret.svelte";
import Addon from "./cards/Addon.svelte";
import ErrorFix from "./cards/ErrorFix.svelte";
import type { Msg } from "./Message.svelte";
import type { Live } from "./Working.svelte";
import { stepName, stepOn, type Step as StepT } from "./Step.svelte";
import RunEnd from "./RunEnd.svelte";
import Onboard from "./Onboard.svelte";
import SideAnswer from "./SideAnswer.svelte";
import { ui, persist } from "../lib/state.svelte";
import { joinSteps } from "../lib/stream";
import { nav } from "../lib/router";
import { createChunkBuffer } from "../lib/chunkbuffer";
import { applyCommandResult, commandResultFromWire, reserveCommandResult, type CommandWire } from "../lib/commands";

export type TurnDoneWire = {
  ok?: boolean; stopped?: boolean; error?: string | null;
  tools?: number; steps?: number; secs?: number;
  tokens?: number[]; cost?: number; proof?: unknown; missing?: string[];
  receipt?: string; content?: string; streamed?: boolean;
  plan_ready?: { title: string; steps: number; phases: number } | null; mode?: string;
  plan_done?: { title: string; steps: number; unchecked: string[] } | null;
};

let {
  chatId: chatIdIn,
  onShell = async (c: string) => {},
}: {
  chatId?: string;
  onShell?: (cmd: string) => Promise<void>;
} = $props();

// Parent choice syncs down; local lazy-create only writes `ui.currentChatId`
// (the parent takes the roundtrip back through chatIdIn).
let chatId = $state(chatIdIn ?? "");
let _sawChatIdIn = chatIdIn ?? "";

let msgs = $state<Msg[]>([]);
let historyGeneration = 0;
let historyMore = $state(false);
let historyEarliest: number | null = null;
let historyBranchEpoch: number | null = null;
let olderHistoryInFlight = false;
let olderRequestGeneration = 0;
let threadGeneration = $state(0);
const pendingUserEchoes: string[] = [];

// Live rows need unique view identities even when restored record seqs have gaps.
function nextLocalSeq(): number {
  return msgs.reduce((highest, message) => Math.max(highest, message.seq), 0) + 1;
}
type QueueEntry = { key: number; producerId: string | null; text: string; kind?: string };
let queueEntries = $state<QueueEntry[]>([]);
let queued = $derived(queueEntries.map((entry) => entry.text));
let queueLocalKey = 0;
let queueRevision = 0;
let seenQueueIds = new Set<string>();
let running = $state(false);
let writing = $state<Live["writing"]>();   // the step the model is still writing
let turnSince = $state<number>();
$effect(() => {                            // Not known when this view joined midway
  if (running) turnSince = joinedMidTurn ? undefined : Date.now();
  else writing = undefined;
});
let checking = $state(false);              // the answer is written; the final check reads it again
const live: Live = $derived({ since: turnSince, writing, checking, waiting: requests.length > 0,
  stopping: ui.currentChatId === chatId && Boolean(ui.activity.stopping) });
let runRevision = 0;          // moves on every start/end seen here; an older read never overrides it
let joinedMidTurn = false;    // opened while Aura was writing: the start of its answer was missed
let assist = $state("L2");
let mode = $state("act");
type OpenRequest = { id: string; chat: string; kind: string; hash: string; payload: Record<string, unknown> };
type ChatRequest = Omit<OpenRequest, "chat">;
type RequestMutation = { revision: number; chat: string; id: string; open?: ChatRequest };
let requests = $state<ChatRequest[]>([]);
let requestGeneration = 0;
let requestRevision = 0;
let requestMutations: RequestMutation[] = [];
let looking = $state(false);       // the automatic review works beside the chat
let notices = $state<{ id: string; text: string; habit?: string }[]>([]);
let lastRunEnd = $state<TurnDoneWire | null>(null);
let planHidden = $state<TurnDoneWire | null>(null);
let planFault = $state("");
async function planCommand(line: string) {
  planFault = "";
  try {
    const r = await fetchApi(`/api/v1/chats/${chatId}/command`, {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ line }) });
    if (!r.ok) throw new Error();
  } catch { planFault = "That didn't work. Try again."; }
}
let outputTab = $state<{ title: string; text: string } | null>(null);
const outputIdPrefix = `step-output-${++nextOutputId}`;
let outputCloseButton = $state<HTMLButtonElement>();
let outputReturnFocus: HTMLElement | null = null;
const emptyText = "What do you need? Sending starts a new chat.";

// Text written after a tool step starts a new paragraph; without this the
// pieces of one reply run together ("…run the tests.Both files are written").
let breakBeforeNextText = false;
// How much of the reply now being written is on screen: when the connection to
// the model drops, the reply starts over and exactly that much goes.
let written = { content: 0, reasoning: 0 };

function dropCutOffReply(sent: { content?: number; reasoning?: number }) {
  const last = msgs[msgs.length - 1];
  const text = Math.min(sent.content ?? 0, written.content);
  const thought = Math.min(sent.reasoning ?? 0, written.reasoning);
  written = { content: 0, reasoning: 0 };
  if (!last || last.role !== "assistant" || last.plain || last.review || !(text || thought)) return;
  if (text) last.text = last.text.slice(0, -text);
  if (thought && last.reasoning) last.reasoning = last.reasoning.slice(0, -thought);
  msgs = [...msgs];
}

function appendContent(chunk: string) {
  written.content += chunk.length;
  const last = msgs[msgs.length - 1];
  if (last && last.role === "assistant" && !last.plain && !last.review) {   // a command's reply stays its own
    if (breakBeforeNextText && last.text && !/\s$/.test(last.text) && !/^\s/.test(chunk)) {
      chunk = "\n\n" + chunk;
    }
    breakBeforeNextText = false;
    last.text = last.text + chunk;
    msgs = [...msgs];
  } else {
    msgs = [...msgs, { seq: nextLocalSeq(), role: "assistant", by: "aura", text: chunk, ts: Date.now() / 1000 }];
  }
}

function appendReasoning(chunk: string) {
  if (!chunk) return;
  written.reasoning += chunk.length;
  const last = msgs[msgs.length - 1];
  if (last && last.role === "assistant" && !last.plain && !last.review) {   // a command's reply stays its own
    last.reasoningStartedAt ??= Date.now();
    last.reasoning = (last.reasoning ?? "") + chunk;
    msgs = [...msgs];
  } else {
    msgs = [...msgs, {
      seq: nextLocalSeq(), role: "assistant", by: "aura", text: "",
      reasoning: chunk, reasoningStartedAt: Date.now(), ts: Date.now() / 1000,
    }];
  }
}

/** The model stopped thinking for now: words, a step or the end came. Only the
 *  thinking is counted, never the steps in between. */
function finishReasoning() {
  const message = [...msgs].reverse().find((candidate) => candidate.reasoningStartedAt != null);
  if (!message) return;
  message.reasoningSecs = (message.reasoningSecs ?? 0)
    + Math.max(0, (Date.now() - message.reasoningStartedAt!) / 1000);
  message.reasoningStartedAt = undefined;
  msgs = [...msgs];
}

function showOutput(step: StepT) {
  if (!step.output) return;
  outputReturnFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  outputTab = { title: `${stepOn(step) || stepName(step)} output`, text: step.output };
  void tick().then(() => outputCloseButton?.focus());
}
async function closeOutput() {
  outputTab = null;
  await tick();
  outputReturnFocus?.focus();
  outputReturnFocus = null;
}

function smallDiff(verb: string, result: unknown, path: string): StepT["short_diff"] | undefined {
  if (!/(?:^|_)(?:edit|write)(?:_|$)/.test(verb) && !["edit", "write", "edit_file", "write_file"].includes(verb)) return;
  let candidate = result;
  if (typeof result === "string" && result.trimStart().startsWith("{")) {
    try { candidate = JSON.parse(result); } catch { candidate = result; }
  }
  if (candidate && typeof candidate === "object" && "short_diff" in candidate) {
    candidate = (candidate as { short_diff?: unknown }).short_diff;
  }
  let lines: string[] = [];
  let added = 0, removed = 0, diffPath = path;
  if (candidate && typeof candidate === "object") {
    const data = candidate as { lines?: unknown; diff?: unknown; added?: unknown; removed?: unknown; path?: unknown };
    const rawLines = Array.isArray(data.lines) ? data.lines
      : typeof data.diff === "string" ? data.diff.split("\n")
      : Array.isArray(data.diff) ? data.diff : [];
    lines = rawLines.filter((line): line is string => typeof line === "string");
    added = typeof data.added === "number" ? data.added : lines.filter((line) => line.startsWith("+") && !line.startsWith("+++")).length;
    removed = typeof data.removed === "number" ? data.removed : lines.filter((line) => line.startsWith("-") && !line.startsWith("---")).length;
    if (typeof data.path === "string") diffPath = data.path;
  } else if (typeof candidate === "string" && /^(?:diff --git|---\s|\+\+\+\s|@@)/m.test(candidate)) {
    lines = candidate.split("\n").filter((line) => /^(?:diff --git|index\s|---|\+\+\+|@@|[-+ ])/.test(line));
    added = lines.filter((line) => line.startsWith("+") && !line.startsWith("+++")).length;
    removed = lines.filter((line) => line.startsWith("-") && !line.startsWith("---")).length;
  }
  if (!lines.length) return;
  return { added, removed, path: diffPath, lines: lines.slice(0, 12) };
}

let lastErrorCard = $state<{ what: string; why: string; fix: { action: string }; fix_line: string } | null>(null);
let returned = $state<{ text: string } | null>(null);

function resetThread() {
  ++threadGeneration;
  ++requestGeneration;
  ++olderRequestGeneration;
  olderHistoryInFlight = false;
  historyMore = false;
  historyEarliest = null;
  historyBranchEpoch = null;
  requestMutations = [];
  chunkBuffer.cancel();
  msgs = [];
  queueEntries = [];
  seenQueueIds = new Set<string>();
  queueRevision++;
  ++runRevision;
  joinedMidTurn = false;
  running = false;
  assist = "L2";
  mode = "act";
  requests = [];
  notices = [];
  looking = false;
  lastRunEnd = null;
  outputTab = null;
  lastErrorCard = null;
  awayLine = "";
  side = null;
  pendingUserEchoes.length = 0;
}

// ChatView is reused as the shell changes chats; reload the new runtime and
// clear the old thread instead of merely changing the POST destination.
$effect(() => {
  const next = chatIdIn ?? "";
  if (next === _sawChatIdIn) return;
  _sawChatIdIn = next;
  if (next === chatId) return;
  chatId = next;
  resetThread();
  if (next) void loadHistory();
});

async function showErrorCard(err: string) {
  const id = chatId;
  const generation = threadGeneration;
  const r = await fetchApi(`/api/v1/errors/card?exc=${encodeURIComponent(err)}`,
                        { headers: { "X-Aura-App": "1" } });
  if (!r.ok) return;
  const card = await r.json();
  if (id === chatId && generation === threadGeneration) lastErrorCard = card;
}

// per-frame batching: content chunks buffer and flush once per
// animation frame (fallback timer when frames stop — hidden tab). Joined
// appends keep the per-block markdown cache behavior identical.
let bufferedGeneration = 0;
const chunkBuffer = createChunkBuffer((chunk) => {
  if (bufferedGeneration === threadGeneration) appendContent(chunk);
});

function applyChunk(d: Record<string, unknown>) {
  const chunk = typeof d.data === "string" ? d.data : (d.text as string | undefined);
  if (typeof chunk === "string" && chunk) {
    finishReasoning();
    bufferedGeneration = threadGeneration;
    chunkBuffer.push(chunk);
  }
}

async function sendWithId(text: string, id: string, attachmentIds: string[] = [], generation = threadGeneration,
                          files: Msg["attachments"] = []) {
  const showHere = id === chatId && generation === threadGeneration;
  const optimisticSeq = nextLocalSeq();
  const optimisticMark = Symbol("optimistic-send");
  if (showHere) {
    pendingUserEchoes.push(text);
    ++runRevision;
    msgs = [...msgs, { seq: optimisticSeq, role: "user", by: "user", text, ts: Date.now() / 1000,
      ...(files.length ? { attachments: files } : {}),
      [optimisticMark]: true }];
    running = true;
  }
  const commandLine = text.trim();
  const reservation = commandLine.startsWith("/") && !commandLine.startsWith("//")
    ? reserveCommandResult(commandLine, id) : null;
  try {
    const resp = await fetchApi(`/api/v1/chats/${id}/messages`, {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ text, ...(attachmentIds.length ? { attachments: attachmentIds } : {}) }),
    });
    if (!resp.ok) throw new Error(`couldn't send the message (HTTP ${resp.status})`);
    const raw = await resp.json() as Record<string, unknown> | null;
    if (raw?.ok === false) {
      throw new Error(typeof raw.reason === "string" ? raw.reason : "Aura didn't take this message");
    }
    // Another window started a task first: this one waits in the list instead,
    // unless it already ran
    if (raw?.queued === true && !Array.isArray(raw.lines) && showHere
        && id === chatId && generation === threadGeneration) {
      const echo = pendingUserEchoes.indexOf(text);
      if (echo !== -1) {
        pendingUserEchoes.splice(echo, 1);
        msgs = msgs.filter((message) => !(optimisticMark in message));
      }
    }
    // Runtime command replies use this same endpoint as ordinary turn
    // acknowledgements. Consume their lines and finish local optimistic state.
    if (raw && Array.isArray(raw.lines)) {
      let command = commandResultFromWire(commandLine, id, resp.status, raw as CommandWire);
      const deferred = reservation?.consume(raw as CommandWire);
      if (deferred) command = await deferred;
      const finished = !command.task
        && showHere && id === chatId && generation === threadGeneration;
      if (finished) {
        const resultText = command.lines.map((line) => line.text).join("\n");
        // The command stays above its own answer
        if (!resultText) msgs = msgs.filter((message) => !(optimisticMark in message));
        const echo = pendingUserEchoes.indexOf(text);
        if (echo !== -1) pendingUserEchoes.splice(echo, 1);
        running = false;
        if (resultText) {
          msgs = [...msgs, { seq: nextLocalSeq(), role: "assistant", by: "aura",
                               text: resultText, plain: true, ts: Date.now() / 1000 }];
        }
      }
      if (showHere && id === chatId) void refreshMode(id, generation);
      const note = await applyCommandResult(command);
      const destination = command.switchChatId;
      if (note && destination) {
        if (destination === chatId && ui.currentChatId === destination) {
          // Box intentionally restores errors only into the origin generation.
          // A destination switch advances it, so keep this note with the actual
          // destination's thread instead of leaking it into another composer.
          const notification = { id: `command-${Date.now()}-${Math.random()}`, text: note };
          notices = [...notices, notification];
          setTimeout(() => {
            notices = notices.filter((current) => current.id !== notification.id);
          }, 8000);
        }
      } else if (note && showHere && id === chatId
                 && generation === threadGeneration && ui.currentChatId === id) {
        throw new Error(note);
      }
    }
  } catch (error) {
    reservation?.finish();
    if (showHere && id === chatId && generation === threadGeneration) {
      msgs = msgs.filter((message) => !(optimisticMark in message));
      const echo = pendingUserEchoes.indexOf(text);
      if (echo !== -1) pendingUserEchoes.splice(echo, 1);
      running = false;
    }
    throw error;
  }
}

async function undoHabit(id: string, habit: string) {
  let text = "Aura isn't answering, so it's still noted. Open Persona to drop it.";
  try {
    const r = await fetchApi("/api/v1/persona/forget", { method: "POST",
      headers: { "X-Aura-App": "1", "Content-Type": "application/json" }, body: JSON.stringify({ id: habit }) });
    const d = await r.json();
    text = d.ok ? "Undone. Aura won't use it." : "It isn't there any more.";
  } catch { /* said above */ }
  notices = notices.map((n) => n.id === id ? { id, text } : n);
}
function notice(text: string) {
  const id = `n${Date.now()}${Math.random()}`;
  notices = [...notices, { id, text }];
  setTimeout(() => { notices = notices.filter((n) => n.id !== id); }, 8000);
}

// A command typed while Aura works, as in the terminal: /status and its like
// answer now, the rest runs when the task ends. Never a message to the model.
async function commandWhileWorking(line: string, id: string, generation: number) {
  const reservation = reserveCommandResult(line, id);
  const show = async (command: Awaited<typeof reservation.promise>) => {
    if (id !== chatId || generation !== threadGeneration) return;
    const text = command.lines.map((l) => l.text).join("\n");
    if (text) {
      const seq = nextLocalSeq(), ts = Date.now() / 1000;
      msgs = [...msgs, { seq, role: "user", by: "user", text: line, ts },
        { seq: seq + 1, role: "assistant", by: "aura", text, plain: true, ts }];
    }
    void refreshMode(id, generation);
    const said = await applyCommandResult(command);
    if (said) notice(said);
  };
  try {
    const r = await fetchApi(`/api/v1/chats/${id}/messages`, {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ text: line }) });
    if (!r.ok) throw new Error(`couldn't run ${line} (HTTP ${r.status})`);
    const raw = await r.json() as CommandWire;
    const later = reservation.consume(raw);
    if (later) void later.then(show);           // The box stays free meanwhile
    else await show(commandResultFromWire(line, id, r.status, raw));
  } catch (error) {
    reservation.finish();
    throw error;
  }
}

async function refreshMode(id: string, generation: number) {
  try {
    const r = await fetchApi(`/api/v1/chats/${id}/settings`, { headers: { "X-Aura-App": "1" } });
    if (!r.ok) return;
    const now = await r.json() as { assist?: string; mode?: string };
    if (id !== chatId || generation !== threadGeneration) return;
    if (now.assist) assist = now.assist;
    if (now.mode) mode = now.mode;
    ui.panelGen++;                          // /think and /model show at the box too
  } catch { /* the label is read again when the chat opens */ }
}

// What was picked under the box before the chat existed
async function applyPicks(id: string) {
  const { model, ...set } = ui.newChatPicks;
  const post = async (url: string, body: unknown) => {
    const r = await fetchApi(url, { method: "POST",
      headers: { "X-Aura-App": "1", "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const said = await r.json().catch(() => null) as { ok?: boolean; error?: string } | null;
    if (!r.ok || said?.ok === false) throw new Error(said?.error || "the choices under the box were not taken");
  };
  if (model) await post("/api/v1/models/use", { id: model.setup, model: model.model, scope: "chat", chat_id: id });
  if (Object.keys(set).length) await post(`/api/v1/chats/${id}/settings`, { set, permanent: false });
  ui.newChatPicks = {};
}

async function ensureChatId(generation = threadGeneration): Promise<string> {
  if (chatId) return chatId;
  const originChat = chatId;
  const originUiChat = ui.currentChatId;
  const originHash = window.location.hash;
  const cr = await fetchApi(`/api/v1/chats`, {
    method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
    body: JSON.stringify({ task: "" }) });
  if (!cr.ok) throw new Error(`couldn't create the chat (HTTP ${cr.status})`);
  const made = await cr.json() as { id: string };
  await applyPicks(made.id);
  // The newly created session remains a valid background destination even if
  // the user selected another chat while its creation was in flight.
  if (generation === threadGeneration && chatId === originChat && ui.currentChatId === originUiChat
      && window.location.hash === originHash) {
    chatId = made.id;
    _sawChatIdIn = made.id;
    ui.currentChatId = made.id;
    persist();
    nav("chats", made.id);
  }
  return made.id;
}

async function uploadAttachment(file: { name: string; blob: Blob }, id: string): Promise<string> {
  const buf = await file.blob.arrayBuffer();
  const bytes = new Uint8Array(buf);
  let binary = "";
  for (let i = 0; i < bytes.length; i += 32768)
    binary += String.fromCharCode(...bytes.subarray(i, i + 32768));
  const r = await fetchApi(`/api/v1/chats/${id}/attachments`, {
    method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
    body: JSON.stringify({ name: file.name, b64: btoa(binary) }) });
  if (!r.ok) throw new Error(`couldn't attach ${file.name} (HTTP ${r.status})`);
  return (await r.json()).id as string;
}

// /btw: a question beside the work. Its answer shows on a card, not in the chat.
let side = $state<{ question: string; answer?: string; error?: string; started: number } | null>(null);
async function askSide(line: string) {
  if (!chatId) throw new Error("/btw asks about this chat — send a first message before it");
  const question = line.replace(/^\/btw\s+/i, "").trim();
  const r = await fetchApi(`/api/v1/chats/${chatId}/messages`, {
    method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
    body: JSON.stringify({ text: `/btw ${question}` }) });
  if (!r.ok) throw new Error(`couldn't ask (HTTP ${r.status})`);
  side = question.toLowerCase() === "stop" ? null : { question, started: Date.now() };
}
function closeSide() {
  if (side && !side.answer && !side.error) void askSide("/btw stop").catch(() => {});
  side = null;
}

async function onSend(text: string, atts?: { name: string; blob?: Blob }[]) {
  const generation = threadGeneration;
  if (/^\s*\/btw\s+\S/i.test(text)) return askSide(text.trim());
  if (running) {
    if (atts?.length) throw new Error("attachments go with your next turn — send them when Aura finishes this one");
    if (!chatId) return;
    const id = chatId;
    const typed = text.trim();
    if (typed.startsWith("/") && !typed.startsWith("//")) return commandWhileWorking(typed, id, generation);
    if (typed.startsWith("!") && typed.length > 1)
      throw new Error("wait for this task to end, or stop it, then run your command");
    // The producer publishes the identified queue row before acknowledging
    // this request. The event is the sole local mirror update, so an early SSE
    // frame cannot race this acknowledgement into a duplicate row.
    const r = await fetchApi(`/api/v1/chats/${id}/steer`, {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ text }) });
    if (!r.ok) throw new Error(`couldn't steer this turn (HTTP ${r.status})`);
    return;
  }
  // "!" and "/" ride the SAME post — the engine's send() owns both faces
  // (terminal parity: rt.send handles /commands and !shell itself).
  const id = await ensureChatId(generation);
  if (atts?.length) {
    const ids = [];
    for (const a of atts) {
      if (!a.blob) continue;
      ids.push(await uploadAttachment({ name: a.name, blob: a.blob }, id));
    }
    await sendWithId(text, id, ids, generation,
                     atts.map((a) => ({ name: a.name, chip: a.name, note: "" })));
    return;
  }
  await sendWithId(text, id, [], generation);
}

async function takeBack(): Promise<string | null> {
  // ↑/click pulls a queued line back into the box (the route pops the
  // engine's own queue; the local mirror drops its copy)
  const id = chatId;
  const generation = threadGeneration;
  const target = queueEntries.at(-1);
  const revision = queueRevision;
  if (!id) return null;
  const r = await fetchApi(`/api/v1/chats/${id}/take-back`, {
    method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" }, body: "{}" });
  if (!r.ok) return null;
  const t = (await r.json()).text as string | null;
  if (id !== chatId || generation !== threadGeneration) return null;
  if (t) {
    returned = { text: t };
    // Normally the take_back event has already removed its producer-identified
    // row. If the HTTP body wins delivery, remove only the uncontended LIFO row
    // captured above — never every row sharing the returned text.
    if (target && revision === queueRevision && queueEntries.at(-1)?.key === target.key) {
      queueEntries = queueEntries.slice(0, -1);
      queueRevision++;
    }
  }
  return t;
}

async function onStop() {
  if (chatId) {
    await fetchApi(`/api/v1/chats/${chatId}/stop`, {
      method: "POST", headers: { "X-Aura-App": "1" },
    });
  }
}

async function retryTurn() {
  const id = chatId;
  const generation = threadGeneration;
  if (!id) return;
  const r = await fetchApi(`/api/v1/chats/${id}/retry`, {
    method: "POST", headers: { "X-Aura-App": "1" }, body: "{}",
  });
  if (id !== chatId || generation !== threadGeneration) return;
  if (r.ok) {
    running = true;
    lastErrorCard = null;
    return;
  }
  const why = await r.json().catch(() => ({})) as { error?: string };
  if (lastErrorCard && id === chatId) lastErrorCard = { ...lastErrorCard, why: why.error || "It couldn't start again." };
}

function doFix() {
  const action = lastErrorCard?.fix.action;
  lastErrorCard = null;
  ui.workTab = "";
  if (action === "open-models") location.hash = "#/help";
  else location.hash = "#/safety";
}

async function loadOpenRequests(requestedChat = chatId) {
  const generation = ++requestGeneration;
  const startRevision = requestRevision;
  // Only the newest snapshot may write. Older event records belong to the now
  // superseded fetches; live events stay in their component state until the
  // authoritative list returns.
  requestMutations = [];
  if (!requestedChat) { requests = []; return; }
  try {
    const r = await fetchApi("/api/v1/requests", {
      cache: "no-store", headers: { "X-Aura-App": "1" },
    });
    if (!r.ok) return;
    const data = await r.json() as { open?: OpenRequest[] };
    if (generation !== requestGeneration || requestedChat !== chatId) return;
    const restored = new Map<string, ChatRequest>();
    for (const request of data.open ?? []) {
      if (request.chat !== requestedChat) continue;
      const { id, kind, hash, payload } = request;
      restored.set(id, { id, kind, hash, payload });
    }
    // Replay only changes observed after this fetch began. This preserves an
    // event omitted by the older snapshot and prevents a late close from being
    // undone by it. Map upserts also collapse repeated request_open frames.
    for (const mutation of requestMutations) {
      if (mutation.revision <= startRevision || mutation.chat !== requestedChat) continue;
      if (mutation.open) restored.set(mutation.id, mutation.open);
      else restored.delete(mutation.id);
    }
    requests = [...restored.values()];
    requestMutations = [];
  } catch { /* the existing live stream or next reconnect will retry */ }
}

type HistoryReply = {
  messages?: Msg[];
  more?: boolean;
  earliest?: number | null;
  last_run?: TurnDoneWire | null;
  live?: { running?: boolean; reviewing?: boolean; stopping?: boolean; queue?: { queue_id?: string; kind?: string; text?: string; full_text?: string }[] } | null;
  meta?: { title?: string; copy?: string; note?: string; branch_epoch?: number; settings?: { assist?: string; mode?: string } };
};

function historyCursor(data: HistoryReply, messages: Msg[], fallback: number | null = null): number | null {
  const cursor = Number(data.earliest);
  if (Number.isFinite(cursor) && cursor > 0) return cursor;
  return messages.length ? Math.min(...messages.map((message) => message.seq)) : fallback;
}

function historicalMessages(messages: Msg[], preserveSteps: boolean): Msg[] {
  const existingBySeq = new Map(msgs.map((message) => [message.seq, message]));
  return messages.map((message) => {
    const previous = existingBySeq.get(message.seq);
    const previousSteps = preserveSteps ? previous?.steps : undefined;
    return {
      seq: message.seq, role: message.role, by: message.by,
      text: message.text, ts: message.ts,
      ...(message.plain ? { plain: true } : {}),
      ...(message.review ? { review: message.review } : {}),
      ...(Array.isArray(message.attachments) ? { attachments: message.attachments } : {}),
      ...(typeof message.reasoning === "string" ? { reasoning: message.reasoning } : {}),
      ...(typeof message.reasoningStartedAt === "number" ? { reasoningStartedAt: message.reasoningStartedAt }
        : typeof previous?.reasoningStartedAt === "number" ? { reasoningStartedAt: previous.reasoningStartedAt } : {}),
      ...(typeof message.reasoningSecs === "number" ? { reasoningSecs: message.reasoningSecs }
        : typeof previous?.reasoningSecs === "number" ? { reasoningSecs: previous.reasoningSecs } : {}),
      ...(Array.isArray(message.steps) ? { steps: message.steps }
        : previousSteps ? { steps: previousSteps } : {}),
    };
  });
}

async function loadOlderHistory() {
  const requestedChat = chatId;
  const before = historyEarliest;
  if (olderHistoryInFlight || !historyMore || !requestedChat || before === null) return;
  olderHistoryInFlight = true;
  const request = ++olderRequestGeneration;
  const generation = historyGeneration;
  const expectedEpoch = historyBranchEpoch ?? 0;
  try {
    const r = await fetchApi(`/api/v1/chats/${requestedChat}?before=${before}&limit=300`, {
      headers: { "X-Aura-App": "1" },
    });
    if (r.status !== 200) return;
    const data = await r.json() as HistoryReply;
    if (generation !== historyGeneration || request !== olderRequestGeneration
        || requestedChat !== chatId || (data.meta?.branch_epoch ?? 0) !== expectedEpoch) return;
    const older = historicalMessages((data.messages ?? []) as Msg[], true);
    // Current rows win overlaps: a local live update cannot be replaced by an
    // older read, while duplicate records on a page boundary collapse by seq.
    const bySeq = new Map<number, Msg>();
    for (const message of [...older, ...msgs]) bySeq.set(message.seq, message);
    msgs = [...bySeq.values()].sort((a, b) => a.seq - b.seq);
    historyMore = Boolean(data.more);
    historyEarliest = historyCursor(data, older, historyEarliest);
  } catch { /* the next top-scroll can retry the same cursor */ }
  finally {
    if (request === olderRequestGeneration) olderHistoryInFlight = false;
  }
}

const rows = $derived(joinSteps(msgs));

async function loadHistory() {
  const generation = ++historyGeneration;
  const requestedChat = chatId;
  void loadOpenRequests(requestedChat);
  const baseline = msgs.map((message) => ({ seq: message.seq, snapshot: JSON.stringify(message) }));
  if (!requestedChat) { msgs = []; lastRunEnd = null; requests = []; return; }
  const runAtStart = runRevision, queueAtStart = queueRevision;
  const r = await fetchApi(`/api/v1/chats/${requestedChat}?before=&limit=300`, {
    headers: { "X-Aura-App": "1" },
  });
  if (generation === historyGeneration && requestedChat === chatId) inTrash = r.status === 410;
  if (r.status === 200) {
    const data = await r.json() as HistoryReply;
    if (generation !== historyGeneration || requestedChat !== chatId) return;
    const responseEpoch = data.meta?.branch_epoch ?? 0;
    const branchChanged = historyBranchEpoch !== null && responseEpoch !== historyBranchEpoch;
    if (branchChanged) ++historyGeneration; // invalidate older reads from the abandoned branch
    const messages = (data.messages ?? []) as Msg[];
    const historical = historicalMessages(messages, !branchChanged);
    const bySeq = new Map<number, Msg>();
    if (!branchChanged && historical.length) {
      const first = historical[0].seq;
      for (const message of msgs) if (message.seq < first) bySeq.set(message.seq, message);
    }
    for (const message of historical) bySeq.set(message.seq, message);
    const beforeBySeq = new Map(baseline.map((message) => [message.seq, message.snapshot]));
    const liveChanged = msgs.length !== baseline.length
      || msgs.some((message) => beforeBySeq.get(message.seq) !== JSON.stringify(message));
    let nextSeq = historical.reduce((highest, message) => Math.max(highest, message.seq), 0);
    if (liveChanged && !branchChanged) {
      for (const live of msgs) {
        const before = beforeBySeq.get(live.seq);
        if (before === JSON.stringify(live)) continue;
        let seq = live.seq;
        const occupying = bySeq.get(seq);
        if (before === undefined && occupying
            && (occupying.role !== live.role || occupying.by !== live.by || occupying.text !== live.text)) {
          seq = ++nextSeq;
        }
        nextSeq = Math.max(nextSeq, seq);
        bySeq.set(seq, { ...live, seq });
      }
    }
    msgs = [...bySeq.values()].sort((a, b) => a.seq - b.seq);
    historyMore = Boolean(data.more);
    historyEarliest = historyCursor(data, historical);
    historyBranchEpoch = responseEpoch;
    const restoredAssist = data.meta?.settings?.assist;
    if (restoredAssist && ["L1", "L2", "L3"].includes(restoredAssist)) assist = restoredAssist;
    const restoredMode = data.meta?.settings?.mode;
    if (restoredMode && ["act", "plan", "discuss"].includes(restoredMode)) mode = restoredMode;
    if (data.live) {
      if (runAtStart === runRevision) {
        running = Boolean(data.live.running);
        looking = Boolean(data.live.reviewing);
        joinedMidTurn = running;
        if (ui.currentChatId === requestedChat) ui.activity = { ...ui.activity, working: running,
          stopping: running && Boolean(data.live.stopping) };
        lastRunEnd = running ? null : data.last_run ?? lastRunEnd;
      }
      if (queueAtStart === queueRevision && data.live.queue) {
        queueEntries = data.live.queue.map((entry) => ({ key: ++queueLocalKey,
          producerId: entry.queue_id || null, kind: entry.kind, text: entry.full_text ?? entry.text ?? "" }));
        for (const entry of queueEntries) if (entry.producerId) seenQueueIds.add(entry.producerId);
      }
    } else {
      if (!liveChanged && msgs.length && msgs[msgs.length - 1].role === "assistant") running = false;
      if (runAtStart === runRevision && data.last_run) lastRunEnd = data.last_run;
    }
    // 5.10.1 legend — explained once per chat, before the first note row
    if (msgs.some((m) => m.by === "aura" && m.role === "user")
        && !sessionStorage.getItem(`okc.legend.${chatId}`)) {
      sessionStorage.setItem(`okc.legend.${chatId}`, "1");
      legend = "rows marked “note” carry your exact words back to Aura — everything else is Aura's own phrasing";
    } else if (!msgs.some((m) => m.by === "aura")) legend = "";
    if (data.meta?.title && ui.currentChatId === requestedChat && !ui.currentChatTitle) ui.currentChatTitle = data.meta.title;
    if (ui.currentChatId === requestedChat) ui.currentChatCopy = data.meta?.copy ?? "";
    if (data.meta?.note) {
      const id = `note${Date.now()}`;
      notices = [...notices, { id, text: data.meta.note }];
      setTimeout(() => (notices = notices.filter((n) => n.id !== id)), 10_000);
    }
    // 5.9.3 away line — a real gap since the last message
    const last = msgs[msgs.length - 1];
    if (last && last.ts !== undefined && Date.now() / 1000 - last.ts > 4 * 3600) {
      const hrs = Math.round((Date.now() / 1000 - last.ts) / 3600);
      awayLine = `away — ${hrs} h since the last message`;
    } else awayLine = "";
  }
}

let awayLine = $state("");
let inTrash = $state(false), trashFault = $state("");
async function takeFromTrash() {
  const r = await fetchApi(`/api/v1/chats/${chatId}/restore`, { method: "POST", body: "{}",
    headers: { "X-Aura-App": "1", "Content-Type": "application/json" } }).catch(() => null);
  trashFault = r?.ok ? "" : "It could not be restored. Try again";
  if (!r?.ok) return;
  ui.chatsGen++;
  await loadHistory();
}
let legend = $state("");

function setStopping(on: boolean) {
  if (ui.currentChatId === chatId) ui.activity = { ...ui.activity, stopping: on };
}

function applySteerEvent(d: Record<string, unknown>) {
  queueRevision++;
  // Aura has read these now: they join the chat ("later" ones run as their own task)
  chunkBuffer.flush();
  finishReasoning();
  for (const item of Array.isArray(d.items) ? d.items as { kind?: string; text?: string }[] : []) {
    if (item?.kind === "later" || typeof item?.text !== "string") continue;
    msgs = [...msgs, { seq: nextLocalSeq(), role: "user", by: "user", text: item.text, ts: Date.now() / 1000 }];
  }
  const ids = Array.isArray(d.queue_ids)
    ? d.queue_ids.filter((id): id is string => typeof id === "string" && id.length > 0) : [];
  if (ids.length) {
    const consumed = new Set(ids);
    queueEntries = queueEntries.filter((entry) => !entry.producerId || !consumed.has(entry.producerId));
    return;
  }
  // Legacy aggregate frames have no identity. The engine drains the oldest N
  // steer rows as one batch, so mirror that positionally rather than dropping
  // just one or matching repeated/truncated text. A "later" one keeps waiting.
  const read = Array.isArray(d.items)
    ? (d.items as { kind?: string }[]).filter((item) => item?.kind !== "later").length : 0;
  if (read) queueEntries = queueEntries.slice(read);
}

function applyQueueEvent(d: Record<string, unknown>) {
  queueRevision++;
  const kind = typeof d.kind === "string" ? d.kind : "steer";
  const text = typeof d.full_text === "string" ? d.full_text
    : typeof d.text === "string" ? d.text : "";
  const producerId = typeof d.queue_id === "string" && d.queue_id ? d.queue_id : null;
  if (kind === "next") {
    if (producerId) {
      queueEntries = queueEntries.filter((entry) => entry.producerId !== producerId);
    } else if (queueEntries.length) queueEntries = queueEntries.slice(1);
    return;
  }
  if (kind === "returned") {        // stopped: what was waiting goes back into the box, not sent
    queueEntries = [];
    if (text) returned = { text };
    return;
  }
  if (kind === "take_back") {
    if (producerId) {
      queueEntries = queueEntries.filter((entry) => entry.producerId !== producerId);
    } else if (queueEntries.length) queueEntries = queueEntries.slice(0, -1);
    return;
  }
  if (!text) return;
  if (kind === "command") { notice(text); return; }   // "/x runs when this task ends"
  if (producerId) {
    if (seenQueueIds.has(producerId)) return;
    seenQueueIds.add(producerId);
  }
  // The local key is presentation-only; producerId is the stable queue item
  // identity. Legacy frames remain distinct submissions by input order.
  queueEntries = [...queueEntries, { key: ++queueLocalKey, producerId, text, kind }];
}

// Changed in the right panel: the menu at the box says the same
$effect(() => {
  const now = ui.chatSettings as { id?: string; assist?: string; mode?: string };
  if (!chatId || now.id !== chatId) return;
  if (now.assist) assist = now.assist;
  if (now.mode) mode = now.mode;
});

function streamJoin(): () => void {
  const src = new EventSource("/api/v1/events");
  const onEv = (kind: string) => (ev: MessageEvent) => {
    console.log("SSE", kind, String(ev.data ?? "").slice(0, 90));
    let d: Record<string, unknown> = {};
    try { d = ev.data ? JSON.parse(ev.data) : {}; } catch { return; }
    const m = d as { chat?: string; data?: unknown };
    // A tagged event belongs to its chat even when this view has no chat selected.
    if (m.chat && m.chat !== chatId) return;
    if (["content", "reasoning", "tool_start", "turn_start", "turn_done"].includes(kind)) { writing = undefined; checking = false; }
    switch (kind) {
      case "content": applyChunk(d); break;
      case "restart":
        chunkBuffer.flush();
        finishReasoning();
        writing = undefined;
        dropCutOffReply((d.data ?? d) as { content?: number; reasoning?: number });
        break;
      case "tool_writing": {
        const w = (d.data ?? d) as { words?: string; tail?: string[] };
        if (!w.words) break;
        finishReasoning();
        const words = w.words[0].toUpperCase() + w.words.slice(1);
        writing = { words, tail: Array.isArray(w.tail) ? w.tail : [], since: writing?.since ?? Date.now() };
        break;
      }
      case "step_progress": {
        const step = msgs.at(-1)?.steps?.filter((s) => s.status === "running").at(-1);
        const said = String((d as { text?: string }).text ?? "");
        // A command's line reads "$ npm test  ▸ 12 passed": the step already names the command
        if (step) { step.progress = said.startsWith("$ ") ? said.split("  ▸ ")[1] ?? "" : said; msgs = [...msgs]; }
        break;
      }
      case "reasoning": {
        const chunk = typeof d.data === "string" ? d.data : d.text;
        if (typeof chunk === "string") appendReasoning(chunk);
        break;
      }
      case "user_message": {
        const { text: t, attachments } = d as { text?: string; attachments?: Msg["attachments"] };
        if (typeof t !== "string") break;
        // the server sends the text trimmed
        const echoed = pendingUserEchoes.findIndex((sent) => sent === t || sent.trim() === t.trim());
        if (echoed !== -1) {
          pendingUserEchoes.splice(echoed, 1);
          break;
        }
        msgs = [...msgs, { seq: nextLocalSeq(), role: "user", by: "user", text: t, ts: Date.now() / 1000,
          ...(attachments?.length ? { attachments } : {}) }];
        break;
      }
      case "answer_checked": {        // The answer is on screen already: a corrected one takes its place
        checking = false;
        const c = (d.data ?? d) as { changed?: boolean; text?: string; shown?: number };
        if (!c.changed || !c.text) break;
        chunkBuffer.flush();
        dropCutOffReply({ content: c.shown });
        appendContent(c.text);
        msgs[msgs.length - 1].corrected = true;
        msgs = [...msgs];
        break;
      }
      case "turn_start":
        ++runRevision;
        running = true; breakBeforeNextText = false; written = { content: 0, reasoning: 0 }; setStopping(false);
        lastRunEnd = null; lastErrorCard = null;
        break;
      case "turn_done": {
        chunkBuffer.flush();          // buffered text lands before the end card
        finishReasoning();
        ++runRevision;
        running = false; setStopping(false);
        const done = d as unknown as TurnDoneWire;
        lastRunEnd = done;
        if (done.mode) mode = done.mode;
        lastErrorCard = null;
        if (done.content && done.streamed === false) appendContent(done.content);
        const err = (d as { error?: string }).error;
        if (err) void showErrorCard(String(err));
        if (joinedMidTurn) { joinedMidTurn = false; void loadHistory(); }
        break;
      }
      case "review": {
        const rv = d as { state?: string; text?: string; found?: boolean };
        looking = rv.state === "start";
        if (rv.text) msgs = [...msgs, { seq: nextLocalSeq(), role: "assistant", by: "aura", text: rv.text,
                                        review: rv.found ? "found" : "clean", ts: Date.now() / 1000 }];
        break;
      }
      case "side_answer":
        if (side && side.question === d.question) side = { ...side, answer: String(d.answer ?? ""), error: String(d.error ?? "") };
        break;
      case "stopping": setStopping(true); break;
      case "steer": applySteerEvent(d); break;
      case "queue": applyQueueEvent(d); break;
      case "notice": {
        if ((d as { checking?: boolean }).checking) { checking = true; break; }
        // A habit it just learned, or how a thing you said yes to went; the rest is in the right panel
        const { text: t, undo_habit: habit, asked } = d as { text?: string; undo_habit?: string; asked?: boolean };
        if (typeof t !== "string" || !(habit || asked)) break;
        const id = `n${Date.now()}${Math.random()}`;
        notices = [...notices, { id, habit, text: t.split(" · undo: ")[0].replace(/^noted/, "Noted") }];
        setTimeout(() => { notices = notices.filter((n) => n.id !== id); }, 20_000);
        break;
      }
      case "shell_done": {
        running = false;
        const sd = d as { cmd?: string; out?: string; text?: string; err?: string; code?: number };
        const body = (sd.err || (sd.text ?? sd.out ?? "")).trim();
        msgs = [...msgs, { seq: nextLocalSeq(), role: "assistant", by: "aura",
          text: `❯ \`${sd.cmd ?? ""}\`` + (sd.code != null ? ` (exit ${sd.code})` : "")
               + (body ? `\n\n\`\`\`\n${body.slice(-4000)}\n\`\`\`` : "\n\n(no output)"),
          ts: Date.now() / 1000 }];
        break;
      }
      case "tool_start": {
        chunkBuffer.flush();          // the text before this step lands first
        finishReasoning();
        breakBeforeNextText = true;
        written = { content: 0, reasoning: 0 };
        const t = d as { tool?: string; args?: Record<string, unknown>; ts?: number; words?: StepT["words"] };
        let last = msgs[msgs.length - 1];
        if (!last || last.role !== "assistant" || last.plain || last.review) {
          // a tool-first turn: carry the steps on a fresh assistant row
          msgs = [...msgs, { seq: nextLocalSeq(), role: "assistant", by: "aura",
                             text: "", ts: Date.now() / 1000, steps: [] }];
          last = msgs[msgs.length - 1];
        }
        last.steps = [...(last.steps ?? []), {
          id: `${Date.now()}-${Math.random()}`,
          verb: t.tool ?? "tool", ...(t.words ? { words: t.words } : {}),
          object: String((t.args as any)?.path ?? (t.args as any)?.cmd ?? (t.args as any)?.url ?? ""),
          status: "running" as const, started: (t.ts ?? Date.now()) }];
        msgs = [...msgs];
        break;
      }
      case "tool_done": {
        const t = d as { tool?: string; status?: string; ended?: StepT["status"]; result?: unknown };
        for (const m of [...msgs].reverse()) {
          const open = (m.steps ?? []).find((x) => x.status === "running" && x.verb === (t.tool ?? ""));
          if (open) {
            open.status = t.ended ?? (t.status === "ok" ? "ok" : "failed");
            open.ended = Date.now();
            open.short_diff = smallDiff(open.verb, t.result, open.object);
            if (typeof t.result === "string") open.output = t.result.slice(-4_000);
            else if (t.result != null) open.output = JSON.stringify(t.result).slice(-4_000);
            break;
          }
        }
        msgs = [...msgs];
        break;
      }
      case "chat_meta": {
        const cm = d as { title?: string; copy?: string };
        if (cm.copy !== undefined) ui.currentChatCopy = cm.copy;
        if (cm.title) { ui.currentChatTitle = cm.title; }
        break;
      }
      case "reload": {
        void loadHistory();
        break;
      }
      case "request_open": {
        const r = d as { id?: string; kind?: string; hash?: string; payload?: Record<string, unknown> };
        if (r.id && chatId && m.chat === chatId) {
          const open = { id: r.id, kind: r.kind ?? "approval", hash: r.hash ?? "", payload: r.payload ?? {} };
          requestMutations.push({ revision: ++requestRevision, chat: chatId, id: r.id, open });
          requests = [...requests.filter((q) => q.id !== r.id), open];
        }
        break;
      }
      case "request_closed": {
        const r = d as { id?: string };
        if (r.id && chatId && m.chat === chatId) {
          requestMutations.push({ revision: ++requestRevision, chat: chatId, id: r.id });
          requests = requests.filter((q) => q.id !== r.id);
        }
        break;
      }
      default: break;
    }
  };
  for (const k of ["content", "reasoning", "restart", "user_message", "turn_start", "turn_done", "stopping", "side_answer", "review", "steer", "queue",
                   "request_open", "request_closed", "reload", "chat_meta", "notice", "answer_checked", "tool_start", "tool_done", "tool_writing", "step_progress", "shell_done"]) {
    src.addEventListener(k, onEv(k) as EventListener);
  }
  src.onopen = () => { void loadOpenRequests(); };
  // subscribeAppEvents owns transport truth. Only turn_done or an
  // authoritative history snapshot may finish this view's running turn.
  return () => { chunkBuffer.cancel(); src.close(); };
}

onMount(() => {
  void loadHistory();
  return streamJoin();
});
</script>

{#if !msgs.length && !running && !chatId}
  <Onboard send={(text) => onSend(text)} />
{/if}
{#if awayLine}
  <div class="away mono">{awayLine}</div>
{/if}
{#if inTrash}
  <div class="intrash" role="status">
    <strong>This chat is in the trash</strong>
    <span>Restore it to read it or go on with it.</span>
    <button onclick={takeFromTrash}>Restore</button>
    {#if trashFault}<span role="alert">{trashFault}</span>{/if}
  </div>
{/if}
<div class="chat-surface" hidden={outputTab !== null || inTrash}>
<Stream items={rows} queued={queued} queuedKinds={queueEntries.map((entry) => entry.kind ?? "steer")} isRunning={running}
  chatId={chatId} {assist} {mode} {legend} onShowOutput={showOutput}
  reviewing={running && ui.activity.phase === "review"}
  {looking} onFixReview={() => { void onSend("/review fix"); }}
  {live}
  hasMore={historyMore}
  onLoadOlder={loadOlderHistory}
  {returned}
  onMode={(nextAssist, nextMode) => { assist = nextAssist; mode = nextMode; }}
  {threadGeneration}
  boxPlaceholder={running ? "Add something. Aura reads it at its next step" : chatId ? "Message Aura" : emptyText}
  onSend={onSend}
  onTakeBack={takeBack}
  onStop={onStop}>
  {#snippet tail()}
    {#if msgs.some((m) => m.steps?.length)}
      <!-- Keep the step switch inside Stream: a sibling grid item would starve
      the virtual list's 1fr row of height on a cold-restored step history. -->
      <div class="stepbars">
        <button class="allout mono" aria-pressed={ui.expandOutputs}
                onclick={() => { ui.expandOutputs = !ui.expandOutputs; }}>
          {ui.expandOutputs ? "◼ hide all outputs" : "⚑ show all outputs"}
        </button>
      </div>
    {/if}
    {#if requests.length}
      <div class="cards">
        {#each requests as r (r.id)}
          {#if r.kind === "question"}
            {#if !ui.paletteOpen}
              <Question id={r.id} hash={r.hash} payload={r.payload} />
            {/if}
          {:else if r.kind === "secret"}
            <Secret id={r.id} hash={r.hash} payload={r.payload} />
          {:else if r.kind === "addon"}
            <Addon id={r.id} hash={r.hash} payload={r.payload} />
          {:else if r.kind === "error"}
            <ErrorFix id={r.id} hash={r.hash} payload={r.payload} />
          {:else}
            <Approval id={r.id} hash={r.hash} chat={chatId} payload={r.payload} />
          {/if}
        {/each}
      </div>
    {/if}

    {#if lastRunEnd}
      <RunEnd ev={lastRunEnd} />
    {/if}

    {#if lastRunEnd?.plan_ready && mode === "plan" && !running && planHidden !== lastRunEnd}
      {@const p = lastRunEnd.plan_ready}
      <div class="planbar" role="group" aria-label="the plan is ready">
        <div class="qt">Start this plan?</div>
        <div class="qa">{p.title}: {p.steps} step{p.steps === 1 ? "" : "s"}{p.phases > 1 ? ` in ${p.phases} phases` : ""}. It's a checklist file you can change yourself first.</div>
        <div class="qb">
          <button class="main" onclick={() => { mode = "act"; void onSend("Start building"); }}>Start</button>
          <button onclick={() => void planCommand("/plan open")}>Open the file</button>
          <button onclick={() => { planHidden = lastRunEnd; document.querySelector<HTMLTextAreaElement>(".field")?.focus(); }}>Change something</button>
          <button onclick={() => { planHidden = lastRunEnd; }}>Keep planning</button>
        </div>
        {#if planFault}<div class="qa" role="alert">{planFault}</div>{/if}
      </div>
    {:else if lastRunEnd?.plan_done && !running && planHidden !== lastRunEnd}
      {@const p = lastRunEnd.plan_done}
      <div class="planbar" role="status" aria-label="the plan is complete">
        <div class="qt">Plan complete ✓</div>
        <div class="qa">{p.title}: all {p.steps} steps are done.{p.unchecked.length ? ` ${p.unchecked.length} of them ${p.unchecked.length === 1 ? "was" : "were"} not checked:` : ""}</div>
        {#if p.unchecked.length}<ul class="qa unchecked">{#each p.unchecked.slice(0, 6) as t}<li>{t}</li>{/each}</ul>{/if}
        <div class="qb">
          {#if p.unchecked.length}<button class="main" onclick={() => void onSend("/plan check")}>Check them</button>{/if}
          <button onclick={() => void planCommand("/plan open")}>Open the file</button>
          <button onclick={() => { planHidden = lastRunEnd; }}>Close</button>
        </div>
      </div>
    {/if}

    {#if lastErrorCard}
      <div class="errcard" role="alertdialog" aria-label="error">
        <div class="ewht">{lastErrorCard.what}</div>
        {#if lastErrorCard.why}<div class="ewhy">{lastErrorCard.why}</div>{/if}
        <div class="efix mono">{lastErrorCard.fix_line}</div>
        {#if lastRunEnd?.error}
          <details class="tech">
            <summary>Technical details</summary>
            <pre class="mono">{lastRunEnd.error}</pre>
          </details>
        {/if}
        <div class="ebtns">
          {#if lastRunEnd?.error}
            <button class="accb" onclick={retryTurn} disabled={running}>Retry</button>
          {/if}
          {#if lastErrorCard.fix?.action !== "hint-only"}
            <button class="accb" onclick={doFix}>Do it</button>
          {/if}
          <button class="dis" onclick={() => lastErrorCard = null}>Dismiss</button>
        </div>
      </div>
    {/if}
    {#if side}<SideAnswer {...side} onClose={closeSide} />{/if}
    {#if notices.length}
      <div class="notices" aria-live="polite">
        {#each notices as n (n.id)}
          <div class="notice">{n.text}{#if n.habit}
            <button class="undo" onclick={() => undoHabit(n.id, n.habit!)}>Undo</button>{/if}</div>
        {/each}
      </div>
    {/if}
  {/snippet}
</Stream>
</div>

{#if outputTab}
  <div class="output-tab">
    <div class="output-tabbar">
      <div class="output-tabs" role="tablist" aria-label="step output tabs">
        <button id={`${outputIdPrefix}-tab`} role="tab" aria-selected="true" aria-controls={`${outputIdPrefix}-panel`}>{outputTab.title}</button>
      </div>
      <div class="output-tab-actions" role="group" aria-label="step output tab actions">
        <button bind:this={outputCloseButton} class="output-close" aria-label="close output tab"
                aria-controls={`${outputIdPrefix}-tab`} onclick={closeOutput}>×</button>
      </div>
    </div>
    <div id={`${outputIdPrefix}-panel`} role="tabpanel" tabindex="0" aria-labelledby={`${outputIdPrefix}-tab`}>
      <pre class="mono">{outputTab.text}</pre>
    </div>
  </div>
{/if}

<style>
.intrash { display: grid; gap: 10px; place-content: center; justify-items: center; flex: 1; height: 100%; color: var(--text-2); font-size: 14px; }
.intrash strong { color: var(--text); font-size: 16px; }
.intrash button { padding: 8px 16px; border: none; border-radius: var(--r-ctl); background: var(--acc); color: var(--on-acc); font: inherit; font-weight: 600; cursor: pointer; }
.chat-surface { display: contents; }
.chat-surface[hidden] { display: none; }
.output-tab { height: 100%; min-height: 0; display: grid; grid-template-rows: auto 1fr; }
.output-tabbar { display: flex; align-items: center; border-bottom: 1px solid var(--line); padding: 4px 12px; }
.output-tabs { display: flex; gap: 4px; align-items: center; }
.output-tab-actions { margin-left: auto; display: flex; align-items: center; }
.output-tabs [role="tab"] { background: var(--raised); color: var(--text-2); border: 1px solid var(--line-strong); border-radius: 4px 4px 0 0; padding: 3px 10px; font-size: 12px; }
.output-close { border: 0; background: none; color: var(--muted); cursor: pointer; font-size: 18px; }
.output-tab [role="tabpanel"] { min-height: 0; overflow: auto; padding: 12px 24px; }
.output-tab pre { margin: 0; white-space: pre-wrap; color: var(--text-2); font-size: 12px; }
.stepbars { display: flex; padding: 0 28px 0 58px; }
.allout { background: none; border: none; color: var(--muted); cursor: pointer;
  font: inherit; font-size: 12px; padding: 2px 0; }
.allout:hover, .allout:focus-visible { color: var(--text); }
.away { margin: 4px 24px; color: var(--muted); font-size: 11.5px;
  border-top: 1px dashed var(--line-strong); padding-top: 4px; }
.cards { padding: 4px 24px; border-top: 1px solid var(--line); }
/* Short-lived notes take their own line above the message box: they cover nothing. */
.notices { display: grid; gap: 6px; padding: 4px 24px; max-width: 890px; }
.undo { margin-left: 8px; border: none; background: none; color: var(--acc); font: inherit; font-weight: 500; cursor: pointer; }
.undo:hover { text-decoration: underline; }
.notice { border: 1px solid var(--line-2); border-radius: var(--r-card); background: var(--raised);
  color: var(--text-2); padding: 8px 12px; font-size: 13px; }
.planbar { margin: 4px 28px 10px 58px; display: grid; gap: 10px; padding: 14px 16px; background: var(--raised);
  border: 1px solid var(--line-strong); border-radius: 12px; }
.unchecked { margin: 0; padding-left: 18px; }
.errcard { margin: 6px 24px; border: 1px solid var(--err); border-radius: 6px;
  padding: 10px 12px; background: var(--err-bg, rgba(220,80,80,.08)); }
.ewht { color: var(--err); font-weight: 600; }
.ewhy { color: var(--text-2); font-size: 12.5px; margin: 2px 0; }
.efix { color: var(--text-2); font-size: 12px; margin: 4px 0; }
.tech summary { color: var(--text-2); cursor: pointer; font-size: 12px; }
.tech pre { max-height: 160px; overflow: auto; white-space: pre-wrap;
  padding: 6px 8px; border: 1px solid var(--line); background: var(--raised); }
.ebtns { display: flex; gap: 8px; margin-top: 6px; }
.accb { background: var(--accent); color: var(--on-accent); border: none;
  border-radius: 4px; padding: 3px 10px; cursor: pointer; font: inherit; font-size: 12px; }
.dis { background: none; border: 1px solid var(--line-strong); color: var(--text-2);
  border-radius: 4px; padding: 3px 10px; cursor: pointer; font: inherit; font-size: 12px; }
</style>
