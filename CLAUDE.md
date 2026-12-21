# kitty-mod

A Claude Code mod (function-hooks plugin) for images, video and pointer UI in the terminal. The brief is in `kitty-mod.md`.

## Layout
- `.claude-plugin/plugin.json`: manifest and `userConfig` options (`image`, `folder`, `brightness`, `blur`, `fade`, `interval`, `cycleCount`, `transition`, `gauge`).
- `.claude-plugin/marketplace.json`: makes this repo installable with `/plugin install kitty-mod --marketplace giladmanor/kitty-mod`.
- `hooks/hooks.json` → `hooks/register.tsx`: the hooks module (orchestration only).
- `scripts/kitty_bg.py`: the renderer. Writes kitty graphics commands to Claude Code's tty (found via `CLAUDE_PID`); `show IMAGE [--brightness n] [--blur n] [--fade s] [--transition name]`, `refresh`, `clear`, `overlay TEMPLATE.svg --slot name --set k=v --from k=v --seconds s --size --margin --margin-x --corner [--breathe KEY --period s --loop-fps n]` / `overlay --slot name --clear`; `transitions` and `list DIR [--recursive]` need no pid. Needs `ffmpeg`, `rsvg-convert` (librsvg) for overlays, `python3`. `--tty` overrides the terminal (tests).
- `background-images/`: sample photos, committed (the owner's own).
- `overlays/`: SVG overlay templates (`tokens.svg`, the fuel gauges; `context.svg`, the temperature gauge), named by the event they show; double-brace Python expressions over `--set` values are filled in by the helper.
- `.claude-plugin/types/` is written by the engine; never edit or commit it.

## Current features
- Gauges (`GAUGES` in register.tsx): "Session" (`five_hour`) in the corner and "Weekly" (`seven_day`) to its left, both `overlays/tokens.svg` (`label`, `level` = left, `reset`; a gold "T" token coin drawn right of the label, placed by `len(label)`); then "Context", `overlays/context.svg` (temperature style, `level` = `context.percent`, `info` = `124k / 200k`, `breath`), breathing red past 75% (`breatheAbove`). Breathing: the helper's `--breathe KEY` sends one cycle to the terminal once (`a=t`, ids `[2:]` of the slot's block) and spawns `kitty_bg.py loop --slot` (pid in `loop-<slot>.pid`), which only re-places (`a=p`, `d=i`); stopped by the slot's next overlay or clear (which free its frames), by `clear`, or when the Claude pid is gone; `stop_loop` checks the pid is our loop before killing. All at `OVERLAY_Z = -1073741830` (above the background, below cell backgrounds), 150 px, 50 px from top/right, 20 px gap. Each is an overlay slot (`--slot`) with a block of 64 image ids from 4300 (`slots.json`); `overlay-<slot>.json` keeps the id holding its last frame (re-placed by `refresh` with no pixels sent, removed by `clear`). Level = 100 − `percentUsed` from `session.measure`, `reset` from `resetsAt`, redrawn on change and every 30 s; readings kept in `kitty/gauges.json`. Switched by `add kitty tokens gauge` / `remove kitty token gauge` (also hide/show the gauge), saved in the `gauge` option. The helper tints coloured circle/square emoji (`EMOJI_TINTS`), since librsvg draws emoji in one colour. A failed render stops drawing with its message in `gaugeError` (one toast); `show the gauge` (even when on) clears it, restarts the gauges and answers with `gaugeStatus` (the error, or "after the first reply"). The context gauge (`contextGauge`) uses `percent`, else tokens/window, else waits at empty ("—") until measured. Template expressions go through `evaluate` (an AST walker: numbers, text, arithmetic, comparisons, if-else, `TEMPLATE_FUNCTIONS`); never `eval`.
- Background image via the kitty protocol at `Z_INDEX = -1073741900` (under cell backgrounds, so the selection highlight shows; `z=-1` hid it; overlays go between it and −1073741824), cover-cropped + blurred (`gblur`) + dimmed by ffmpeg into raw RGB cached in `CLAUDE_PLUGIN_DATA/kitty` (pruned to `CACHE_BYTES`, 48 MB, newest first).
- Transport: no pixel files. Every image goes through POSIX shared memory (`Terminal.transmit`, `t=s`, names `/kmod-<16 hex>`, created O_EXCL 0600; the terminal unlinks them, `Terminal.close` unlinks leftovers after `KITTY_MOD_SHM_WAIT`), or inline base64 chunks with `KITTY_MOD_TRANSPORT=direct`. Every command has `q=2`. The only files: `img-*.rgb` stills cache, JSON state, loop pid files.
- Cross-fade: ffmpeg `xfade` frames (raw RGB) streamed from its stdout, 15 fps, image ids 4242/4243 alternate so each frame replaces the last without a gap.
- Prompt commands in `prompt.submit` (answered with `{ drop }`, never reach the model): `change background|wallpaper to <path>` (only path-like targets: `/`, `~`, or an image extension), `... to a random image`, `cycle backgrounds [folder] [recursively]`, `shuffle backgrounds …` (whole folder, reshuffled each round; `CycleSpec.shuffle`), `cycle every <n> seconds`, `stop cycling`, brightness/blur levels (`parseLevel`: `dim|brighten the background`, `background brightness <n>`, `blur the background [more|less]`, `unblur the background`; re-shown with a short fade, then saved with `$.config.set`), `use the <name> transition`, `list transitions`.
- Transitions: the helper is the one list (`BUILTIN` xfade names + `CUSTOM` xfade expressions). A known name is saved with `$.config.set` on the `kitty-mod….transition` row. An unknown name is passed to the model with context asking it to add an entry to `CUSTOM` in `scripts/kitty_bg.py`, update README.md, and set the option. When asked for a new transition: add it to `CUSTOM` (an xfade `custom` expression, or extend `xfade_args` for multi-filter effects), test it with the helper, update README.md, commit.
- Start/reload: `session.start` runs `refresh` first (the helper's `state.json` remembers the last image, kept by `clear`), and shows the default only when nothing was shown before. Editing the mod reloads it, which re-runs `session.start`.
- Cycling survives reloads: the cycle (images, index) is kept in `CLAUDE_PLUGIN_DATA/kitty/cycle.json` and resumed in `session.start`; removed on stop and `session.end`. Saving an option (`$.config.set`) reloads the mod.
- Resize: the `Underlay` render hook draws nothing but reads the window size and triggers `refresh`.
- The old cell-based (`Raster` quadrant/half/braille) renderer was removed in 0.2.0 by request; it is in git history (commit 21ed76e).

## Validator rule
- `$` may only be passed to functions declared at the top level of the module (not closures inside `register`).

## Rules
- The test image in the repo root is not licensed: it is gitignored. Never commit images in the repo root. `background-images/` is committed.
- Keep README.md up to date with every feature: brief, screenshots (`docs/screenshots/`), installation, configuration.
- The module itself can't reach the terminal; all kitty graphics writes go through `scripts/kitty_bg.py`, each placement as one write wrapped in cursor save/restore.

## Checking
- `python3 -m unittest discover -s tests -v` (helper safety/performance against a pty; prompt parser via node)
- `claude plugin validate .`
- Type-check: TypeScript (latest) with the tsconfig from the header of the engine's `claude-code.d.ts`, including `.claude-plugin/types` and `hooks`.
- Developing: `claude --plugin-dir .`, or the hot-reloading mods folder.
