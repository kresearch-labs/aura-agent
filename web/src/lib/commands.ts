// Shared chat-command transport and B.24 face-action routing. The runtime owns
// command side effects (including starting Result.task turns); this module only
// preserves its reply and routes explicit face actions to existing app state.
import { tick } from "svelte";
import { api } from "./api";
import { nav } from "./router";
import { persist, ui } from "./state.svelte";

export type CommandLine = {
  text: string;
  spans: { role: string; from: number; to: number }[];
};

export type CommandResult = {
  line: string;
  chatId: string;
  status: number;
  lines: CommandLine[];
  action?: string;
  task: string | null;
  exit: boolean;
  switchChatId?: string;
  authorizationPending?: boolean;
  error?: string;
};

export type CommandWire = {
  lines?: CommandLine[];
  action?: string;
  task?: string | null;
  exit?: boolean;
  queued?: boolean;
  as?: string;
  switch_chat_id?: string;
  authorization_pending?: boolean;
};

function decodeCommandWire(value: unknown): CommandWire | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const wire = value as CommandWire;
  if (!Array.isArray(wire.lines)) return null;
  if (wire.task !== undefined && wire.task !== null && typeof wire.task !== "string") return null;
  for (const field of ["action", "as", "switch_chat_id"] as const) {
    if (wire[field] !== undefined && typeof wire[field] !== "string") return null;
  }
  for (const field of ["exit", "queued", "authorization_pending"] as const) {
    if (wire[field] !== undefined && typeof wire[field] !== "boolean") return null;
  }
  return wire;
}

export function commandResultFromWire(
  line: string, chatId: string, status: number,
  wire?: CommandWire | null, error?: string,
): CommandResult {
  const decoded = decodeCommandWire(wire);
  return {
    line, chatId, status,
    lines: decoded?.lines ?? [],
    action: decoded?.action,
    task: decoded?.task ?? null,
    exit: decoded?.exit === true,
    switchChatId: decoded?.switch_chat_id,
    authorizationPending: decoded?.authorization_pending === true,
    error,
  };
}

type PendingCommand = {
  line: string;
  chatId: string;
  promise: Promise<CommandResult>;
  resolve: (result: CommandResult) => void;
};

// Every command reserves before its HTTP request. A deferred result therefore
// has a home even when SSE wins the race with the queued acknowledgement.
const pendingCommands = new Map<string, PendingCommand[]>();

export function reserveCommandResult(line: string, chatId: string) {
  let resolve!: (result: CommandResult) => void;
  const promise = new Promise<CommandResult>((done) => { resolve = done; });
  const pending: PendingCommand = { line, chatId, promise, resolve };
  const queue = pendingCommands.get(chatId) ?? [];
  queue.push(pending);
  pendingCommands.set(chatId, queue);
  const finish = () => {
    const live = pendingCommands.get(chatId);
    const index = live?.indexOf(pending) ?? -1;
    if (!live || index === -1) return;
    live.splice(index, 1);
    if (!live.length) pendingCommands.delete(chatId);
  };
  return {
    promise,
    finish,
    consume(wire?: CommandWire | null): Promise<CommandResult> | null {
      const decoded = decodeCommandWire(wire);
      if (decoded?.queued === true && decoded.as === "later") return promise;
      finish();
      return null;
    },
  };
}

// Public only for the app's global SSE subscriber. Results are matched to the
// originating source and literal command, in request order; unrelated events
// neither resolve a caller nor confer any authority.
export function receiveDeferredCommandResult(data: Record<string, unknown>): boolean {
  if (data.deferred !== true || typeof data.chat !== "string"
      || typeof data.line !== "string") return false;
  const wire = decodeCommandWire(data.result);
  if (!wire) return false;
  const queue = pendingCommands.get(data.chat);
  const index = queue?.findIndex((pending) => pending.line === data.line) ?? -1;
  if (!queue || index === -1) return false;
  const [pending] = queue.splice(index, 1);
  if (!queue.length) pendingCommands.delete(data.chat);
  pending!.resolve(commandResultFromWire(pending!.line, pending!.chatId, 200, wire));
  return true;
}

let creatingChat: Promise<{ id?: string; status: number; error?: string }> | null = null;

async function createChat() {
  if (creatingChat) return creatingChat;
  const flight = (async () => {
    const r = await api<{ id?: string }>("/chats", {
      method: "POST",
      body: JSON.stringify({ task: "" }),
    });
    return { id: r.data?.id, status: r.status, error: r.error ?? undefined };
  })();
  creatingChat = flight;
  try {
    return await flight;
  } finally {
    if (creatingChat === flight) creatingChat = null;
  }
}

export async function runChatCommand(line: string): Promise<CommandResult> {
  let chatId = ui.currentChatId;
  if (!chatId) {
    const made = await createChat();
    if (made.error || !made.id) {
      return {
        line, chatId: "", status: made.status, lines: [], task: null, exit: false,
        error: made.error ?? "couldn't create a chat for this command",
      };
    }
    chatId = made.id;
    // A deliberate selection made while POST /chats was in flight wins. The
    // command still runs in the chat it requested, never in the later selection.
    if (!ui.currentChatId) {
      ui.currentChatId = chatId;
      persist();
    }
  }
  const requestedChat = chatId;
  const reservation = reserveCommandResult(line, requestedChat);
  const r = await api<CommandWire>(`/chats/${encodeURIComponent(requestedChat)}/command`, {
    method: "POST",
    body: JSON.stringify({ line }),
  });
  const deferred = reservation.consume(r.data);
  if (deferred) return deferred;
  return commandResultFromWire(line, requestedChat, r.status, r.data, r.error ?? undefined);
}

