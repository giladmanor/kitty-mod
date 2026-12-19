# kitty-mod

A Claude Code mod (function-hooks plugin) for images, video and pointer UI in the terminal. The brief is in `kitty-mod.md`.

## Layout
- `.claude-plugin/plugin.json`: manifest and `userConfig` options (`image`, `brightness`).
- `.claude-plugin/marketplace.json`: makes this repo installable with `/plugin install kitty-mod --marketplace giladmanor/kitty-mod`.
- `hooks/hooks.json` → `hooks/register.tsx`: the hooks module.
- `.claude-plugin/types/` is written by the engine; never edit or commit it.

## Current features
- Background watermark: `ui.render` on `Underlay` (terminal fullscreen layout only) draws a window-sized `Raster` of `▀` cells. The image is decoded with `sips`/`ffmpeg`/`magick` to BMP in `CLAUDE_PLUGIN_DATA`, parsed in-module, cover-cropped, dimmed, median-cut to 32 colours (the Raster paints at most 1024 colour pairs).

## Rules
- The test image in the repo root is not licensed: it is gitignored. Never commit images in the repo root.
- Keep README.md up to date with every feature: brief, screenshots (`docs/screenshots/`), installation, configuration.
- A mod must not write kitty graphics escape codes itself; use `Image`, `Raster` and `$.ui.blit`.

## Checking
- `claude plugin validate .`
- Type-check: TypeScript (latest) with the tsconfig from the header of the engine's `claude-code.d.ts`, including `.claude-plugin/types` and `hooks`.
- Developing: `claude --plugin-dir .`, or the hot-reloading mods folder.
