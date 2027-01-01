// option-words.ts — Settings › General in plain words: what each option is called,
// one sentence about it, and the group it sits in. The engine and the terminal keep
// their own names. An option that isn't listed here shows its own label under
// "Fine tuning", so a new one is never lost.
import { featureWords } from "./words";

type Words = { name: string; about: string; choices?: Record<string, string>;
               /** set somewhere else in the app: a link instead of a control */ at?: [string, string] };

export const OPTION_WORDS: Record<string, Words> = {
  "look.theme": { name: "Light or dark", about: "The colours of the app.",
    choices: { auto: "Match my computer", light: "Light", dark: "Dark" } },
  "look.contrast": { name: "Stronger contrast", about: "Clearer borders and text." },
  "look.colour_blind": { name: "Colour-blind colours", about: "Blue and orange signs, each with its own shape." },
  "look.reduce_motion": { name: "Less movement", about: "No spinners or moving bars." },
  "look.screen_reader": { name: "Screen reader", about: "Plain words instead of symbols.",
    choices: { off: "Off", flat: "Plain words", "screen-reader": "Plain words, nothing moves" } },
  "look.show_thinking": { name: "Show the model's thinking", about: "Some models think before they answer. This shows it, dimmed." },

  "desktop.notify": { name: "Notify me", about: "Only while Aura's window is hidden.",
    choices: { all: "When Aura needs me or finishes", questions: "Only when Aura needs me", off: "Never" } },
  "desktop.send_key": { name: "Send a message with", about: "The other one starts a new line.",
    choices: { enter: "Enter", "ctrl-enter": "Ctrl+Enter" } },

  "assist.start": { name: "Default mode for new chats", about: "Plan: writes a plan first and changes nothing until you start it.",
    choices: { act: "Build", plan: "Plan" } },
  "assist.level": { name: "Permissions", about: "When Aura asks before it acts.",
    choices: { L1: "Ask every time", L2: "Ask for risky actions", L3: "Autonomous" } },
  "research.mode": { name: "Web research", about: "How far Aura looks when it searches the web.",
    choices: { basic: "Well-known sources only", normal: "Anything on the web", deep: "Deep: plans first, checks two sources" } },
  "web.open_sources": { name: "Search free public sources", about: "Wikipedia, arXiv, PubMed, Stack Overflow and GitHub. They receive your search words.",
    choices: { ask: "Ask me first", on: "On", off: "Off" } },
  "browser.show": { name: "Show the browser while Aura uses it", about: "Off: it works hidden." },
  "skills.everyday": { name: "Use skills for everyday work", about: "For a letter, a budget, a trip, a CV and more, Aura uses its own short skill and says so." },
  "assist.find_a_way": { name: "Find a way when something is missing", about: "Aura offers to get a missing program. It asks before searching or installing." },
  "assist.test_pages": { name: "Test the web pages Aura makes", about: "Aura opens a page it made, out of sight, and fixes what is broken before it answers." },
  "pblocks.on": { name: "Persona", about: "Your pblocks judge each task and learn from it, on this computer only." },

  "chats.trash_days": { name: "Keep deleted chats for (days)", about: "After that they are gone for good." },
  "history.auto_recall": { name: "Look up earlier chats", about: "When you mention an earlier chat, Aura searches for it. Nothing is sent to a model for the search." },
  "memory.auto_recall": { name: "Bring back earlier messages", about: "In a long chat, Aura quotes the earlier messages that matter for your question." },
  "chat.message_check": { name: "Understand each message", about: "One short model call per message: is it work, a question or small talk?" },
  "chat.allow_ttl_days": { name: "Forget a chat's permissions after (days)", about: "Then Aura asks again. 0 = never." },
  "memory.files": { name: "Notes files", about: "Two older files, MEMORY.md about the project and USER.md about you, sent with every message." },

  "assist.suggest_checks": { name: "Suggest extra checks", about: "At most once a week in each project, one line suggesting a check that would help." },
  "assist.early_check": { name: "Ask when a request is unclear", about: "Reminds the model at the start of a task. Helps some models and costs a little.",
    choices: { auto: "Aura decides", on: "On", off: "Off" } },
  "assist.goal_reminder": { name: "Repeat the task in long runs", about: "Your request is repeated at the end of each step." },
  "skills.off": { name: "Skills turned off", about: "", at: ["Library", "#/library"] },
  "helper.model": { name: "Background model", about: "A cheaper model for chat titles and summaries.", at: ["Models", "#/help"] },
  "model.fallbacks": { name: "Backup models", about: "Used when your model doesn't answer.", at: ["Models", "#/help"] },
  "model.thinking": { name: "How hard the model thinks", about: "More thinking is slower and costs more.",
    choices: { auto: "The model's own choice", off: "No thinking", low: "A little", medium: "More", high: "The most" } },
  "model.api": { name: "How Aura talks to the model", about: "Leave this alone unless your server needs one of them.",
    choices: { auto: "Aura decides", chat: "Chat completions", messages: "Messages", responses: "Responses" } },
  "model.stall_seconds": { name: "Give up on a silent reply after (seconds)", about: "Then Aura tries again." },
  "model.reply_minutes": { name: "Longest time for one reply (minutes)", about: "Then Aura ends it and tries again." },
  "model.max_reply_tokens": { name: "Longest reply (tokens)", about: "0 = the model server's own limit." },
  "helpers.max_running": { name: "Subagents at once", about: "How many subagents may work at the same time." },
  "background.max_running": { name: "Background programs at once", about: "Servers and watchers Aura may keep running." },
  "background.wake": { name: "Wake up for news", about: "When a program in the background ends or asks something, Aura looks at it." },
  "background.windows_terminal": { name: "Real terminal for programs (Windows)", about: "Programs show their output as they go and can ask questions." },
  "browser.engine": { name: "Which browser Aura uses", about: "Your own Chrome or Edge needs no download.",
    choices: { installed: "Chrome or Edge on this computer", download: "A separate one, downloaded" } },
  "edit.line_tags": { name: "Line marks in files", about: "Helps the model point at the right line.",
    choices: { auto: "Aura decides", on: "On", off: "Off" } },
  "code.lsp": { name: "Check code while editing", about: "Uses the language tools already on this computer." },
  "research.deep_max_searches": { name: "Most searches for deep research", about: "For one task." },
  "memory.part_tokens": { name: "Size of one chat file (tokens)", about: "Only how a chat is stored. What the model sees doesn't change." },
  "storage.sweep_days": { name: "Clean up temporary files after (days)", about: "Never chats or memories. 0 = off." },
  "machine.watch": { name: "Watch this computer's memory", about: "When it runs low during a task, Aura is told to stop heavy work." },
  "sandbox.required": { name: "Require the sandbox", about: "Commands that can't run in the sandbox are refused. Installing and running what you build can stop working." },
  "teams.enabled": { name: "Teams", about: "Turns on by itself when you set up a team." },
  "updates.path": { name: "Which versions you get", about: "An update never puts in an older version.",
    choices: { stable: "Stable: finished versions", beta: "Beta: new things first, still being tested" } },
  "updates.check": { name: "Look for a new version once a day", about: "Aura asks GitHub and tells you in one line. It installs nothing." },

  "look.screen": { name: "Chat screen", about: "Use the whole window, or stay in the terminal's own scrolling.",
    choices: { inline: "In the terminal's scrolling", fullscreen: "Whole window" } },
  "look.sidebar": { name: "Sidebar", about: "The column on the right in the whole-window screen.", choices: { on: "On", off: "Off" } },
  "look.display": { name: "How much is shown", about: "",
    choices: { simple: "One line per step", detailed: "Every step with its output", everything: "Everything, with tokens" } },
  "look.focus": { name: "Focus view", about: "Your message, the answer and one line per task.", choices: { on: "On", off: "Off" } },
  "look.mouse": { name: "Mouse", about: "The wheel scrolls and dragging copies inside Aura." },
  "review.auto": { name: "Review after a big change", about: "A subagent checks the change and shows what it found.",
    choices: { big: "After big changes", always: "After every change", off: "Only when I ask" } },
};

