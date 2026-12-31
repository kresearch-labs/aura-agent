<!-- The highlighter is a singleton (lazy); each highlight maps Shiki's scopes onto Aura's live
     light/dark token palette (including accessibility variants). Tokens come from Shiki
     `codeToTokens`; copy always uses the clean source.
-->

<script lang="ts">
import { createHighlighterCore } from "shiki/core";
import { createJavaScriptRegexEngine } from "shiki/engine/javascript";
import type { HighlighterCore } from "shiki";
import githubDark from "shiki/themes/github-dark.mjs";
import githubLight from "shiki/themes/github-light.mjs";

let { code = "", lang = "text" }: { code?: string; lang?: string } = $props();

type Token = { content: string; color?: string };
let ready = $state(false);
let colored = $state<Token[][]>([]);

const THEMES = { dark: "aura-dark", light: "aura-light" } as const;
let themeName = $state<string>(THEMES.light);

type ShikiTheme = typeof githubLight & { name: string; tokenColors?: any[]; tokenSettings?: any[]; settings?: any[] };
const auraThemes = new Map<string, ShikiTheme>();

function auraTheme(dark: boolean): ShikiTheme {
  // Resolve the shared tokens at tokenisation time. Unlike fixed editor themes,
  // this also honours Aura's high-contrast and colour-blind variants.
  const css = getComputedStyle(document.documentElement);
  const token = (name: string, fallback: string) => css.getPropertyValue(name).trim() || fallback;
  const palette = {
    text: token("--text", dark ? "#e6eef5" : "#0e1620"),
    muted: token("--muted", dark ? "#7f8c99" : "#5b6875"),
    accent: token("--accent", dark ? "#5ee7ff" : "#0e7490"),
    mark: token("--mark", dark ? "#5ee7ff" : "#0891b2"),
    ok: token("--ok", dark ? "#4ade80" : "#15803d"),
    err: token("--err", dark ? "#f87171" : "#b91c1c"),
    warn: token("--warn", dark ? "#f5c26b" : "#a16207"),
    raised: token("--raised", dark ? "#121821" : "#e9f0f5"),
  };
  const name = `${dark ? THEMES.dark : THEMES.light}-${Object.values(palette).join("-")}`;
  const cached = auraThemes.get(name);
  if (cached) return cached;
  const base = dark ? githubDark : githubLight;
  const theme = JSON.parse(JSON.stringify(base)) as ShikiTheme;
  theme.name = name;
  theme.displayName = dark ? "Aura dark" : "Aura light";
  theme.colors = { ...theme.colors, "editor.background": palette.raised, "editor.foreground": palette.text };
  const rules = [
    [/comment/i, palette.muted],
    [/string|attribute/i, palette.ok],
    [/invalid|illegal/i, palette.err],
    [/constant|number|entity\.name\.type|support/i, palette.warn],
    [/keyword|storage|operator/i, palette.accent],
    [/entity|variable|function/i, palette.mark],
  ] as const;
  const apply = (entry: any) => {
    const settings = entry.settings ??= {};
    const scopes = Array.isArray(entry.scope) ? entry.scope : [entry.scope ?? ""];
    const rule = rules.find(([pattern]) => scopes.some((scope: string) => pattern.test(scope)));
    settings.foreground = rule?.[1] ?? palette.text;
    delete settings.background;
  };
  for (const entry of theme.tokenColors ?? []) apply(entry);
  for (const settings of theme.tokenSettings ?? []) apply(settings);
  // Some Shiki versions expose the normalised rules as `settings` as well.
  for (const settings of theme.settings ?? []) if (settings.scope) apply(settings);
  auraThemes.set(name, theme);
  return theme;
}

let hlPromise: Promise<HighlighterCore> | null = null;
function getHighlighter() {
  if (!hlPromise) {
    hlPromise = createHighlighterCore({
      themes: [],
      langs: [
        import("shiki/langs/python.mjs"), import("shiki/langs/typescript.mjs"),
        import("shiki/langs/json.mjs"), import("shiki/langs/bash.mjs"),
        import("shiki/langs/diff.mjs"), import("shiki/langs/yaml.mjs"),
        import("shiki/langs/toml.mjs"), import("shiki/langs/markdown.mjs"),
        import("shiki/langs/html.mjs"), import("shiki/langs/css.mjs"),
        import("shiki/langs/javascript.mjs"), import("shiki/langs/sql.mjs"),
      ],
      engine: createJavaScriptRegexEngine(),
    });
  }
  return hlPromise;
}

async function colour(src: string, lg: string, dark: boolean) {
  const theme = auraTheme(dark);
  try {
    const h = await getHighlighter();
    await h.loadTheme(theme);
    const out = h.codeToTokens(src, { lang: lg as any, theme: theme.name });
    colored = out.tokens as unknown as Token[][];
  } catch {
    colored = src.split("\n").map((l) => [{ content: l }]);
  }
  ready = true;
}

$effect(() => {
  const dark = document.documentElement.dataset.theme === "dark";
  themeName = dark ? THEMES.dark : THEMES.light;
  void colour(code, lang, dark);
});

function copy() {
  if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
    void navigator.clipboard.writeText(code);
  }
}
</script>

<div class="codeblock" data-code-theme={themeName}>
  <div class="cblock-head">
    <span class="clabel mono">{lang}</span>
    <button class="ccopy mono" onclick={copy} aria-label="copy the code">copy</button>
  </div>
  {#if ready}
    <pre class="cblock-pre"><code>{#each colored as line}{#each line as t}{#if t.color}<span style:color={t.color}>{t.content}</span>{:else}{t.content}{/if}{/each}<br />{/each}</code></pre>
  {:else}
    <pre class="cblock-pre"><code>{code}</code></pre>
  {/if}
</div>

<style>
.codeblock { border: 1px solid var(--line); border-radius: 6px; background: var(--raised);
  margin: 8px 0; }
.cblock-head { display: flex; justify-content: space-between; align-items: center;
  padding: 4px 10px; border-bottom: 1px solid var(--line); color: var(--muted); font-size: 11.5px; }
.cblock-pre { padding: 8px 12px; overflow-x: auto; margin: 0; }
.cblock-pre code { font-family: var(--font-mono); font-size: 12.5px; white-space: pre; }
.clabel { text-transform: lowercase; }
.ccopy { background: none; border: none; color: var(--accent); cursor: pointer; padding: 0 4px; }
.ccopy:hover { text-decoration: underline; }
</style>
