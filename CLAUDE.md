# kitty-mod

A Claude Code mod (function-hooks plugin) for images, video and pointer UI in the terminal. The brief is in `kitty-mod.md`.

## Layout
- `.claude-plugin/plugin.json`: manifest and `userConfig` options (`image`, `folder`, `brightness`, `fade`, `interval`, `cycleCount`).
- `.claude-plugin/marketplace.json`: makes this repo installable with `/plugin install kitty-mod --marketplace giladmanor/kitty-mod`.
- `hooks/hooks.json` → `hooks/register.tsx`: the hooks module (orchestration only).
- `scripts/kitty_bg.py`: the renderer. Writes kitty graphics commands to Claude Code's tty (found via `CLAUDE_PID`); `show IMAGE [--fade s]`, `refresh`, `clear`. Needs `ffmpeg`, `python3`.
- `background-images/`: local images, git-ignored (not licensed).
- `.claude-plugin/types/` is written by the engine; never edit or commit it.

## Current features
- Background image via the kitty protocol (`z=-1`, under text), cover-cropped + dimmed by ffmpeg into raw RGB cached in `CLAUDE_PLUGIN_DATA/kitty`.
- Cross-fade: ffmpeg `xfade` frames (raw RGB), 15 fps, image ids 4242/4243 alternate so each frame replaces the last without a gap.
- Prompt commands in `prompt.submit` (answered with `{ drop }`, never reach the model): `change background|wallpaper to <path>` (only path-like targets: `/`, `~`, or an image extension), `... to a random image`, `cycle backgrounds`, `stop cycling`.
- Resize: the `Underlay` render hook draws nothing but reads the window size and triggers `refresh`.
- The old cell-based (`Raster` quadrant/half/braille) renderer was removed in 0.2.0 by request; it is in git history (commit 21ed76e).

## Validator rule
- `$` may only be passed to functions declared at the top level of the module (not closures inside `register`).

## Rules
- The test image in the repo root is not licensed: it is gitignored. Never commit images in the repo root.
- Keep README.md up to date with every feature: brief, screenshots (`docs/screenshots/`), installation, configuration.
- The module itself can't reach the terminal; all kitty graphics writes go through `scripts/kitty_bg.py`, each placement as one write wrapped in cursor save/restore.

## Checking
- `claude plugin validate .`
- Type-check: TypeScript (latest) with the tsconfig from the header of the engine's `claude-code.d.ts`, including `.claude-plugin/types` and `hooks`.
- Developing: `claude --plugin-dir .`, or the hot-reloading mods folder.
