// drafts.svelte.ts — unsent words and files stay with the chat they were typed
// in. The words are also kept by Aura (lib/view.svelte.ts), so they are still
// there after going to another project and back; files last as long as the page.
export type Chip = { kind: string; name: string; size: number; raw?: string; blob?: Blob };
type Draft = { value: string; buffered: Chip[] };
const kept = new Map<string, Draft>();
export const draftState = $state({ loaded: 0 });      // goes up when kept words came back
let changed = () => {};

export const onDraftsChanged = (run: () => void) => { changed = run; };
export const draftOf = (chat: string) => kept.get(chat);
export function keepDraftOf(chat: string, draft: Draft | null) {
  if (!draft && !kept.has(chat)) return;
  if (draft) kept.set(chat, draft); else kept.delete(chat);
  changed();
}
export const draftWords = (): Record<string, string> =>
  Object.fromEntries([...kept].filter(([, d]) => d.value.trim()).map(([chat, d]) => [chat, d.value]));
export function loadDrafts(words: Record<string, string>) {
  for (const [chat, value] of Object.entries(words)) if (!kept.has(chat)) kept.set(chat, { value, buffered: [] });
  draftState.loaded++;
}
export function forgetDrafts() { kept.clear(); }       // tests only
