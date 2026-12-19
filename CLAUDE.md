# kitty-mod

A Claude Code mod (function-hooks plugin) for images, video and pointer UI in the terminal. The brief is in `kitty-mod.md`.

## Layout
- `.claude-plugin/plugin.json`: manifest and `userConfig` options (`image`, `brightness`, `resolution`).
- `.claude-plugin/marketplace.json`: makes this repo installable with `/plugin install kitty-mod --marketplace giladmanor/kitty-mod`.
- `hooks/hooks.json` → `hooks/register.tsx`: the hooks module.
- `.claude-plugin/types/` is written by the engine; never edit or commit it.

## Current features
- Background watermark: `ui.render` on `Underlay` (terminal fullscreen layout only) draws a window-sized `Raster`. Default `quadrant` mode: 2x2 pixels per cell via the best two-colour quadrant glyph; `half` mode: `▀` 1x2; `braille` mode: 2x4 dots, pixels split by brightness, bright group as dots. The image is decoded with `sips`/`ffmpeg`/`magick` to BMP (max side 1400, under the 4 MiB `$.fs.read` limit) in `CLAUDE_PLUGIN_DATA`, parsed in-module, cover-cropped, dimmed, median-cut (from a 6000-pixel sample) to the largest palette of 128/96/64/48/32 whose fg/bg pairs fit the Raster's 1024. Build cost ~30-50 ms per window size; cached per size.

## Rules
- The test image in the repo root is not licensed: it is gitignored. Never commit images in the repo root.
- Keep README.md up to date with every feature: brief, screenshots (`docs/screenshots/`), installation, configuration.
- A mod must not write kitty graphics escape codes itself; use `Image`, `Raster` and `$.ui.blit`.

## Checking
- `claude plugin validate .`
- Type-check: TypeScript (latest) with the tsconfig from the header of the engine's `claude-code.d.ts`, including `.claude-plugin/types` and `hooks`.
- Developing: `claude --plugin-dir .`, or the hot-reloading mods folder.
