// askUser.ts — the same question box as AskBox, for code that waits for the
// answer: `if (!await askUser({ title: "Delete this message?", yes: "Delete" })) return;`
import { ask } from "./ask";

export type Asked = {
  title: string; about?: string; exact?: string; yes: string; no?: string; danger?: boolean;
  input?: { label: string; secret?: boolean };      // also asks for a word; the answer is what was typed
};

function el<K extends keyof HTMLElementTagNameMap>(tag: K, cls = "", text = ""): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text) e.textContent = text;                   // names and messages are other people's words: never HTML
  return e;
}

/** true or the typed word on yes; false or "" on no, Esc, or a click outside. */
export function askUser(q: Asked & { input: object }): Promise<string>;
export function askUser(q: Asked): Promise<boolean>;
export function askUser(q: Asked): Promise<boolean | string> {
  return new Promise((done) => {
    const card = el("div", "ecard askbox");
    card.setAttribute("role", "alertdialog");
    card.setAttribute("aria-label", q.title);
    card.tabIndex = -1;
    card.append(el("div", "qt", q.title));
    if (q.about) card.append(el("div", "qa", q.about));
    if (q.exact) card.append(el("pre", "qx", q.exact));
    const field = q.input ? el("input", "qi") : null;
    if (field) {
      field.type = q.input!.secret ? "password" : "text";
      field.autocomplete = q.input!.secret ? "new-password" : "off";
      field.placeholder = q.input!.label;
      field.setAttribute("aria-label", q.input!.label);
      card.append(field);
    }
    const row = el("div", "qb"), yes = el("button", q.danger ? "main danger" : "main", q.yes), no = el("button", "dis", q.no ?? "Cancel");
    yes.type = no.type = "button";
    row.append(yes, no);
    card.append(row);
    const end = (value: boolean | string) => { life.destroy(); card.remove(); done(value); };
    yes.onclick = () => { if (!field) end(true); else if (field.value) end(field.value); else field.focus(); };
    no.onclick = () => end(field ? "" : false);
    field?.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); yes.click(); } });
    document.body.append(card);
    const life = ask(card);
  });
}
