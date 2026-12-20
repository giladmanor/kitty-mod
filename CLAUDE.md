# kitty-mod

A Claude Code mod (function-hooks plugin) for images, video and pointer UI in the terminal. The brief is in `kitty-mod.md`.

## Layout
- `.claude-plugin/plugin.json`: manifest and `userConfig` options (`image`, `folder`, `brightness`, `blur`, `fade`, `interval`, `cycleCount`, `transition`).
- `.claude-plugin/marketplace.json`: makes this repo installable with `/plugin install kitty-mod --marketplace giladmanor/kitty-mod`.
- `hooks/hooks.json` → `hooks/register.tsx`: the hooks module (orchestration only).
- `scripts/kitty_bg.py`: the renderer. Writes kitty graphics commands to Claude Code's tty (found via `CLAUDE_PID`); `show IMAGE [--brightness n] [--blur n] [--fade s] [--transition name]`, `refresh`, `clear`; `transitions` and `list DIR [--recursive]` need no pid. Needs `ffmpeg`, `python3`.
- `background-images/`: sample photos, committed (the owner's own).
- `.claude-plugin/types/` is written by the engine; never edit or commit it.

## Current features
- Background image via the kitty protocol at `Z_INDEX = -1073741825` (under cell backgrounds, so the selection highlight shows; `z=-1` hid it), cover-cropped + blurred (`gblur`) + dimmed by ffmpeg into raw RGB cached in `CLAUDE_PLUGIN_DATA/kitty` (pruned to `CACHE_BYTES`, 48 MB, newest first).
- Cross-fade: ffmpeg `xfade` frames (raw RGB), 15 fps, image ids 4242/4243 alternate so each frame replaces the last without a gap.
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
- `claude plugin validate .`
- Type-check: TypeScript (latest) with the tsconfig from the header of the engine's `claude-code.d.ts`, including `.claude-plugin/types` and `hooks`.
- Developing: `claude --plugin-dir .`, or the hot-reloading mods folder.
