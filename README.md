# kitty-mod

A [Claude Code](https://claude.com/claude-code) mod for images, video and pointer-driven UI in the terminal.

It is built on Claude Code's mod API (`Raster`, `Image`, `$.ui.blit`, `Client` pointer events) and targets terminals that speak the kitty graphics protocol, such as Ghostty and kitty.

## Features

- **Background watermark** (available now): a picture painted behind the chat, cropped to fill the window, dimmed so text stays readable. It is fixed to the window and does not scroll with the conversation.
- **Images** (planned): images floating over or beside the chat.
- **Video / streaming** (planned): frames swapped in place with `$.ui.blit`.
- **Pointer UI** (planned): clicks and mouse movement over an image, with sub-cell positions.

## Screenshots

_Coming soon._ Screenshots will live in [`docs/screenshots/`](docs/screenshots/).

## Installation

At the prompt of a Claude Code terminal session:

```
/plugin install kitty-mod --marketplace giladmanor/kitty-mod
```

Answer `y` to add the marketplace, then choose a scope (user scope is first; press Enter).

From a shell:

```
claude plugin install kitty-mod --marketplace giladmanor/kitty-mod
```

### Requirements

- Claude Code 2.1.353 or newer, in its **fullscreen layout** (the default outside tmux; it is off when `CLAUDE_CODE_NO_FLICKER=0`). The background layer is drawn only there.
- A truecolor terminal. Ghostty or kitty recommended.
- An image decoder on the host: `sips` (built into macOS), or `ffmpeg`, or ImageMagick (`magick`).

### Running from a clone

```
git clone https://github.com/giladmanor/kitty-mod.git
claude --plugin-dir ./kitty-mod
```

## Configuration

The mod's options appear in Claude Code's config menu (`/config`), or under `pluginConfigs.kitty-mod` in settings:

| Option | Default | Meaning |
| --- | --- | --- |
| `image` | empty | Path to the background image, absolute or relative to the mod's folder. Empty uses the first `.jpg`/`.png` in the mod's folder. |
| `brightness` | `35` | Watermark brightness, 0 to 100. Lower keeps text easier to read. |
| `resolution` | `quadrant` | `quadrant`: 2×2 pixels per text cell (sharpest solid). `half`: 1×2 pixels per cell. `braille`: 2×4 dots per cell (finer detail, dotted texture). |

No image ships with the mod: set `image`, or drop your own picture into the mod's folder.

## How it works

The watermark is painted into Claude Code's `Underlay` layer, which lies under the fullscreen interface, is the size of the window and does not move when the chat scrolls. The image is decoded once by a host tool into a BMP, then cover-cropped to the window, dimmed, and drawn as block-glyph cells. In the default `quadrant` resolution each text cell holds 2×2 pixels: of the 16 quadrant glyphs (`▘▝▀▖▌▞▛…`) the mod picks the two-colour split that best matches those pixels, so the picture has twice the window's columns and rows. Colours come from a median-cut palette of up to 128 colours, the richest that keeps the colour pairs within the 1024 the terminal layer paints at once. It is redrawn when the window is resized. Claude Code's own text always wins: a cell holding text, a border or a fill shows the interface, not the picture.

## License

[MIT](LICENSE)
