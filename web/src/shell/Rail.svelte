<!-- Rail.svelte — 44 px left strip, 6 items plus the profile button, active marked by a bar
     plus filled icon; Alt+1…6 goes straight, arrows rove focus. Tooltips use native `title=`
     for now.
-->

<script lang="ts">
import { ui, persist, railItems } from "../lib/state.svelte";
import { matchesKey } from "../lib/keys";
import { MessageSquare, LibraryBig, CalendarClock, Bot, UsersRound, Settings } from "@lucide/svelte";
import ProfileButton from "./ProfileButton.svelte";
import { SETTINGS_RAILS } from "../lib/settings-parts";

// The same icon set as Teams (one design system).
const ICONS: Record<string, typeof MessageSquare> = {
  chats: MessageSquare, library: LibraryBig, jobs: CalendarClock,
  agents: Bot, team: UsersRound, settings: Settings,
};

function isActive(id: string) {
  return id === ui.rail || (id === "settings" && SETTINGS_RAILS.includes(ui.rail))
    || (id === "chats" && ui.rail === "projects");
}

const filledIcons: Record<string, string> = {
  chats: "▣", library: "▣", jobs: "◉", agents: "◆",
  team: "⧉", settings: "⚙",
};
function iconFor(item: (typeof railItems)[number]) {
  return isActive(item.id) ? (filledIcons[item.id] ?? item.icon) : item.icon;
}

function pick(id: string) {
  ui.rail = id;
  persist();
  if (typeof window !== "undefined") {
    const hash = "#/" + id;
    if (window.location.hash !== hash) window.location.hash = hash;
  }
}

function railKey(e: KeyboardEvent) {
  if (matchesKey(e, "Alt+1…6")) {
    const item = railItems[(Number(e.code.replace("Digit", "")) || Number(e.key)) - 1];
    if (item) { pick(item.id); e.preventDefault(); }
  }
  if (e.key === "ArrowDown" || e.key === "ArrowRight") {
    ui.railFocus = (ui.railFocus + 1) % railItems.length;
    (document.getElementById(`rail-${railItems[ui.railFocus].id}`) as HTMLAnchorElement)?.focus();
    e.preventDefault();
  }
  if (e.key === "ArrowUp" || e.key === "ArrowLeft") {
    ui.railFocus = (ui.railFocus - 1 + railItems.length) % railItems.length;
    (document.getElementById(`rail-${railItems[ui.railFocus].id}`) as HTMLAnchorElement)?.focus();
    e.preventDefault();
  }
}
</script>

<nav class="rail" aria-label="rail">
  <!-- The brand mark: a mouse shortcut to Chats, not a stop in the keyboard menu
       (Chats right below is the keyboard way there). -->
  <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
  <div class="rail-logo" title="Aura" onclick={() => pick("chats")}>
    <img src="./aura-logo-64.png" alt="Aura" />
  </div>
  {#each railItems as item, i}
    {@const Icon = ICONS[item.id]}
    <a id={`rail-${item.id}`} class="rail-item" href={"#/" + item.id}
       class:active={isActive(item.id)}
       tabindex={i === ui.railFocus ? 0 : -1}
       aria-current={isActive(item.id) ? "page" : undefined}
       aria-label={item.label}
       aria-keyshortcuts={`Alt+${item.key}`}
       onclick={(e) => { e.preventDefault(); pick(item.id); }}
       onkeydown={railKey}
       title={`${item.label} · Alt+${item.key}`}>
      <span class="ri" aria-hidden={true} data-icon-variant={isActive(item.id) ? "filled" : "outline"}>
        {#if Icon}<Icon size={18} strokeWidth={isActive(item.id) ? 2.25 : 1.75} />{:else}{iconFor(item)}{/if}
      </span>
    </a>
  {/each}
  <ProfileButton />
</nav>

<style>
.rail { background: transparent; display: flex; flex-direction: column; padding: 10px 0;
  gap: 4px; align-items: center; width: 60px; }
.rail-logo { cursor: pointer; width: 36px; height: 36px; display: grid; place-items: center; margin-bottom: 10px;
  border-radius: var(--r-card); }
.rail-logo img { width: 28px; height: 28px; object-fit: contain; }
.rail-logo:hover { background: var(--hover); }
.rail-item { position: relative; width: 40px; height: 40px; display: grid; place-items: center;
  border-radius: var(--r-card); color: var(--muted); text-decoration: none;
  transition: background var(--t-fast) var(--ease), color var(--t-fast) var(--ease); }
.rail-item:hover { color: var(--text); background: var(--hover); }
.rail-item.active { background: var(--press); color: var(--text); }
.rail-item.active::before { content: ""; position: absolute; left: -10px; top: 10px; bottom: 10px;
  width: 3px; border-radius: 0 3px 3px 0; background: var(--acc); }
.rail-item:focus-visible { outline: 2px solid var(--acc); outline-offset: 1px; }
#rail-settings { margin-top: auto; }
.rail > :global(.menuroot) { margin: 8px 0 4px; }
.ri { display: grid; place-items: center; }
</style>
