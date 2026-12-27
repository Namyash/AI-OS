# components

Presentational React components shared across the shell: `AppHeader` (product name and how the model is),
`StatusBar` (backend and browser connection state), `StartingView` (the page until the backend has answered), `PageLayout` (the frame of a page on a pane: title,
content that scrolls, buttons that stay), `ScrollArea` (what a pane holds, when it can be more than fits), `StateMark` (the
status glyph whose shape, not colour, carries the meaning), `Icon` (line drawings next to words that say the same) and `Orb`
(the glass sphere that stands for the assistant). `formatSize` writes a number of bytes as a person reads it. They receive plain props and perform no I/O. They import only from `components/` and `hooks/`, never
from `features/`; `tests/architecture.test.ts` enforces it.
