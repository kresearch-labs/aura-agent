# Keyboard shortcuts (Aura 0.3.x)

Generated from `SHORTCUTS` in `src/aura_agent/tui/app.py` — the same
table `/keys` renders. One source; the test at
`tests/test_keybindings_doc.py` keeps this file and that table in step.

| Keys | What they do |
|---|---|
| Enter | send · while Aura works: it reads your message at its next step |
| Ctrl+Enter | while Aura works: stop this step and read your message now |
| Shift+Enter · Alt+Enter · Ctrl+J | new line (or end a line with \) |
| Esc · Ctrl+C | stop the task — what you typed meanwhile comes back to the box, not sent |
| Esc | stop the task · close a menu |
| Esc Esc | empty box: edit an earlier message · text: clear it |
| Shift+Tab · Alt+M | how often Aura asks first (and plan mode) |
| Tab | complete / commands, @ files |
| ↑ ↓ | move in the box, then history (typed text = prefix search) |
| Ctrl+R | search everything you typed before |
| Ctrl+O | full output and diffs on/off |
| Ctrl+T | show/hide the plan |
| Ctrl+G | write the message in your editor |
| Alt+P | the model picker |
| Alt+V | attach the clipboard's image (or drag the file in) |
| Ctrl+S | park the draft / bring it back |
| Ctrl+A/E · Alt+B/F | line start/end · word back/forward |
| Ctrl+K/U/W · Ctrl+Y · Alt+Y | cut to end/start/word · paste the cut · cycle the cuts |
| Ctrl+_ | undo typing |
| Ctrl+L | redraw the screen |
| Ctrl+C | stop · clear · twice to quit |
| Ctrl+D | quit (empty box, twice) |
| ? | empty box: this shortcut sheet |
| !command | run a shell command yourself; Aura sees the output |
| @file | add a file to the message |
| / | commands — /help lists them |

Also alive: mouse wheel scrolls, click-drag selects text in
fullscreen, Del/PageUp/PageDown/Home/End move the caret, and digit
keys 1-9 pick answers in menus. Vim mode (`/vim`) adds its own
motions — /vim on lists them.
