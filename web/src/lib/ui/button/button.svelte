<script lang="ts">
  import { Button } from "bits-ui";
  import type { Snippet } from "svelte";

  let { children, ...rest }: { children: Snippet } & Record<string, unknown> = $props();
</script>

<Button.Root {...rest} class="btn-primary">
  {@render children()}
</Button.Root>
