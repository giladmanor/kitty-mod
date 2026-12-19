# Brief: a Claude Code mod that shows and streams images in the terminal

## Goal
Build a Claude Code mod that draws images in the console, on top of or beside the chat, and can stream new frames to them. Features are not decided yet. Start by learning the APIs below and confirming they work in this terminal.

## Environment
- Terminal: Ghostty (`TERM=xterm-ghostty`). It supports the kitty graphics protocol and reports mouse positions in pixels.
- Claude Code is installed via Homebrew/npm (`@anthropic-ai/claude-code`).

## Where to start
1. **Load the `plugin-authoring` skill first.** It explains how to lay out a mod (`.claude-plugin/plugin.json`, `hooks/hooks.json`, `hooks/register.tsx`), where to write it, how hot reload works, and how to validate and test (`claude plugin validate`, `claude plugin test`, `tsc -p`).
2. **Read the API types it writes:** `types/claude-code.d.ts` inside the skill's folder. The skill states the exact path when it loads. Paths from older sessions are temporary and may be gone. Grep it rather than reading all ~14,000 lines.
3. Look at the skill's `examples/` folder (`pane.tsx`, `band.tsx`, `menu.tsx`) and `reference.md`.

## The parts of the API that matter (search these in the types file)
- **`Image` element**: draws a PNG or raw pixels. On the terminal it uses the kitty graphics protocol, with placeholder cells so it lines up with the text. See `ImageProps` and `ImageSource` (inline PNG, file, or shared memory `shm`).
- **`Raster` element**: a grid of colored cells, terminal only. An alternative to real pixels.
- **`$.ui.blit({ requestId, key, source | cells })`**: swaps a keyed `Image` to a new source, or repaints a `Raster`, without redrawing anything else. The docs say it accepts up to 120 updates a second and shows about 60. This is the streaming path. Example in the docs: `source: { shm: name, format: 'rgb', width, height }`.
- **Where an image can live:**
  - `Pane`: a side panel, opened with `$.ui.open({ id, title })` and drawn by a `ui.render` hook on `{ component: 'Pane', requestId: id }`.
  - `AbovePrompt`: a band just above the prompt.
  - `BesidePrompt`: a cell whose outermost Box can use `position: "absolute"` with `anchor: "above"` to float over the chat in a fixed spot relative to the prompt (see `floatRows`).
  - `ToolUse`: content on or under a tool call's row.
- **`Client` element**: a mini-app region with its own module (`ClientModule`). It gets mouse events through `surface.onPointer`, with sub-cell `fine.x/y` positions in Ghostty, and gets its size (`columns`, `rows`) and `surface.beneath`, the chat text it floats over.
- **Events**: `ui.render`, `ui.pointer`, `ui.scroll` (only for the mod's own Pane or band; there is no event for scrolling the main chat), `ui.key`, `ui.press`.
- **Timers and processes** for producing frames: `$.clock.every`, `$.process.spawn`, `$.fs`.

## How the three core abilities map to the API
1. **A floating image in a fixed position:** a `Box` with `position: "absolute"` inside a `BesidePrompt` cell floats over the chat. It is positioned relative to the prompt with `anchor: "above"`, so it stays put while the chat scrolls. It can hold an `Image` element, which Claude Code draws with the kitty protocol in Ghostty.
2. **Mouse events:** a `Client` region gets clicks and mouse movement through `surface.onPointer`. In Ghostty that includes positions finer than a character cell (`fine.x/y`), so you can tell exactly where on an image a click landed.
3. **Streaming:** `$.ui.blit` swaps a keyed `Image` to a new source without redrawing the rest. The docs say it accepts up to 120 updates a second and shows about 60. It can read frames from shared memory, for example `source: { shm, format: 'rgb', width, height }`.

The relevant docs are in the types file, in the sections on `blit`, `position` (and `anchor`/`floatRows`), `ClientPointerEvent` and `'ui.scroll'`. In the session that wrote this brief, the file was at:
`/private/tmp/claude-502/bundled-skills/2.1.353/54387e7921d451b75644e18603e8af72/plugin-authoring/types/claude-code.d.ts`
That path is temporary and tied to that session. If it's gone, use the path the `plugin-authoring` skill gives when it loads.

## Background: the kitty graphics protocol
- Spec: https://sw.kovidgoyal.net/kitty/graphics-protocol/
- Key ideas: images and placements have IDs (`i=`, `p=`). `C=1` places an image without moving the cursor. `z=` sets the layer (negative draws under the text). `U=1` ties an image to Unicode placeholder characters. Pixels can be sent as base64 (`t=d`), a file path (`t=f`), or shared memory (`t=s`). `a=d` deletes. The protocol itself has no mouse events.
- Ghostty's docs (https://ghostty.org/docs/features) say only that it "supports the Kitty graphics protocol", with no per-feature detail. Animation frames (`a=f`, `a=a`) may not be supported, so test before relying on them.
- A mod should not send these codes itself. Claude Code owns the terminal and does it through `Image` and `$.ui.blit`.

## Caveats found so far (not yet verified by a running mod)
- The 120 updates/s and ~60 shown figures come from the API docs, not a measurement. Measure them.
- Shared memory (`shm`) or file sources should be much faster than inline PNG for streaming.
- `surface.beneath` can lag about 120 ms behind while the chat scrolls.

## First step
Make the smallest mod that shows one `Image` in a `Pane` and swaps it with `$.ui.blit` on a timer. Confirm it shows in Ghostty, then decide on features.
