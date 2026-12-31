export type Appearance = {
  theme: string;
  contrast: boolean;
  motionReduced: boolean;
  colourBlind?: boolean;
  screenReader?: string;
};

/** Apply the shell's existing state to the same root read by theme/tokens.css. */
export function applyAppearance(root: HTMLElement, value: Appearance): void {
  if (value.theme === "light" || value.theme === "dark") {
    root.dataset.theme = value.theme;
  } else {
    root.removeAttribute("data-theme");
  }
  // One design system with Teams: light is the Soft look, dark is Graphite.
  const dark = value.theme === "dark" || (value.theme !== "light"
    && typeof matchMedia === "function" && matchMedia("(prefers-color-scheme: dark)").matches);
  root.dataset.look = dark ? (root.dataset.look === "ink" ? "ink" : "graphite") : "soft";
  if (value.contrast) root.dataset.contrast = "more";
  else root.removeAttribute("data-contrast");
  if (value.motionReduced) root.dataset.motion = "reduced";
  else root.removeAttribute("data-motion");
  if (value.colourBlind) root.dataset.vision = "colour-blind";
  else root.removeAttribute("data-vision");
  if (value.screenReader && value.screenReader !== "off") root.dataset.access = value.screenReader;
  else root.removeAttribute("data-access");
}
