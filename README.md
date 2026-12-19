# kitty-mod

A [Claude Code](https://claude.com/claude-code) mod for images, video and pointer-driven UI in the terminal.

It is built on Claude Code's mod API (`Raster`, `Image`, `$.ui.blit`, `Client` pointer events) and targets terminals that speak the kitty graphics protocol, such as Ghostty and kitty.

## Features

- **Background image** (available now): a full-resolution picture behind the chat, drawn with the kitty graphics protocol under the text, cropped to fill the window and dimmed so text stays readable. It stays fixed while the conversation scrolls, and is re-sent when the window is resized.
- **Change it by asking** (available now): type one of these at the prompt. The mod handles it; it is not sent to the model.
  - `change background to <image path>` or `change wallpaper to <image path>`
  - `change the background image to a random image from the background-images/`
  - `cycle backgrounds`: goes through the first 3 images of the images folder, one every 5 seconds
  - `stop cycling`
- **Cross-fades** (available now): each change fades the new image in over the old one (1.5 s by default).
- **Images** (planned): images floating over or beside the chat.
- **Video / streaming** (planned): frames swapped in place.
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

- A terminal that supports the kitty graphics protocol: Ghostty or kitty.
- `ffmpeg` (`brew install ffmpeg`) and `python3` on the `PATH`.
- Claude Code 2.1.353 or newer. Resizes are picked up in the fullscreen layout (the default outside tmux).

### Running from a clone

```
git clone https://github.com/giladmanor/kitty-mod.git
claude --plugin-dir ./kitty-mod
```

## Configuration

The mod's options appear in Claude Code's config menu (`/config`), or under `pluginConfigs.kitty-mod` in settings:

| Option | Default | Meaning |
| --- | --- | --- |
| `image` | empty | The starting background image, absolute or relative to the mod's folder. Empty: the first image in the mod's folder, else the first in the images folder. |
| `folder` | `background-images` | Folder of images for "random" and "cycle backgrounds", absolute or relative to the mod's folder. |
| `brightness` | `35` | Background brightness, 0 to 100. Lower keeps text easier to read. |
| `fade` | `1.5` | Cross-fade duration in seconds; `0` switches at once. |
| `interval` | `5` | Seconds between images while cycling. |
| `cycleCount` | `3` | How many images, from the start of the folder (by name), cycling goes through. |

No images ship with the mod: put your own in `background-images/` (it is git-ignored), or point `image`/`folder` elsewhere.

## How it works

Claude Code has no element that draws a real image under its text, so the mod runs a small helper, [`scripts/kitty_bg.py`](scripts/kitty_bg.py), that writes kitty graphics commands straight to Claude Code's terminal. It finds the terminal from Claude Code's process id and reads the window's size in pixels. With `ffmpeg` it scales the image to cover the window, crops the centre and dims it, then stores the result as raw RGB. It places that at the top-left cell, scaled to the whole window, at `z=-1`, which draws it under the text. Each placement is one write: save the cursor, place, restore the cursor.

A cross-fade is a run of frames blended by `ffmpeg`'s `xfade` filter (about 0.15 s to make 23 frames at 1600×1200), sent at 15 frames a second. Each frame takes over from the last under a second image id, so there is no blank frame in between.

The module ([`hooks/register.tsx`](hooks/register.tsx)) decides what to show and when: the starting image when the session starts, the same image again when the fullscreen layout reports a new window size, and the prompt commands above. It clears the image when the session ends.

## License

[MIT](LICENSE)