export const GROUPS: { id: string; label: string; keys: string[] }[] = [
  { id: "look", label: "Look", keys: ["look.theme", "look.contrast", "look.colour_blind", "look.reduce_motion",
    "look.screen_reader", "look.show_thinking"] },
  { id: "desktop", label: "Notifications and sending", keys: ["desktop.notify", "desktop.send_key"] },
  { id: "work", label: "How Aura works", keys: ["assist.start", "research.mode", "web.open_sources", "browser.show",
    "skills.everyday", "assist.find_a_way", "assist.test_pages", "pblocks.on"] },
  { id: "chats", label: "Chats and memory", keys: ["chats.trash_days", "history.auto_recall", "memory.auto_recall",
    "chat.message_check", "chat.allow_ttl_days", "memory.files"] },
];
export const UPDATE_KEYS = ["updates.path", "updates.check"];
/** These change the terminal only. */
export const TERMINAL_KEYS = ["look.screen", "look.sidebar", "look.display", "look.focus", "look.mouse", "review.auto"];

const upper = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
type Named = { key: string; label?: string; about?: string };
export const optionName = (o: Named): string => OPTION_WORDS[o.key]?.name ?? upper(o.label || o.key);
export const optionAbout = (o: Named): string => OPTION_WORDS[o.key]?.about ?? o.about ?? "";
export const optionLink = (key: string) => OPTION_WORDS[key]?.at;
export const choiceName = (key: string, value: string): string =>
  OPTION_WORDS[key]?.choices?.[value] ?? upper(value);

/** The choices to offer. A terminal-only colour set stays listed only while it is in use. */
export const choicesFor = (key: string, choices: string[], value: string): string[] =>
  key === "look.theme" ? choices.filter((c) => ["auto", "light", "dark"].includes(c) || c === value) : choices;

/** Does a plain search match this text? Every word has to be in it. */
export function says(text: string, query: string): boolean {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const all = text.toLowerCase();
  return words.length > 0 && words.every((w) => all.includes(w));
}

/** "undone: look.theme back to dark" → "Light or dark is back to what it was." */
export function undoneWords(message: string): string {
  const key = /^undone: (\S+)/.exec(message ?? "")?.[1];
  if (!key) return "There is nothing to undo.";
  const name = key.startsWith("features.") ? featureWords(key.slice(9)) : key === "features" ? "The checks on Aura's work"
    : key === "look.statusline" ? "The terminal's bottom line" : optionName({ key });
  return `Undone: ${name}.`;
}
