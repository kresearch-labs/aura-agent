// ask.ts — a yes/no card in the middle of the window, wherever its button was
// on a long page. Esc or a click outside means no; focus goes back after.
export function ask(node: HTMLElement) {
  const before = document.activeElement as HTMLElement | null;
  const back = document.createElement("div");
  back.className = "askback";
  node.before(back);
  node.classList.add("asking");
  node.setAttribute("aria-modal", "true");
  const no = () => node.querySelector<HTMLButtonElement>(".dis");
  const buttons = () => [...node.querySelectorAll<HTMLElement>("button, input, select, textarea, a[href]")]
    .filter((e) => !(e as HTMLButtonElement).disabled);
  const cancel = () => no()?.click();
  const keys = (e: KeyboardEvent) => {
    if (e.key === "Escape") { cancel(); e.preventDefault(); e.stopPropagation(); return; }
    if (e.key !== "Tab") return;
    const all = buttons();
    const at = all.indexOf(document.activeElement as HTMLElement);
    const next = e.shiftKey ? (at <= 0 ? all.length - 1 : at - 1) : (at + 1) % (all.length || 1);
    all[next]?.focus();
    e.preventDefault();
  };
  // The keyboard stays in the question, also when something on the page takes it
  const stay = (e: FocusEvent) => {
    const top = [...document.querySelectorAll(".asking")].at(-1);
    if (top === node && !node.contains(e.target as Node)) (no() ?? node).focus();
  };
  back.addEventListener("click", cancel);
  node.addEventListener("keydown", keys);
  document.addEventListener("focusin", stay);
  (node.querySelector<HTMLElement>("input") ?? no() ?? node).focus();
  return { destroy() { document.removeEventListener("focusin", stay); back.remove(); if (before?.isConnected) before.focus(); } };
}
