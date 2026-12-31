<script lang="ts">
  import { fetchApi } from "../lib/api";
  import { parse, type MdNode } from "$lib/markdown";

  // Spike renderer: walks the neutralised tree and draws our own components only. Text and
  // element nodes only, never raw markup.
  let { src }: { src: string } = $props();
  const tree = $derived(parse(src));

  function textOf(n: MdNode): string {
    if (n.value != null) return n.value;
    return (n.children ?? []).map(textOf).join("");
  }

  function swallow(e: MouseEvent) {
    e.preventDefault();
  }
  function openLink(e: MouseEvent, url: string) {
    e.preventDefault();
    if (typeof fetch !== "undefined") {
      void fetchApi("/api/v1/open-link", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Aura-App": "1" },
        body: JSON.stringify({ url }),
      });
    }
  }
</script>

{#snippet node(n: MdNode)}
  {#if n.type === "paragraph"}
    <p>{#each n.children ?? [] as c}{@render node(c)}{/each}</p>
  {:else if n.type === "heading"}
    {#if n.depth === 1}<h1>{@render kids(n)}</h1>
    {:else if n.depth === 2}<h2>{@render kids(n)}</h2>
    {:else if n.depth === 3}<h3>{@render kids(n)}</h3>
    {:else}<h4>{@render kids(n)}</h4>{/if}
  {:else if n.type === "strong"}
    <strong>{@render kids(n)}</strong>
  {:else if n.type === "emphasis"}
    <em>{@render kids(n)}</em>
  {:else if n.type === "delete"}
    <s>{@render kids(n)}</s>
  {:else if n.type === "inlineCode"}
    <code class="mono">{n.value}</code>
  {:else if n.type === "code"}
    <pre class="mono"><code>{n.value}</code></pre>
  {:else if n.type === "list"}
    {#if n.ordered}<ol start={n.start != null && n.start !== 1 ? n.start : undefined}>{@render kids(n)}</ol>{:else}<ul>{@render kids(n)}</ul>{/if}
  {:else if n.type === "listItem"}
    <li>
      {#if n.checked != null}
        <input type="checkbox" disabled checked={n.checked}
               aria-label={`${n.checked ? "Completed" : "Incomplete"} task: ${textOf(n)}`} />
      {/if}
      {@render kids(n)}
    </li>
  {:else if n.type === "blockquote"}
    <blockquote>{@render kids(n)}</blockquote>
  {:else if n.type === "table"}
    <div class="table-wrap">
      <table>
        <tbody>
          {#each n.children ?? [] as row, r}
            <tr>
              {#each row.children ?? [] as cell, c}
                {@const side = n.align?.[c] === "right" ? "right" : undefined}
                {#if r === 0}<th class={side}>{@render kids(cell)}</th>{:else}<td class={side}>{@render kids(cell)}</td>{/if}
              {/each}
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {:else if n.type === "thematicBreak"}
    <hr />
  {:else if n.type === "break"}
    <br />
  {:else if n.type === "link"}
    <a href={n.url} title={n.url} onclick={(e) => openLink(e, n.url ?? "")}>{@render kids(n)}</a>
    {#if textOf(n) !== n.url}<span class="muted"> ({n.url})</span>{/if}
  {:else if n.type === "image"}
    <img src={n.url} alt={n.alt ?? ""} class="md-img" />
  {:else}
    {n.value ?? textOf(n)}
  {/if}
{/snippet}

{#snippet kids(n: MdNode)}
  {#each n.children ?? [] as c}{@render node(c)}{/each}
{/snippet}

<div>
  {#each tree.children ?? [] as c}
    {@render node(c)}
  {/each}
</div>
