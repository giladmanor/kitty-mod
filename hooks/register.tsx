import type { EngineInterface, Register } from 'claude-code'

/**
 * kitty-mod: a background image behind the terminal's text, drawn with the
 * kitty graphics protocol, with cross-fades between images.
 *
 * Claude Code has no element that draws a real image under its text, so the
 * drawing is done by a helper, `scripts/kitty_bg.py`, which writes kitty
 * graphics commands to Claude Code's terminal: the image is placed at the
 * top-left cell, scaled to the window and under the text (z=-1). This module
 * decides what to show and when:
 *
 * - at the session's start, the default image;
 * - on a resize (seen through the fullscreen `Underlay` layer), the same image again;
 * - on a prompt such as "change background to ~/pics/sea.jpg", "change wallpaper
 *   to <path>", "change the background image to a random image",
 *   "cycle backgrounds" or "stop cycling", handled here and not sent to the model.
 */

const PLUGIN = 'kitty-mod'
const IMAGE_EXTENSIONS = ['.jpg', '.jpeg', '.png', '.webp', '.bmp', '.gif', '.heic', '.tiff']

type Dollar = EngineInterface

type Settings = {
  image: string
  folder: string
  brightness: number
  fade: number
  interval: number
  cycleCount: number
}

type Runtime = {
  settings: Settings
  current: string | null
  lastSize: string | null
  cycle: { cancel: () => void } | null
  // One helper run at a time, in order.
  queue: Promise<unknown>
}

type Command =
  | { kind: 'path'; path: string }
  | { kind: 'random' }
  | { kind: 'cycle' }
  | { kind: 'stop' }

export const register: Register = (on, options) => {
  const settings: Settings = {
    image: typeof options.image === 'string' ? options.image.trim() : '',
    folder:
      typeof options.folder === 'string' && options.folder.trim() !== '' ? options.folder.trim() : 'background-images',
    brightness: clamp(Number(options.brightness ?? 35), 0, 100),
    fade: clamp(Number(options.fade ?? 1.5), 0, 10),
    interval: clamp(Number(options.interval ?? 5), 1, 3600),
    cycleCount: Math.round(clamp(Number(options.cycleCount ?? 3), 2, 100)),
  }

  const st: Runtime = { settings, current: null, lastSize: null, cycle: null, queue: Promise.resolve() }

  on('session.start', async ($, e, next) => {
    const started = await next(e)
    void (async () => {
      const image =
        settings.image !== '' ? resolvePath($.plugin.root, settings.image) : await defaultImage($, settings)
      if (image !== null) {
        await show(st, $, image, 0)
      }
    })().catch(error => report($, error))
    return started
  })

  on('session.end', async ($, e, next) => {
    stopCycle(st)
    await run(st, $, ['clear']).catch(() => undefined)
    return next(e)
  })

  // The Underlay layer is raised with the window's size in the fullscreen
  // layout: draw nothing there, but re-send the image when the size changes.
  on('ui.render', { component: 'Underlay' }, ($, e, next) => {
    if (e.surface === 'terminal' && (e.plugin === undefined || e.plugin === PLUGIN)) {
      const size = `${e.props.columns}x${e.props.rows}`
      if (st.lastSize !== null && size !== st.lastSize && st.current !== null) {
        void run(st, $, ['refresh']).catch(error => report($, error))
      }
      st.lastSize = size
    }
    return next(e)
  })

  on('prompt.submit', async ($, e, next) => {
    if (e.command !== undefined || e.isMeta === true) {
      return next(e)
    }
    const command = parseCommand(e.text)
    if (command === null) {
      return next(e)
    }

    switch (command.kind) {
      case 'stop': {
        const wasCycling = st.cycle !== null
        stopCycle(st)
        return { drop: wasCycling ? 'Stopped cycling backgrounds.' : 'Backgrounds were not cycling.' }
      }

      case 'path': {
        stopCycle(st)
        const image = command.path
        void show(st, $, image, settings.fade).catch(error => report($, error))
        return { drop: `Changing the background to ${image}` }
      }

      case 'random': {
        stopCycle(st)
        const images = await listImages($, settings)
        const choices = images.filter(image => image !== st.current)
        const image = choices[Math.floor(Math.random() * choices.length)]
        if (image === undefined) {
          return { drop: `No other images in ${folderPath($, settings)}` }
        }
        void show(st, $, image, settings.fade).catch(error => report($, error))
        return { drop: `Changing the background to ${basename(image)}` }
      }

      case 'cycle': {
        stopCycle(st)
        const images = (await listImages($, settings)).slice(0, settings.cycleCount)
        if (images.length < 2) {
          return { drop: `Need at least two images in ${folderPath($, settings)} to cycle` }
        }
        let index = Math.max(0, images.indexOf(st.current ?? ''))
        if (st.current !== images[index]) {
          void show(st, $, images[index]!, settings.fade).catch(error => report($, error))
        }
        st.cycle = $.clock.every(settings.interval * 1000, () => {
          index = (index + 1) % images.length
          void show(st, $, images[index]!, settings.fade).catch(error => {
            stopCycle(st)
            report($, error)
          })
        })
        return {
          drop: `Cycling ${images.length} backgrounds every ${settings.interval}s with a ${settings.fade}s fade. Say "stop cycling" to stop.`,
        }
      }
    }
  })
}