function openChat(chatId: string) {
  ui.rail = "chats";
  ui.paletteOpen = false;
  ui.currentChatId = chatId;
  persist();
  nav("chats", chatId);
}

function openSettings(query = "") {
  ui.workTab = "";
  ui.rail = "settings";
  ui.settingsQuery = query;
  ui.paletteOpen = false;
  persist();
  nav("settings");
}

const LOOK_SETTINGS: Record<string, string> = {
  "/tui": "look.screen",
  "/sidebar": "look.sidebar",
  "/statusline": "statusline",
  "/vim": "vim",
  "/theme": "look.theme",
};

async function copyLastAnswer(chatId: string): Promise<string | null> {
  const r = await api<{ messages?: { role?: string; text?: string }[] }>(
    `/chats/${encodeURIComponent(chatId)}?before=&limit=500`);
  const answer = [...(r.data?.messages ?? [])].reverse()
    .find((m) => m.role === "assistant" && m.text?.trim())?.text ?? "";
  const openFallback = () => {
    ui.workTab = "transcript";
    openChat(chatId);
  };
  if (r.error || !answer) {
    openFallback();
    return r.error
      ? `couldn't read the last answer: ${r.error}. Use “copy last answer” in Transcript to retry.`
      : "there is no answer to copy yet; Transcript is open so you can check the chat.";
  }
  try {
    if (typeof navigator === "undefined" || !navigator.clipboard?.writeText) {
      throw new Error("clipboard unavailable");
    }
    await navigator.clipboard.writeText(answer);
    return "copied the last answer.";
  } catch {
    openFallback();
    return "copy was blocked — use “copy last answer” in Transcript, or select text and press Ctrl/Cmd+C.";
  }
}

// Returns user-visible context when an action needs an explanation (especially
// stale and unknown actions). Known navigation actions close the palette here.
export async function applyCommandResult(result: CommandResult): Promise<string | null> {
  if (result.error) return null;
  const action = result.action ?? (result.exit ? "quit" : result.switchChatId ? "switch" : undefined);
  if (!action && !result.task) return null;
  if (result.chatId && result.chatId !== ui.currentChatId) {
    return `${result.line} finished in #${result.chatId}, but the current chat changed; no UI action was applied to the newly selected chat.`;
  }
  if (action) {
    switch (action) {
      case "keys":
        ui.keysOpen = true;
        ui.paletteOpen = false;
        return null;
      case "models":
        ui.modelPicker = "chat";
        ui.paletteOpen = false;
        return null;
      case "transcript":
        ui.workTab = "transcript";
        openChat(result.chatId);
        return null;
      case "setup":
        openSettings();
        return null;
      case "copy":
        return copyLastAnswer(result.chatId);
      case "focus":
        ui.focusMode = !ui.focusMode;
        ui.paletteOpen = false;
        return null;
      case "look": {
        const command = result.line.trim().split(/\s+/, 1)[0].toLowerCase();
        if (!(command in LOOK_SETTINGS)) {
          return `${result.line} requested the look surface, but no matching app setting is registered; no option was changed.`;
        }
        openSettings(LOOK_SETTINGS[command]);
        return null;
      }
      case "switch": {
        const destination = result.switchChatId;
        if (!destination) {
          return `${result.line} requested a chat switch without a destination; no chat was selected.`;
        }
        openChat(destination);
        if (!result.authorizationPending) return null;
        // Confirmation can block on a real user answer. Publish the destination
        // before awaiting it, so the question matches the chat the user sees.
        await tick();
        if (ui.currentChatId !== destination) {
          return `${result.line} reached #${destination}, but the current chat changed before its saved-permission review could start.`;
        }
        ui.paletteOpen = true;
        persist();
        const review = await api<{ ok?: boolean; authorization_pending?: boolean }>(
          `/chats/${encodeURIComponent(destination)}/activate-authorization`,
          { method: "POST", body: "{}" },
        );
        if (review.error || review.data?.ok !== true) {
          if (ui.currentChatId === destination) {
            ui.paletteOpen = true;
            persist();
          }
          return `The saved-permission review for #${destination} could not finish. Check its pending request before retrying.`;
        }
        if (ui.currentChatId !== destination) return null;
        if (review.data.authorization_pending) {
          ui.paletteOpen = true;
          persist();
          return null;
        }
        ui.paletteOpen = false;
        persist();
        return null;
      }
      case "quit":
        ui.quitAskOpen = true;
        ui.paletteOpen = false;
        return null;
      case "clear":
        // /clear is a view operation, not a history deletion. Keep the runtime
        // conversation and close the auxiliary tab/palette over it.
        ui.workTab = "";
        openChat(result.chatId);
        return null;
      default:
        return `Aura returned an unsupported action "${action}"; no UI action was run.`;
    }
  }
  // ChatRuntime.run_command already consumed Result.task via start_turn. Open
  // its existing stream; never POST the task a second time.
  openChat(result.chatId);
  return null;
}
