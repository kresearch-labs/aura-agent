// undo.svelte.ts — "done, and here is the way back": one line at the bottom for
// what used to ask first and can simply be put back.
export const undone = $state<{ text: string; back: null | (() => unknown) }>({ text: "", back: null });
let timer: ReturnType<typeof setTimeout> | undefined;

export function did(text: string, back: () => unknown) {
  clearTimeout(timer);
  undone.text = text;
  undone.back = back;
  timer = setTimeout(clearDid, 12_000);
}
export function clearDid() {
  clearTimeout(timer);
  undone.text = "";
  undone.back = null;
}
export async function takeBack() {
  const back = undone.back;
  clearDid();
  await back?.();
}
