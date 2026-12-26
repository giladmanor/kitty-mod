# kitty-mod

A [Claude Code](https://claude.com/claude-code) mod for images, video and pointer-driven UI in the terminal.

It is built on Claude Code's mod API (`Raster`, `Image`, `$.ui.blit`, `Client` pointer events) and targets terminals that speak the kitty graphics protocol, such as Ghostty and kitty.

## Live wallpapers

Say `select a wallpaper`: the moving ones come first, with a ▶ badge. Choosing one builds it (needs a
C compiler: `xcode-select --install`) and starts `kitty-live`, a small process that runs the animation
and paints only the tiles that changed. Choosing a picture stops it. Each directory remembers its choice.

| Say | Does |
|---|---|
| `live fps 15` | changes the refresh rate (1 to 60, default 25), at once |
| `wallpaper load` | shows the rate reached, CPU and memory, and data sent to the terminal |

Measured with Spirals in a 3440 × 1359 Ghostty window (CPU, percent of one core; GPU not measured):

| Refresh | Terminal | kitty-live | Animation |
|---|---|---|---|
| 25 fps | 39% | 5.4% | 1.7% |
| 15 fps | 29% | 4.2% | 1.4% |
| 10 fps | 21% | 3.2% | 1.1% |

The idle terminal used under 1%. To write an animation, see `animations/PROMPT.md`.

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
- **Token gauges** (available now): three gauges in the top-right corner (150×150 px each, 50 px from the top and right edges, 20 px apart), drawn over the background and under the text. "Session", in the corner, is a fuel gauge of how much of the five-hour token window is left; "Weekly", to its left, the seven-day window (both need a Claude subscription, which reports rate limits); each has a gold token coin beside its label. "Context", leftmost, is a temperature gauge of how full the context window is: the needle goes from C (empty) to H (full), it reads the size (`124k / 200k`), and past 75% its thermometer breathes red. It shows from the start of a session: the last reading, or empty ("—") until the first reply is measured. The needles ease from F towards E after every turn. On the fuel gauges, below 20% a red lamp lights, and each reads the time to its reset (`2h 14m`, `3d 6h`), updated every 30 seconds. If they cannot render (no `rsvg-convert`: `brew install librsvg`), `show the gauge` says why and tries again.
  - `add kitty tokens gauge` / `remove kitty token gauge` (or `show the gauge` / `hide the gauge`) switches both gauges and saves the choice in the `gauge` option, so it holds across reloads and new sessions
  - They are SVG templates, [`overlays/tokens.svg`](overlays/tokens.svg) and [`overlays/context.svg`](overlays/context.svg): double-brace Python expressions over `label`, `level` (0 to 100), `reset` / `info` and `breath` are filled in, then librsvg renders them. The expressions are a small, closed language (arithmetic, comparisons, `a if c else b`, and `mix`, `sin`, `cos`, `rad`, `min`, `max`, `round`, `abs`, `int`, `str`, `len`): no attributes, imports or other Python, so a template cannot run code. Edit the SVGs to restyle them. librsvg draws emoji in one colour, so coloured circle and square emoji (🟠🔴🟢…) in a label are tinted their own colour; the token coin is drawn in the SVG for that reason.
- **Background label** (available now): a subtle watermark in the bottom-right corner, over the background and under the text: the repo's name in large letters and its git branch below, in white at about a third of full opacity. It follows the branch (checked after every turn) and is drawn from [`overlays/label.svg`](overlays/label.svg) (360×80 px, 110 px above the bottom edge, so it clears the prompt box).
  - `add kitty label` / `remove kitty label` (or `show|hide the background label`, `… watermark`)
  - `set the kitty label to <text>`: show your own text instead of the repo's name (up to 60 characters); `reset the kitty label` goes back to the name
- **Remembered per directory** (available now): each directory (the session's project root) keeps its own setup: the background image, or the cycle and where it was, brightness, blur, transition, gauges on or off, and the label. A new session there, or one after `/clear` or a restart, opens with that setup. A directory that has none yet starts from the last setup used anywhere (and the options below), and keeps its own from then on. The setups are small JSON files in the mod's data folder (`kitty/projects/<name>-<hash>.json`), not in the repo, so nothing shows up in `git status`. Deleting one resets that directory.
- **Choose a wallpaper from thumbnails** (available now): `select a wallpaper` (or `choose|pick|browse backgrounds`) opens a full-window, scrollable grid of numbered thumbnails of your images folder (up to 200). Click a picture, or type its number and press Enter. `Cancel`, `cancel` or Esc closes it and changes nothing. Near-miss spellings (`select wallapaer`) work too, here and in the other commands; paths and names are used as typed.
  - **Add a wallpaper by dropping it** while the picker is open. It is kept in your own images folder (`background-images/` in the mod's data folder, so updates keep it) and shown at once.
    - A **file** from Finder: click the picker once, then drop it. Or drop it straight away, which attaches it to the prompt as `[Image #1]`, and press Enter (Claude Code may shrink a large picture attached this way; the click keeps the original).
    - A **picture or link from a browser**, such as a Pinterest pin: drop it. A pin's page is followed to its picture, at its largest size. Only addresses on the public web are fetched, up to 40 MB, and only real image files are kept.
    - Pictures from others are theirs: keep them for your own screen.
- **Widgets** (available now): the three gauges, the label, and any program that draws an SVG.
  - `select widgets` (or `add a kitty widget`) opens the same kind of grid with a preview of each. Click the previews or type numbers to add (✓) or take away, then `Arrange` (or an empty Enter).
  - **Arranging** (edit mode): the chosen widgets come in front of the text. Drag them with the mouse, or press Space to select one and move it with the arrows (Shift for 5 cells). A widget with controls shows its buttons at the top (the clock has 12/24h). `Done`, Enter, Esc or typing `done` puts them back behind the text, over the wallpaper. `arrange widgets` comes back to this at any time. Opened by typing that, the view starts beside the chat: click it once and it fills the window.
  - While arranging, no widget refreshes. Behind the text (background mode), each program widget runs on its own timer, as often as it asks.
  - Places are kept as cells from the nearest corner, per directory, so a resize keeps each widget by its corner.
  - Shipped: **Clock**, **Git status** and **System** (CPU load, memory and disk space), in [`widgets/`](widgets/), and **Hours** (below). See [every widget](#widgets).

  ![The clock, git status and system widgets, two gauges and the label](docs/screenshots/widgets.png)
- **Time tracking** (available now): count the hours you work on a project, to bill a customer or for yourself.
  - `clock in` starts the clock and `clock out` stops it. Clocking in adds the **Hours** widget to that project: one line behind the text, just above the gauges, with 🟢 to its left while clocked in and ⚫ when out. It reads `clocking today: 3h 25m` while clocked in, `clocked today 3h 25m` after clocking out, and `Clocked last time 3 days ago` when nothing was clocked today. Drag it with `arrange widgets`, or remove it with `select widgets`.
  - `clock report` opens a pane with this week (from Monday) and this month, day by day, in hours and minutes and in decimal hours. It opens beside the chat: click it to fill the window. `Close` or Esc closes it.
  - The log is `.kitty-hours/<your git name>.csv` at the repo's top folder (the project folder outside git): one `start,end` line per session, with the time zone, so you can read, correct or import it. Each person has their own file, and the widget and report count yours.
  - **The log is meant to be committed**: it is the team's time report. The folder gets a `README.md` telling AI agents to include it in the repo unless told otherwise. It is never committed for you; it goes in with your next commit. In a public repo, that publishes your working hours. To keep it out, add `/.kitty-hours/` to `.git/info/exclude`.
  - Clocking in or out also lists the CSV files in the project's `.claudeignore` (created if missing). Claude Code itself does not currently enforce that file; to stop Claude reading them, add `"Read(./.kitty-hours/*.csv)"` to `permissions.deny` in the project's settings.
  - A `.kitty-hours.csv` from 0.10 is moved into the folder, and the lines that hid it from git are removed.
  - The clock keeps running when Claude Code is closed, until you `clock out`; the report warns when it has run for over 12 hours. A session over midnight counts on both days.

- **Images** (planned): images floating over or beside the chat.
- **Video / streaming** (planned): frames swapped in place.
- **Pointer UI over images** (planned): clicks on a picture itself, with sub-cell positions.

## Widgets

Each one as its program or template draws it, on a plain background in place of your wallpaper (sample values).

| Widget | What it shows | Add it with |
| --- | --- | --- |
| <img src="docs/screenshots/widget-clock.png" alt="Clock" width="220"><br>**Clock** | The time and date; a 12/24h button while arranging | `select widgets` |
| <img src="docs/screenshots/widget-git.png" alt="Git status" width="280"><br>**Git status** | Changed and new files, and the last three commits | `select widgets` |
| <img src="docs/screenshots/widget-system.png" alt="System" width="200"><br>**System** | CPU load, memory and disk space used, as concentric arcs that turn red from 90% | `select widgets` |
| <img src="docs/screenshots/widget-hours.png" alt="Hours" width="280"><br>**Hours** | Time clocked on this project: 🟢 in, ⚫ out | `clock in` |
| <img src="docs/screenshots/widget-session.png" alt="Session gauge" width="150"><br>**Session gauge** | What is left of the five-hour token window, and when it resets | `add kitty tokens gauge` |
| <img src="docs/screenshots/widget-weekly.png" alt="Weekly gauge" width="150"><br>**Weekly gauge** | What is left of the seven-day window | `add kitty tokens gauge` |
| <img src="docs/screenshots/widget-context.png" alt="Context gauge" width="150"><br>**Context gauge** | How full the context window is; breathes red past 75% | `add kitty tokens gauge` |
| <img src="docs/screenshots/widget-label.png" alt="Label" width="240"><br>**Label** | The repo's name and branch | `add kitty label` |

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
- `ffmpeg` and `python3` on the `PATH`, and for the gauges librsvg's `rsvg-convert` (`brew install ffmpeg librsvg`). Without `rsvg-convert`, an ffmpeg built with librsvg also works (`brew install homebrew-ffmpeg/ffmpeg/ffmpeg --with-librsvg`), through a temporary folder; with neither, the background works and the gauges report once that there is no SVG renderer.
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
| `folder` | `background-images` | Folder of images for "random" and "cycle backgrounds". An absolute path is used as is. A relative one is two folders: your own in the mod's data folder, then the samples shipped with the mod. |
| `brightness` | `35` | Background brightness, 0 to 100. Lower keeps text easier to read. |
| `blur` | `0` | Gaussian blur on the background, 0 (none) to 50. A little blur keeps a busy photo from competing with the text. |
| `fade` | `1.5` | Cross-fade duration in seconds; `0` switches at once. |
| `interval` | `15` | Seconds between images while cycling. |
| `cycleCount` | `3` | How many images, from the start of the folder (by name), a plain `cycle backgrounds` goes through. `cycle backgrounds <folder>` uses all of that folder's images. |
| `transition` | `fade` | How one image turns into the next: `none`, `fade`, or any name from `list transitions`. |
| `gauge` | `true` | The session, weekly and context gauges in the top-right corner. Also `add kitty tokens gauge` / `remove kitty token gauge`. |
| `label` | `true` | The background label (repo name and branch) in the bottom-right corner. Also `add kitty label` / `remove kitty label`. |
| `labelText` | empty | What the label says instead of the repo's name. Also `set the kitty label to <text>`. |

These options are the defaults. What you change by asking is also kept for the directory you are in, and a directory's kept setup wins over the options there.

### Your own images

Put them in the mod's **data folder**, not in the mod's install folder: `~/.claude/plugins/data/kitty-mod-<marketplace>/background-images/` (for the marketplace install, `~/.claude/plugins/data/kitty-mod-kitty-mod/background-images/`). Claude Code keeps that folder across updates. An update installs the mod into a new folder for each version, so images added to the install folder's `background-images/` would be left behind in the old version. With the default `folder`, random picks and cycles use your images first, then the shipped samples (`background-images/` in this repo). You can also point `folder` at any folder of your own with an absolute path.

Images already added to an earlier version's folder are carried over: at session start the mod copies every image it finds in an older version's `background-images/` (or its top folder) that it did not ship into your data folder, and says how many. It only copies; it never deletes or overwrites. A saved setup or cycle that pointed at the old folder finds the same file names in the new folders. If Claude Code has already removed the old version's folder, those images are gone from there; restore them into the data folder.

## Writing a widget

A widget is a folder with a `widget.json` and a program. Put yours in the mod's data folder, `~/.claude/plugins/data/kitty-mod-<marketplace>/widgets/<name>/` (kept across updates; `<name>` is lowercase letters, digits and dashes). A folder there replaces a shipped widget of the same name.

```json
{
  "title": "Clock",
  "description": "The time and date",
  "width": 280,
  "height": 110,
  "every": 5,
  "command": ["python3", "widget.py"],
  "actions": [{ "id": "hours", "label": "Clock: 12/24h" }]
}
```

`width` and `height` are pixels on screen (16 to 1024). An optional `place`, such as `{"corner": "bl", "x": 40, "y": 110}` (`tl`, `tr`, `bl` or `br`, then pixels from that corner), says where the widget goes until it is dragged. `every` is how many seconds between runs (1 to 86400). `command` is run in the widget's folder, with no shell. It gets one JSON object on stdin:

| Field | Meaning |
| --- | --- |
| `id`, `width`, `height` | the widget's own |
| `mode` | `background`, `edit` (arranging) or `preview` (the picker) |
| `action` | the `id` of the button just pressed, else absent |
| `root` | the session's project folder |
| `state_dir` | a folder for the widget's own settings |

It prints an SVG, or `{"svg": "<svg …>", "every": 30}` to change its own pace. The SVG is drawn as it is (no template expressions). A program that fails is reported once and stops until the next session or selection.

A widget's program runs with your rights, like any script you run. The mod only loads widgets from its own folder and its data folder, never from the project you are working in.

## How it works

Claude Code has no element that draws a real image under its text, so the mod runs a small helper, [`scripts/kitty_bg.py`](scripts/kitty_bg.py), that writes kitty graphics commands straight to Claude Code's terminal. It finds the terminal from Claude Code's process id and reads the window's size in pixels. With `ffmpeg` it scales the image to cover the window, crops the centre, blurs and dims it, then caches the result as raw RGB (the newest prepared images are kept, up to 48 MB; these stills and a little JSON state are the only files the mod writes). It places that at the top-left cell, scaled to the whole window, at a z-index below −1,073,741,824, which draws it under the cells' own background colours: plain cells show the image, while the selection highlight and coloured rows draw over it. Each placement is one write: save the cursor, place, restore the cursor. Every command asks the terminal not to answer (`q=2`), so nothing lands in Claude Code's input.

Pixels go through memory, not files: each image is put in a POSIX shared-memory object that the terminal reads and removes (`t=s`); anything it leaves is removed after 1.5 s. Where there is no shared memory (`KITTY_MOD_TRANSPORT=direct`), images go inline as base64 (`t=d`).

The token gauges are a second image layer, between the background and the cells' backgrounds. The helper's `overlay` command fills in the SVG template, renders it with `rsvg-convert` (stdin to stdout, frames in parallel) to PNG, eases numbers between the old and new values over a few frames, and places it at a pixel offset inside a cell near the top-right corner. Each gauge is a named overlay slot (`--slot session`, `--slot weekly`, `--slot context`) with its own block of image ids. A resize re-places the images the terminal already holds, without sending them again. A breathing overlay (`--breathe breath`) renders one breath (`breath` going 0 → 1 → 0, 2.4 s at 8 frames a second) and sends its frames to the terminal once; a small process of its own then only moves placements between them (a few hundred bytes a frame, about 0.5% of a core); it stops when the gauge is redrawn or cleared, when the session ends, or when Claude Code exits. The module redraws them on `session.measure`, which fires after every turn, and when the reset time's minute changes.

A transition is a run of frames made by `ffmpeg`'s `xfade` filter and streamed from its stdout, each frame sent as it arrives, at 15 frames a second. Each frame takes over from the last under a second image id, so there is no blank frame in between.

The module ([`hooks/register.tsx`](hooks/register.tsx)) decides what to show and when: the last image shown (else the starting image) when the session starts, the same image again when the fullscreen layout reports a new window size, and the prompt commands above. It clears the images when the session ends, and keeps the directory's setup, so the next session there brings it back. `/clear` is not an end for the pictures: Claude Code ends the conversation but no new session start follows, so the mod keeps everything running (cycle, gauges, label) and, half a second later, sends the background again and redraws the gauges and the label; the context gauge goes back to empty.

The pickers and the arranging view are panes asked to fill the window (`placement: "full"`). Thumbnails are small PNGs the terminal reads from the mod's cache. Dragging happens in a `Client` region ([`hooks/arrange.ts`](hooks/arrange.ts)) that draws a box per widget, while the helper's `place` command moves the pictures themselves over the text (`z=1`) without sending pixels again. The boxes only sit on the pictures when the pane fills the window, which the engine allows for a pane opened by a press (`Arrange`) or clicked after a typed command; outside the fullscreen layout the boxes are drawn as a scaled map. Each terminal keeps its own record of what is drawn on it (`kitty/screens/<tty>/`), so sessions do not re-send or clear each other's pictures.

## Tests

```
python3 -m unittest discover -s tests -v
```

`tests/test_kitty_bg.py` runs the helper against a pseudo-terminal and checks every byte it writes: only graphics commands, all silent (`q=2`), cursor saved and restored, pixels through shared memory (and that none is left behind) or inline, no frame files on disk, template expressions closed to Python, bad input failing cleanly with nothing written, the breathing loop sending no pixels and ending with Claude Code, a stale pid file killing nothing else, the arranging commands (placements only, cells, over and back under the text), and the CPU a breathing gauge costs. `tests/test_prompts.py` checks which prompts the mod answers itself, and that ordinary requests ("make the button brighter", "shuffle the array") still reach Claude.

`claude plugin test .` mounts the pickers and the arranging pane against a fake engine: choosing by number and by click, cancelling, dragging, widgets leaving their timers while arranged, and the clock commands and report. `tests/test_hours.py` checks the time log and its totals, and `tests/test_add_image.py` what a dropped picture or link may fetch.

## License

[MIT](LICENSE)
