# Task: write a live wallpaper animation for kitty-mod

Repository: kitty-mod (work from its root folder). A live wallpaper is a small program that draws into a
pixel screen; kitty-mod's runner (`live/runner.c`) runs it as a subprocess and paints it behind
the text of the terminal. Write a new one. What it should look like: <DESCRIBE IT HERE>

## Scope
Create only `animations/<id>/` (`<id>`: lowercase letters, digits, dashes). Another session is
working in the same repository: do not edit `live/`, `scripts/`, `hooks/` or other animations,
and do not commit. If the interface below is not enough, say what is missing instead of changing it.

## Stack
- C11, the C library and `-lm` only. No frameworks, no other libraries, one thread.
- macOS first (clang); keep OS calls to POSIX so it can run elsewhere.
- Deterministic core (state and drawing) in its own `.c`/`.h`, the protocol loop in `main.c`.
  `animations/spirals/` is the working example.

## Files
- `animation.json`: `{"title": "...", "description": "one short line", "sources": ["main.c", "..."]}`
  Built with `cc -O2 <sources> -lm`. Sources are file names in the same folder.
- `thumbnail.png`: 390 x 210, a representative frame. No "play" badge: the picker adds it.

## Protocol
Started as: `program --width PX --height PX` (the terminal's size in pixels; up to 16384).
Loop until stdin closes:

1. Read one line from stdin: `frame SECONDS\n`, the time since the previous frame
   (0 the first time; clamp it, e.g. to 0.5, so a sleeping machine does not cause a jump).
2. Write to stdout zero or more changed rectangles, each:
   - 8 bytes: `uint16 x, y, width, height` (native byte order)
   - `width * height * 3` bytes: RGB, row by row, top to bottom
3. Write the terminator: 8 zero bytes. Then flush.

Rules:
- stdout carries the protocol only. Errors go to stderr. Exit non-zero on failure.
- Every rectangle lies inside the screen, with width and height above 0.
- The first frame covers the whole screen (anything never sent stays unpainted).
- After that, send only what changed. 32 x 32 tiles with a dirty flag work well.
- A frame with no changes is just the terminator.
- The frame rate is the runner's choice (1 to 60, changes while running): move things by
  SECONDS, never by frame count.
- A resize of the terminal restarts the program with the new size.

## Budget
- It sits behind text: keep it dim and calm.
- The terminal is the expensive part. The runner re-sends every 128 px tile that changed, and
  the cost grows with tiles per second. The spirals, at about 570 tiles/s on a 3440 x 1359
  window at 25 fps, cost the terminal about 38% of a CPU core. Aim well below that: under
  200 tiles/s. Small local changes are cheap; full-screen effects (fades, scrolling, plasma)
  are not acceptable.
- The program itself: under 2% of a core and 40 MB at 3440 x 1440.
- Avoid per-frame allocation and full-screen loops.

## Check your work
    python3 live/snapshot.py <id> /tmp/shot.png --after 120 --width 3440 --height 1359
It builds the program, drives it as the runner would, checks the rectangles and the first frame,
saves a picture and prints the tiles changed a second. Look at the picture. Make the thumbnail with
    python3 live/snapshot.py <id> animations/<id>/thumbnail.png --after 120 --width 390 --height 210