// ---------------------------------------------------------------------------
// Running the helper.

async function helper($: Dollar, args: string[]): Promise<string> {
  const env = await $.process.hookEnv()
  const pid = env.CLAUDE_PID
  if (pid === undefined) {
    throw new Error('CLAUDE_PID is not set')
  }
  const cache = `${env.CLAUDE_PLUGIN_DATA ?? `${$.plugin.root}/.cache`}/kitty`
  const { exitCode, stdout, stderr } = await $.process.run(
    ['python3', `${$.plugin.root}/scripts/kitty_bg.py`, '--pid', pid, '--cache', cache, ...args],
    { timeoutMs: 60_000 },
  )
  const said = stdout.trim() || stderr.trim().split('\n').at(-1) || `exit ${exitCode}`
  if (exitCode !== 0) {
    throw new Error(said)
  }
  return said
}

function run(st: Runtime, $: Dollar, args: string[]): Promise<string> {
  const result = st.queue.then(() => helper($, args))
  st.queue = result.catch(() => undefined)
  return result
}

async function show(st: Runtime, $: Dollar, image: string, fade: number): Promise<string> {
  const said = await run(st, $, ['show', image, '--brightness', String(st.settings.brightness), '--fade', String(fade)])
  st.current = image
  return said
}

function report($: Dollar, error: unknown): void {
  const message = error instanceof Error ? error.message : String(error)
  $.ui.toast(`${PLUGIN}: ${message}`)
  $.ui.log(`${PLUGIN}: ${message}`, { to: 'debug' })
}

function stopCycle(st: Runtime): void {
  st.cycle?.cancel()
  st.cycle = null
}

// ---------------------------------------------------------------------------
// Prompts.

const BACKGROUND = String.raw`(?:the\s+)?(?:background|wallpaper)(?:\s+image)?`

function parseCommand(text: string): Command | null {
  const line = text.trim().replace(/[.!]+$/, '')

  if (/^stop\s+(?:the\s+)?cycl(?:e|ing)(?:\s+(?:the\s+)?(?:backgrounds?|wallpapers?))?$/i.test(line)) {
    return { kind: 'stop' }
  }
  if (/^(?:start\s+)?cycl(?:e|ing)\s+(?:the\s+)?(?:backgrounds?|wallpapers?)(?:\s+images?)?$/i.test(line)) {
    return { kind: 'cycle' }
  }

  const change = new RegExp(
    String.raw`^(?:please\s+)?(?:change|set|switch)\s+${BACKGROUND}\s+to\s+(.+)$`,
    'i',
  ).exec(line)
  if (change === null) {
    return null
  }
  const target = change[1]!.trim()
  if (/^(?:a\s+)?random(?:\s+(?:image|picture|one))?(?:\s+from\s+.*)?$/i.test(target)) {
    return { kind: 'random' }
  }
  const path = target.replace(/^["'`](.*)["'`]$/, '$1')
  // Only something that looks like a file: otherwise it is a request for the model.
  const looksLikePath = path.includes('/') || path.startsWith('~') || isImage(path)
  return looksLikePath ? { kind: 'path', path } : null
}

function folderPath($: Dollar, settings: Settings): string {
  return resolvePath($.plugin.root, settings.folder)
}

async function listImages($: Dollar, settings: Settings): Promise<string[]> {
  const folder = folderPath($, settings)
  const entries = await $.fs.list(folder).catch(() => [])
  return entries
    .filter(entry => entry.kind === 'file' && isImage(entry.name))
    .map(entry => entry.name)
    .sort((a, b) => a.localeCompare(b))
    .map(name => `${folder}/${name}`)
}

/** The first image in the mod's folder, else the first in the images folder. */
async function defaultImage($: Dollar, settings: Settings): Promise<string | null> {
  const root = $.plugin.root
  const entries = await $.fs.list(root)
  const own = entries
    .filter(entry => entry.kind === 'file' && isImage(entry.name))
    .sort((a, b) => a.name.localeCompare(b.name))[0]
  if (own !== undefined) {
    return `${root}/${own.name}`
  }
  return (await listImages($, settings))[0] ?? null
}

function isImage(name: string): boolean {
  const lower = name.toLowerCase()
  return IMAGE_EXTENSIONS.some(ext => lower.endsWith(ext))
}

function resolvePath(root: string, path: string): string {
  return path.startsWith('/') || path.startsWith('~') ? path : `${root}/${path}`
}

function basename(path: string): string {
  return path.slice(path.lastIndexOf('/') + 1)
}

function clamp(value: number, min: number, max: number): number {
  return Number.isFinite(value) ? Math.min(max, Math.max(min, value)) : min
}
