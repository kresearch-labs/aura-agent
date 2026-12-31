# bits-ui 2.24.1 compatibility patch

`Command.GroupItems` and `Command.Item` have literal outer `style="display: contents;"` wrappers in this exact package version. They trigger the application's strict `style-src 'self'` CSP when the command groups render.

The patch changes only those wrappers to `bits-command-group-items-wrapper` and `bits-command-item-wrapper` classes. `web/src/shell/Palette.svelte` supplies `display: contents` through its external stylesheet, preserving the intended layout without weakening CSP.

The exact-version registration is in `package.json`. Run `pnpm install` after changing this patch; do not rely on edits under `node_modules`. The package-manager workflow is documented at https://pnpm.io/10.x/cli/patch.
