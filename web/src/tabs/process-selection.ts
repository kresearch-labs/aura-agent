export type ProcessSelection = { chatId: string; processId: string };

let pendingSelection: ProcessSelection | null = null;

export function selectionDetail(event: Event): ProcessSelection | null {
  const detail = (event as CustomEvent<{ chatId?: unknown; processId?: unknown }>).detail;
  return typeof detail?.chatId === "string" && typeof detail.processId === "string" && detail.processId
    ? { chatId: detail.chatId, processId: detail.processId } : null;
}

// The panel selects ui.workTab and emits in the same synchronous action, before
// a conditional Process mount can register an onMount listener. Retain only the
// public navigation request until that tab consumes it; process data itself
// stays in Process.svelte and the existing backend registry.
if (typeof window !== "undefined") {
  window.addEventListener("aura:select-process", (event) => {
    pendingSelection = selectionDetail(event);
  });
}

export function takePendingSelection(chatId: string): string {
  const selected = pendingSelection?.chatId === chatId ? pendingSelection.processId : "";
  pendingSelection = null;
  return selected;
}
