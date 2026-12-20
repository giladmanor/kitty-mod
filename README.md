# kitty-mod

A [Claude Code](https://claude.com/claude-code) mod for images, video and pointer-driven UI in the terminal.

It is built on Claude Code's mod API (`Raster`, `Image`, `$.ui.blit`, `Client` pointer events) and targets terminals that speak the kitty graphics protocol, such as Ghostty and kitty.

## Features

- **Background image** (available now): a full-resolution picture behind the chat, drawn with the kitty graphics protocol under the text and the cells' background colours (so text selection and coloured rows stay visible), cropped to fill the window, dimmed (and optionally blurred) so text stays readable. It stays fixed while the conversation scrolls, and is re-sent when the window is resized.
- **Change it by asking** (available now): type one of these at the prompt. The mod handles it itself; it is not sent to the model.
  - `change background to <image path>` or `change wallpaper to <image path>`
  - `change the background image to a random choice from background-images/`, or just `switch to another image` / `next background`
  - `cycle backgrounds`: the first 3 images of the images folder, one every 15 seconds
  - `cycle backgrounds <folder>`: every image in that folder; add `recursively` to include its subfolders
  - `cycle every <n> seconds` (or `set the cycle interval to <n>`): changes the pace, also while cycling, and saves it in the `interval` option
  - `shuffle backgrounds [<folder>] [recursively]` (or `cycle backgrounds … shuffled` / `in random order`): the whole folder in a random order, reshuffled every round
  - `stop cycling`
  - `dim the background` / `brighten the background` / `make the wallpaper darker|brighter`: steps of 10; `background brightness <n>` sets it (0 to 100). Saved in the `brightness` option
  - `blur the background [more|less]`: steps of 6; `background blur <n>` sets it (0 to 50); `unblur the background` or `no background blur` removes it. Saved in the `blur` option
- **Transitions** (available now): each change blends the new image in over the old one, a 1.5 s fade by default.
  - `use the <name> transition` or `set transition to <name>` saves the choice in the mod's `transition` option
  - `list transitions` shows them all: `none`, `fade`, `fadeblack`, `fadewhite`, `dissolve`, `pixelize`, `radial`, `circleopen`, `wipeleft`, `slideleft`, `smoothleft`, `zoomin` and the rest of ffmpeg's `xfade` transitions
  - Ask for one the mod does not have yet and the request goes to Claude, which adds it to the mod (`CUSTOM` in `scripts/kitty_bg.py`) and sets it. After that the mod handles it alone.
- **Token gauges** (available now): three gauges in the top-right corner (150×150 px each, 50 px from the top and right edges, 20 px apart), drawn over the background and under the text. "Session 🟠", in the corner, is a fuel gauge of how much of the five-hour token window is left; "Weekly 🟠", to its left, the seven-day window (both need a Claude subscription, which reports rate limits). "Context", leftmost, is a temperature gauge of how full the context window is: the needle goes from C (empty) to H (full), it reads the size (`124k / 200k`), and past 75% its thermometer breathes red. The needles ease from F towards E after every turn. On the fuel gauges, below 20% a red lamp lights, and each reads the time to its reset (`2h 14m`, `3d 6h`), updated every 30 seconds.
  - `add kitty tokens gauge` / `remove kitty token gauge` (or `show the gauge` / `hide the gauge`) switches both gauges and saves the choice in the `gauge` option, so it holds across reloads and new sessions
  - They are SVG templates, [`overlays/tokens.svg`](overlays/tokens.svg) and [`overlays/context.svg`](overlays/context.svg): double-brace Python expressions over `label`, `level` (0 to 100), `reset` / `info` and `breath` are filled in, then ffmpeg's librsvg decoder renders them. Edit the SVGs to restyle them. librsvg draws emoji in one colour, so coloured circle and square emoji (🟠🔴🟢…) in a label are tinted their own colour.
- **Images** (planned): images floating over or beside the chat.
- **Video / streaming** (planned): frames swapped in place.
- **Pointer UI** (planned): clicks and mouse movement over an image, with sub-cell positions.

## Screenshots

A photo from `background-images/` behind a Claude Code session in Ghostty, at the default 35% brightness. The lines near the bottom saying "Prompt dropped by a hook: Changing the background to …" are the mod answering `switch to another image` itself.

![kitty-mod background image behind a Claude Code session](docs/screenshots/background-books.jpg)

Cycling through the whole `background-images/` folder with `cycle backgrounds background-images`. The last line, "Cycling 11 backgrounds from background-images every 5s, fade transition (1.5s)", is the mod's own answer, and a code diff stays readable over the photo.

![kitty-mod cycling backgrounds behind a Claude Code diff](docs/screenshots/background-cycling.jpg)

The context gauge at 86% (the thermometer at the red peak of a breath), the weekly gauge at 14% (red lamp lit) and the session gauge at 72%, as they sit side by side, rendered from `overlays/context.svg` and `overlays/tokens.svg`:

![The context, weekly and session gauges](docs/screenshots/token-gauge.png)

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
- `ffmpeg` and `python3` on the `PATH`. For the token gauge, ffmpeg must be built with librsvg (SVG input); Homebrew's own build is not, so on macOS:
  ```
  brew tap homebrew-ffmpeg/ffmpeg
  brew uninstall ffmpeg
  brew install homebrew-ffmpeg/ffmpeg/ffmpeg --with-librsvg
  ```
  Without it the background works and the gauge reports once that ffmpeg has no SVG decoder.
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
| `blur` | `0` | Gaussian blur on the background, 0 (none) to 50. A little blur keeps a busy photo from competing with the text. |
| `fade` | `1.5` | Cross-fade duration in seconds; `0` switches at once. |
| `interval` | `15` | Seconds between images while cycling. |
| `cycleCount` | `3` | How many images, from the start of the folder (by name), a plain `cycle backgrounds` goes through. `cycle backgrounds <folder>` uses all of that folder's images. |
| `transition` | `fade` | How one image turns into the next: `none`, `fade`, or any name from `list transitions`. |
| `gauge` | `true` | The session, weekly and context gauges in the top-right corner. Also `add kitty tokens gauge` / `remove kitty token gauge`. |

The repository's `background-images/` folder holds sample photos; point `image`/`folder` at your own.

## How it works

Claude Code has no element that draws a real image under its text, so the mod runs a small helper, [`scripts/kitty_bg.py`](scripts/kitty_bg.py), that writes kitty graphics commands straight to Claude Code's terminal. It finds the terminal from Claude Code's process id and reads the window's size in pixels. With `ffmpeg` it scales the image to cover the window, crops the centre, blurs and dims it, then stores the result as raw RGB (the newest prepared images are kept, up to 48 MB). It places that at the top-left cell, scaled to the whole window, at a z-index below −1,073,741,824, which draws it under the cells' own background colours: plain cells show the image, while the selection highlight and coloured rows draw over it. Each placement is one write: save the cursor, place, restore the cursor.

The token gauges are a second image layer, between the background and the cells' backgrounds. The helper's `overlay` command fills in the SVG template, renders it with ffmpeg (librsvg, alpha un-premultiplied) to raw RGBA, eases numbers between the old and new values over a few frames, and places it at a pixel offset inside a cell near the top-right corner. Each gauge is a named overlay slot (`--slot session`, `--slot weekly`, `--slot context`) with its own pair of image ids. A breathing overlay (`--breathe breath`) renders one breath once (`breath` going 0 → 1 → 0, 2.4 s at 8 frames a second) and hands it to a small process of its own that keeps placing the frames; it stops when the gauge is redrawn or cleared, when the session ends, or when Claude Code exits. The module redraws them on `session.measure`, which fires after every turn, and when the reset time's minute changes.

A transition is a run of frames made by `ffmpeg`'s `xfade` filter (about 0.15 s to make 23 frames at 1600×1200), sent at 15 frames a second. Each frame takes over from the last under a second image id, so there is no blank frame in between.

The module ([`hooks/register.tsx`](hooks/register.tsx)) decides what to show and when: the last image shown (else the starting image) when the session starts, the same image again when the fullscreen layout reports a new window size, and the prompt commands above. It clears the image when the session ends.

## License

[MIT](LICENSE)
