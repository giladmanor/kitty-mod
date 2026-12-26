import type { EngineInterface, Register, RenderElement } from 'claude-code'
import { arrangeView, canvasMap, hoursView, pickerView, type Block, type HoursReport, type PickItem, type PickModel } from './views'
import {
  BUILTINS, GAUGE_IDS, cellToSpot, cellsOf, clampCell, parseChoice, parseManifest, parseOutput, pickNumber,
  pixelsToCell, spotToCell, type Cell, type Geometry, type Spot, type WidgetSpec,
} from './widgets'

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
 * - at the session's start (and on a reload), the last image shown, else the default;
 * - on a resize (seen through the fullscreen `Underlay` layer), the same image again;
 * - on a prompt such as "change background to ~/pics/sea.jpg", "change wallpaper
 *   to <path>", "change the background image to a random image",
 *   "cycle backgrounds [<folder>] [recursively]", "shuffle backgrounds [<folder>]",
 *   "cycle every <n> seconds", "stop cycling", "dim/brighten the background",
 *   "background brightness <n>", "blur the background [more|less]", "unblur the background",
 *   "add kitty tokens gauge", "remove kitty token gauge" (also "hide/show the gauge"),
 *   "use the <name> transition" or "list transitions", handled here and not
 *   sent to the model. An unknown transition goes to the model, with a note
 *   asking it to add the transition to the helper and set it.
 *
 * The token gauges: an SVG template (`overlays/tokens.svg`) drawn twice in the
 * top-right corner, over the background and under the text: "Session", how much
 * of the five-hour token window is left (else of the context window), and to its
 * left "Weekly", the seven-day window, each with the time to its reset; then
 * "Context" (`overlays/context.svg`), a temperature gauge of how full the context
 * window is, whose thermometer breathes red past 75%. They move after every turn
 * (`session.measure`).
 *
 * Widgets: the gauges, the label and every folder with a `widget.json` and a
 * program that prints an SVG (`widgets/` here, or in the data folder). "select
 * widgets" opens a full pane of them; "arrange widgets" draws the chosen ones
 * over the text, to be dragged (`arrange.ts`) until Done, then back under it.
 * Each program widget runs on its own timer, paused while arranging.
 * "select a wallpaper" opens the same kind of pane with thumbnails.
 *
 * "clock in", "clock out" and "clock report": the time worked on the project,
 * logged and counted by `widgets/hours/widget.py`, whose widget is one line
 * above the gauges, with a green or black circle.
 */

const PLUGIN = 'kitty-mod'
const GAUGE_SIZE = 150
const GAUGE_MARGIN = 50
const GAUGE_GAP = 20
// The background label: 360 x 80 px, bottom-right, above the prompt box.
const LABEL_WIDTH = 360
const LABEL_HEIGHT = 80
const LABEL_MARGIN = 110
const LABEL_MARGIN_X = 40
const LABEL_MAX = 60
// After a `/clear`, wait this long for the screen to be redrawn before drawing again.
const CLEAR_REDRAW_MS = 500
// The full panes: choosing a wallpaper or widgets, and arranging the widgets.
const PICK_PANE = 'kitty-pick'
// A moving wallpaper is kept and shown under this name, e.g. "live:spirals".
const LIVE = 'live:'
const ARRANGE_PANE = 'kitty-arrange'
const HOURS_PANE = 'kitty-hours'
// How long a dropped command takes to come back to the prompt box.
const DROP_WAIT_MS = 50
const DROP_TRIES = 6
// Rows of the arranging pane above its canvas.
const ARRANGE_HEADER = 2
const PANE_SETTLE_MS = 300
const MAX_THUMBNAILS = 200
const THUMB_BATCH = 16

type GaugeSpec = {
  slot: string
  label: string
  // The SVG template, relative to the mod's folder.
  template: string
  // What it reads: a rate-limit window (`session.measure`'s `rateLimits[].kind`),
  // shown as what is left, or `context`, shown as how full the context window is.
  source: 'five_hour' | 'seven_day' | 'context'
  // Gauges from the top-right corner leftwards: 0 is in the corner.
  position: number
  // Past this level the template's `breath` plays (0 -> 1 -> 0) in a loop.
  breatheAbove?: number
}

const GAUGES: GaugeSpec[] = [
  { slot: 'session', label: 'Session', template: 'overlays/tokens.svg', source: 'five_hour', position: 0 },
  { slot: 'weekly', label: 'Weekly', template: 'overlays/tokens.svg', source: 'seven_day', position: 1 },
  { slot: 'context', label: 'Context', template: 'overlays/context.svg', source: 'context', position: 2, breatheAbove: 75 },
]
const IMAGE_EXTENSIONS = ['.jpg', '.jpeg', '.png', '.webp', '.bmp', '.gif', '.heic', '.tiff']

type Dollar = EngineInterface

type Settings = {
  image: string
  folder: string
  brightness: number
  blur: number
  fade: number
  interval: number
  cycleCount: number
  transition: string
  gauge: boolean
  label: boolean
  // What the label says instead of the repo's name ('' for the name).
  labelText: string
  // Program widgets chosen, gauges taken away, and the places widgets were moved to.
  widgets: string[]
  off: string[]
  layout: Record<string, Spot>
}

// A directory's last setup, kept in the data folder (`kitty/projects/`), so a
// new or cleared session there opens with the same background and gauges.
type ProjectSetup = {
  root: string
  image?: string
  cycle?: CycleSpec | null
  brightness?: number
  blur?: number
  transition?: string
  gauge?: boolean
  label?: boolean
  labelText?: string
  widgets?: string[]
  off?: string[]
  layout?: Record<string, Spot>
}

type Editing = {
  geometry: Geometry
  // The widgets being arranged, their sizes in cells and where each is.
  blocks: Block[]
  moved: Set<string>
  placing: boolean
  again: boolean
}

type Gauge = {
  spec: GaugeSpec
  level: number | null
  resetsAt: string | null
  // The context gauge's size line, `124k / 200k`.
  info: string
  // What is drawn now, `level|text`, so an unchanged reading draws nothing.
  drawn: string | null
  // Where the needle starts when nothing is drawn: the last level kept, else F (empty for the context).
  from: number
}

type Runtime = {
  settings: Settings
  current: string | null
  lastSize: string | null
  cycle: { cancel: () => void } | null
  // What is cycling, kept in the data folder too, so a reload (an option
  // change, an edit of the mod) carries on where it was.
  cycleSpec: CycleSpec | null
  // One helper run at a time, in order.
  queue: Promise<unknown>
  gauges: Gauge[]
  gaugeTimer: { cancel: () => void } | null
  // One overlay render at a time, in order.
  gaugeQueue: Promise<unknown>
  // Why the last gauge render failed (no SVG renderer, say): drawing stops until
  // "show the gauge" or a reload tries again.
  gaugeError: string | null
  // The session's project root, whose setup is kept; read at session start.
  root: string | null
  // What the label shows now, `name|branch`.
  labelDrawn: string | null
  // Program widgets found, their timers, and those running now.
  specs: WidgetSpec[]
  timers: Map<string, { every: number; cancel: () => void }>
  running: Set<string>
  picker: Omit<PickModel, 'columns'> | null
  editing: Editing | null
  report: HoursReport | null
  // The picker's field: how long its text was, to tell a drop from typing; and a picture being added.
  typedLength: number
  adding: boolean
}

type CycleSpec = { images: string[]; index: number; where: string; shuffle?: boolean }

type Command =
  | { kind: 'path'; path: string }
  | { kind: 'random' }
  | { kind: 'cycle'; folder: string | null; recursive: boolean; shuffle: boolean }
  | { kind: 'brightness'; set?: number; by?: number }
  | { kind: 'blur'; set?: number; by?: number }
  | { kind: 'stop' }
  | { kind: 'transition'; name: string }
  | { kind: 'transitions' }
  | { kind: 'interval'; seconds: number }
  | { kind: 'gauge'; on: boolean }
  | { kind: 'label'; on: boolean; text?: string }
  | { kind: 'pick'; what: 'wallpaper' | 'widgets' }
  | { kind: 'arrange' }
  | { kind: 'fps'; value: number }
  | { kind: 'load' }
  | { kind: 'clock'; action: 'in' | 'out' | 'report' }

export const register: Register = (on, options) => {
  const settings: Settings = {
    image: typeof options.image === 'string' ? options.image.trim() : '',
    folder:
      typeof options.folder === 'string' && options.folder.trim() !== '' ? options.folder.trim() : 'background-images',
    brightness: clamp(Number(options.brightness ?? 35), 0, 100),
    blur: clamp(Number(options.blur ?? 0), 0, 50),
    fade: clamp(Number(options.fade ?? 1.5), 0, 10),
    interval: clamp(Number(options.interval ?? 5), 1, 3600),
    cycleCount: Math.round(clamp(Number(options.cycleCount ?? 3), 2, 100)),
    transition:
      typeof options.transition === 'string' && options.transition.trim() !== '' ? options.transition.trim() : 'fade',
    gauge: options.gauge !== false,
    label: options.label !== false,
    labelText: typeof options.labelText === 'string' ? options.labelText.trim().slice(0, LABEL_MAX) : '',
    widgets: [],
    off: [],
    layout: {},
  }

  const st: Runtime = { settings, current: null, lastSize: null, cycle: null, cycleSpec: null,
    queue: Promise.resolve(),
    gauges: GAUGES.map(spec => ({
      spec,
      level: null,
      resetsAt: null,
      info: '',
      drawn: null,
      from: spec.source === 'context' ? 0 : 100,
    })),
    gaugeTimer: null,
    gaugeQueue: Promise.resolve(),
    gaugeError: null,
    root: null,
    labelDrawn: null,
    specs: [],
    timers: new Map(),
    running: new Set(),
    picker: null,
    editing: null,
    report: null,
    typedLength: 0,
    adding: false,
  }

  on('session.start', async ($, e, next) => {
    const started = await next(e)
    void restore(st, $).catch(error => report($, error))
    return started
  })

  on('session.measure', ($, e, next) => {
    if (st.settings.gauge) {
      void updateGauge(st, $, e.context, e.rateLimits).catch(error => report($, error))
    }
    // After a turn: the branch may have changed.
    void drawLabel(st, $).catch(error => report($, error))
    return next(e)
  })

  on('session.end', async ($, e, next) => {
    if (e.reason === 'clear') {
      // `/clear` (issue #7): the conversation ends but the process goes on, and no
      // session.start follows. Keep everything running and draw it all again.
      void afterClear(st, $).catch(error => report($, error))
      return next(e)
    }
    // Stop the timers but keep the cycle and the setup: the next session here resumes them.
    st.cycle?.cancel()
    st.cycle = null
    st.gaugeTimer?.cancel()
    stopWidgetTimers(st)
    st.editing = null
    st.picker = null
    st.report = null
    st.labelDrawn = null
    if (st.current?.startsWith(LIVE)) {
      await live($, ['stop']).catch(() => undefined)
    }
    await run(st, $, ['clear']).catch(() => undefined)
    return next(e)
  })

  // The Underlay layer is raised with the window's size in the fullscreen
  // layout: draw nothing there, but re-send the image when the size changes.
  on('ui.render', { component: 'Underlay' }, ($, e, next) => {
    if (e.surface === 'terminal' && (e.plugin === undefined || e.plugin === PLUGIN)) {
      const size = `${e.props.columns}x${e.props.rows}`
      if (st.lastSize !== null && size !== st.lastSize && st.current !== null) {
        void refreshScreen(st, $).catch(error => report($, error))
      }
      st.lastSize = size
    }
    return next(e)
  })

  on('ui.render', { component: 'Pane', requestId: PICK_PANE }, ($, e) => {
    const el = $.ui.resolve(e)
    const picker = st.picker
    if (picker === null) {
      return h(el.Text, { dimColor: true }, 'Nothing to choose. Esc closes.') as RenderElement
    }
    // Each handler returns its work: a pane opened before it ends counts as asked for, and may fill the window.
    return pickerView(el, { ...picker, columns: e.props.bodyColumns }, {
      choose: index => choose(st, $, index).catch(error => report($, error)),
      typed: text => typed(st, $, text).catch(error => report($, error)),
      changed: text => changed(st, $, text).catch(error => report($, error)),
      done: () => chooseWidgets(st, $).catch(error => report($, error)),
      cancel: () => closePicker(st, $).catch(error => report($, error)),
    })
  })

  on('ui.render', { component: 'Pane', requestId: ARRANGE_PANE }, ($, e) => {
    const el = $.ui.resolve(e)
    const editing = st.editing
    if (editing === null) {
      return h(el.Text, { dimColor: true }, 'Done. Esc closes.') as RenderElement
    }
    const { cols, rows } = editing.geometry
    const map = canvasMap({ cols, rows }, { columns: e.props.bodyColumns, rows: e.props.scroll.bodyRows }, ARRANGE_HEADER)
    const actions = editing.blocks.flatMap(block =>
      (st.specs.find(spec => spec.id === block.id)?.actions ?? []).map(a => ({ widget: block.id, id: a.id, label: a.label })),
    )
    const docked = e.props.placement === 'dock'
    return arrangeView(el, { docked, blocks: editing.blocks, cols, rows, columns: e.props.bodyColumns, ...map }, actions, {
      action: (widget, id) => void act(st, $, widget, id).catch(error => report($, error)),
      done: () => void finishArrange(st, $, true).catch(error => report($, error)),
    })
  })

  on('ui.render', { component: 'Pane', requestId: HOURS_PANE }, ($, e) => {
    const el = $.ui.resolve(e)
    if (st.report === null) {
      return h(el.Text, { dimColor: true }, 'Say "clock report" again. Esc closes.') as RenderElement
    }
    return hoursView(el, st.report, { close: () => closeReport(st, $).catch(error => report($, error)) })
  })

  on('ui.message', ($, e, next) => {
    if (e.requestId === ARRANGE_PANE && st.editing !== null) {
      const data = e.data as { done?: unknown; places?: Record<string, Cell> }
      moveBlocks(st.editing, data.places ?? {})
      void queuePlace(st, $)
        .then(() => (data.done === true ? finishArrange(st, $, true) : undefined))
        .catch(error => report($, error))
    }
    return next(e)
  })

  on('ui.close', async ($, e, next) => {
    const closed = await next(e)
    // The person closed a pane (Esc, its close mark): the picker is off, the arranging is done.
    if (e.origin.kind === 'person') {
      if (e.id === PICK_PANE && st.picker !== null) {
        st.picker = null
        void redrawBackground(st, $).catch(error => report($, error))
      } else if (e.id === ARRANGE_PANE && st.editing !== null) {
        void finishArrange(st, $, false).catch(error => report($, error))
      } else if (e.id === HOURS_PANE && st.report !== null) {
        st.report = null
        void redrawBackground(st, $).catch(error => report($, error))
      }
    }
    return closed
  })

  // A picture dropped on the terminal while choosing a wallpaper lands in the prompt box: take it from there.
  on('prompt.edit', ($, e, next) => {
    const sources = st.picker?.kind === 'wallpaper' && e.key === undefined ? droppedSources(e.inputText) : null
    if (sources === null) {
      return next(e)
    }
    void addWallpapers(st, $, sources).catch(error => report($, error))
    return { text: e.text, cursor: e.cursor }
  })

  on('prompt.submit', async ($, e, next) => {
    if (e.command !== undefined || e.isMeta === true) {
      return next(e)
    }
    // An open picker also takes its number (or "cancel") from the prompt.
    const reply = e.text.trim().toLowerCase()
    if (st.picker !== null && (reply === 'cancel' || pickNumber(reply, st.picker.items.length) !== null)) {
      void typed(st, $, reply).catch(error => report($, error))
      return { drop: reply === 'cancel' ? 'Cancelled.' : `Picked ${reply}.` }
    }
    if (st.editing !== null && reply === 'done') {
      void finishArrange(st, $, true).catch(error => report($, error))
      return { drop: 'Widgets placed.' }
    }
    // A picture file dropped on the prompt box is an attachment there: Enter adds it.
    const pictures = (e.attachments ?? []).filter(item => item.type === 'image')
    if (st.picker?.kind === 'wallpaper' && pictures.length > 0 && e.text.replace(/\[Image #\d+\]/g, '').trim() === '') {
      // The bytes can only be read while this prompt is being submitted.
      const read: { base64: string; name: string }[] = []
      for (const picture of pictures) {
        const base64 = await readAttachment($, picture.id!).catch(() => null)
        if (base64 !== null) {
          read.push({ base64, name: picture.filename ?? 'dropped' })
        }
      }
      if (read.length > 0) {
        void addWallpapers(st, $, read).catch(error => report($, error))
        void clearDropped($, e.text).catch(error => report($, error))
        return { drop: 'Adding the picture to your wallpapers.' }
      }
    }
    const sources = st.picker?.kind === 'wallpaper' ? droppedSources(e.text) : null
    if (sources !== null) {
      void addWallpapers(st, $, sources).catch(error => report($, error))
      void clearDropped($, e.text).catch(error => report($, error))
      return { drop: 'Adding the picture to your wallpapers.' }
    }
    const command = parseCommand(e.text)
    if (command === null) {
      return next(e)
    }

    switch (command.kind) {
      case 'pick': {
        if (!(await openPicker(st, $, command.what))) {
          return { drop: `No images in ${(await imageFolders($, settings)).join(' or ')}` }
        }
        void clearDropped($, e.text).catch(error => report($, error))
        return {
          drop: command.what === 'wallpaper'
            ? 'Choose a wallpaper: click one or type its number. Esc cancels.'
            : 'Choose widgets: click or type numbers, then Arrange. Esc cancels.',
        }
      }

      case 'fps': {
        const said = await live($, ['fps', String(command.value)]).catch(errorText)
        return { drop: `Live wallpaper: ${said}.` }
      }

      case 'load': {
        return { drop: await live($, ['status']).catch(errorText) }
      }

      case 'arrange': {
        if (!(await openArrange(st, $))) {
          return { drop: 'No widgets to arrange. Say "select widgets".' }
        }
        void clearDropped($, e.text).catch(error => report($, error))
        return { drop: 'Arranging widgets: click the pane to fill the window, drag, then Done.' }
      }

      case 'clock': {
        const said = await (command.action === 'report' ? openReport(st, $) : clockInOut(st, $, command.action))
          .catch(error => `Hours: ${errorText(error)}`)
        void clearDropped($, e.text).catch(error => report($, error))
        return { drop: said }
      }

      case 'stop': {
        const wasCycling = st.cycle !== null
        stopCycle(st, $)
        return { drop: wasCycling ? 'Stopped cycling backgrounds.' : 'Backgrounds were not cycling.' }
      }

      case 'path': {
        stopCycle(st, $)
        const image = command.path
        void show(st, $, image, settings.fade).catch(error => report($, error))
        return { drop: `Changing the background to ${image}` }
      }

      case 'random': {
        stopCycle(st, $)
        const images = await listImages($, settings)
        const choices = images.filter(image => image !== st.current)
        const image = choices[Math.floor(Math.random() * choices.length)]
        if (image === undefined) {
          return { drop: `No other images in ${(await imageFolders($, settings)).join(' or ')}` }
        }
        void show(st, $, image, settings.fade).catch(error => report($, error))
        return { drop: `Changing the background to ${basename(image)}` }
      }

      case 'cycle': {
        stopCycle(st, $)
        // A plain cycle goes through the first few images; a shuffle through the whole folder.
        let images =
          command.folder === null
            ? await listImages($, settings)
            : lines(await tool($, ['list', command.folder, ...(command.recursive ? ['--recursive'] : [])]))
        if (command.folder === null && !command.shuffle) {
          images = images.slice(0, settings.cycleCount)
        }
        const where = command.folder ?? (await imageFolders($, settings)).join(' and ')
        if (images.length < 2) {
          return { drop: `Need at least two images in ${where} to cycle` }
        }
        if (command.shuffle) {
          // Start from a new image; the one showing goes last.
          images = shuffled(images, st.current)
          const showing = images.indexOf(st.current ?? '')
          if (showing >= 0) {
            images.push(...images.splice(showing, 1))
          }
        }
        const index = command.shuffle ? 0 : Math.max(0, images.indexOf(st.current ?? ''))
        if (st.current !== images[index]) {
          void show(st, $, images[index]!, settings.fade).catch(error => report($, error))
        }
        startCycle(st, $, { images, index, where, shuffle: command.shuffle })
        return {
          drop: `${command.shuffle ? 'Shuffling' : 'Cycling'} ${images.length} backgrounds${command.recursive ? ' (recursively)' : ''} from ${where} every ${settings.interval}s, ${settings.transition} transition (${settings.fade}s). Say "stop cycling" to stop.`,
        }
      }

      case 'brightness':
      case 'blur': {
        const field = command.kind
        if (st.current?.startsWith(LIVE)) {
          return { drop: `The live wallpaper has no ${field} setting.` }
        }
        const [min, max] = field === 'brightness' ? [0, 100] : [0, 50]
        const before = settings[field]
        const value = Math.round(clamp(command.set ?? before + (command.by ?? 0), min, max))
        if (value === before) {
          return { drop: `Background ${field} is already ${value}.` }
        }
        settings[field] = value
        // Show it first (a quick fade), then save: saving the option reloads the mod.
        if (st.current !== null) {
          await show(st, $, st.current, Math.min(settings.fade, 0.6), 'fade').catch(error => report($, error))
        }
        await saveProject(st, $)
        const saved = await saveOption($, field, value)
        return {
          drop: `Background ${field} ${value > before ? 'raised' : 'lowered'} to ${value}${field === 'brightness' ? '%' : ''}${saved ? '' : ' (for this session; could not save it)'}.`,
        }
      }

      case 'interval': {
        settings.interval = command.seconds
        if (st.cycleSpec !== null) {
          startCycle(st, $, st.cycleSpec)
        }
        // Saving the option reloads the mod; the cycle carries on from its saved place.
        const saved = await saveOption($, 'interval', command.seconds)
        return {
          drop: `Background cycle interval set to ${command.seconds}s${st.cycleSpec === null ? ' (for the next "cycle backgrounds")' : ''}${saved ? '' : ' (for this session; could not save it)'}.`,
        }
      }

      case 'gauge': {
        if (!command.on) {
          if (!settings.gauge) {
            return { drop: 'The token gauges are already hidden.' }
          }
          settings.gauge = false
          st.gaugeTimer?.cancel()
          await clearGauges($)
          await saveChoice(st, $)
          await saveProject(st, $)
          const saved = await saveOption($, 'gauge', false)
          return { drop: `Token gauges hidden${saved ? '' : ' (for this session; could not save it)'}.` }
        }
        const wasOn = settings.gauge
        if (wasOn && settings.off.length === 0 && st.gaugeError === null && st.gauges.some(gauge => gauge.drawn !== null)) {
          return { drop: 'The token gauges are already shown.' }
        }
        // Off, failed before (librsvg installed since?), or not drawn yet: (re)start them.
        settings.gauge = true
        settings.off = []
        st.gaugeError = null
        await saveChoice(st, $)
        await startGauge(st, $).catch(error => {
          st.gaugeError ??= errorText(error)
        })
        await saveProject(st, $)
        const saved = wasOn || (await saveOption($, 'gauge', true))
        return { drop: gaugeStatus(st) + (saved ? '' : ' (For this session; could not save it.)') }
      }

      case 'transitions': {
        const names = lines(await tool($, ['transitions']))
        return { drop: `Transitions (now: ${settings.transition}): ${names.join(', ')}` }
      }

      case 'transition': {
        const names = lines(await tool($, ['transitions']))
        const name = names.find(known => known === command.name)
        if (name === undefined) {
          // Not built yet: let the model add it to the mod, then set it.
          return next({ ...e, context: [...(e.context ?? []), newTransitionContext(command.name, names)] })
        }
        settings.transition = name
        await saveProject(st, $)
        const saved = await saveOption($, 'transition', name)
        return { drop: `Background transition set to ${name}${saved ? '' : ' (for this session; could not save it)'}.` }
      }

      case 'label': {
        const text = command.text === undefined ? settings.labelText : command.text.slice(0, LABEL_MAX)
        if (settings.label === command.on && text === settings.labelText && (!command.on || st.labelDrawn !== null)) {
          return { drop: `The background label is already ${command.on ? 'shown' : 'hidden'}.` }
        }
        const textChanged = text !== settings.labelText
        settings.label = command.on
        settings.labelText = text
        st.labelDrawn = null
        let said: string
        if (command.on) {
          said = await drawLabel(st, $)
            .then(shown => `Background label: ${shown}.`)
            .catch(error => `The background label cannot render: ${errorText(error)}`)
        } else {
          await overlay($, ['--slot', 'label', '--clear']).catch(() => undefined)
          said = 'Background label hidden.'
        }
        await saveProject(st, $)
        // Saved as the default for directories with no setup of their own (this reloads the mod).
        const saved = (await saveOption($, 'label', command.on)) && (!textChanged || (await saveOption($, 'labelText', text)))
        return { drop: said + (saved ? '' : ' (For this session; could not save it.)') }
      }
    }
  })
}

// ---------------------------------------------------------------------------
// Running the helper.

/** Runs the helper on the terminal: `show`, `refresh`, `clear`. */
async function helper($: Dollar, args: string[]): Promise<string> {
  const env = await $.process.hookEnv()
  const pid = env.CLAUDE_PID
  if (pid === undefined) {
    throw new Error('CLAUDE_PID is not set')
  }
  const cache = `${env.CLAUDE_PLUGIN_DATA ?? `${$.plugin.root}/.cache`}/kitty`
  return tool($, ['--pid', pid, '--cache', cache, ...args])
}

/** Runs the helper as is: `transitions`, `list DIR [--recursive]` too. */
async function tool($: Dollar, args: string[]): Promise<string> {
  const { exitCode, stdout, stderr } = await $.process.run(
    ['python3', `${$.plugin.root}/scripts/kitty_bg.py`, ...args],
    { timeoutMs: 60_000 },
  )
  const said = stdout.trim() || stderr.trim().split('\n').at(-1) || `exit ${exitCode}`
  if (exitCode !== 0) {
    throw new Error(said)
  }
  return said
}

function run(st: Runtime, $: Dollar, args: string[]): Promise<string> {
  return inTurn(st, () => helper($, args))
}

/** One write to the terminal at a time. */
function inTurn(st: Runtime, job: () => Promise<string>): Promise<string> {
  const result = st.queue.then(job)
  st.queue = result.catch(() => undefined)
  return result
}

/** Runs scripts/live.py: the moving wallpapers. */
async function live($: Dollar, args: string[]): Promise<string> {
  const env = await $.process.hookEnv()
  const cache = `${env.CLAUDE_PLUGIN_DATA ?? `${$.plugin.root}/.cache`}/kitty`
  const { exitCode, stdout, stderr } = await $.process.run(
    ['python3', `${$.plugin.root}/scripts/live.py`, '--cache', cache, '--pid', env.CLAUDE_PID ?? '0', ...args],
    { timeoutMs: 120_000 },
  )
  const said = stdout.trim() || stderr.trim().split('\n').at(-1) || `exit ${exitCode}`
  if (exitCode !== 0) {
    throw new Error(said)
  }
  return said
}

/** Sends what is on screen again, after a resize, a `/clear` or arranging. */
async function refreshScreen(st: Runtime, $: Dollar): Promise<void> {
  if (st.current?.startsWith(LIVE)) {
    await run(st, $, ['refresh', '--overlays-only'])
    await live($, ['redraw'])
  } else {
    await run(st, $, ['refresh'])
  }
}

async function show(st: Runtime, $: Dollar, image: string, fade: number, transition?: string): Promise<string> {
  const wasLive = st.current?.startsWith(LIVE) === true
  let said: string
  if (image.startsWith(LIVE)) {
    said = await inTurn(st, () => live($, ['start', image.slice(LIVE.length)]))
  } else {
    if (wasLive) {
      await inTurn(st, () => live($, ['stop']))
    }
    said = await run(st, $, showArgs(st.settings, image, fade, transition))
  }
  st.current = image
  await saveProject(st, $)
  return said
}

/** The helper's `show` arguments (tests/test_prompts.py runs them through the helper's parser). */
function showArgs(settings: Settings, image: string, fade: number, transition?: string): string[] {
  return [
    'show',
    '--brightness',
    String(settings.brightness),
    '--blur',
    String(settings.blur),
    '--fade',
    String(fade),
    '--transition',
    transition ?? settings.transition,
    // The path last, after `--`: a name starting with "-" is still a path.
    '--',
    image,
  ]
}

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

function report($: Dollar, error: unknown): void {
  const message = errorText(error)
  $.ui.toast(`${PLUGIN}: ${message}`)
  $.ui.log(`${PLUGIN}: ${message}`, { to: 'debug' })
}

/** Saves one of the mod's options, as the config menu would, so it stays. */
async function saveOption($: Dollar, field: string, value: string | number | boolean): Promise<boolean> {
  const rows = await $.config.list()
  const row = rows.find(r => r.key.startsWith(PLUGIN) && r.key.endsWith(`.${field}`))
  if (row === undefined) {
    return false
  }
  const result = await $.config.set({ key: row.key, value })
  return !('deny' in result && result.deny !== undefined)
}

function newTransitionContext(name: string, known: string[]): string {
  return [
    `kitty-mod: the person asked for a background transition named "${name}", which the mod does not have yet.`,
    `Known transitions: ${known.join(', ')}.`,
    'If one of those is what they mean, say so. Otherwise add it to the mod: define it in scripts/kitty_bg.py',
    "(an entry in CUSTOM, an ffmpeg xfade custom expression), keep README.md's transition list up to date,",
    `then set it as the mod's \`transition\` option, so next time "use the ${name} transition" is handled by the mod alone.`,
  ].join(' ')
}

function lines(text: string): string[] {
  return text.split('\n').map(line => line.trim()).filter(line => line !== '')
}

function startCycle(st: Runtime, $: Dollar, spec: CycleSpec): void {
  st.cycle?.cancel()
  st.cycleSpec = spec
  void saveCycle($, spec)
  void saveProject(st, $)
  st.cycle = $.clock.every(st.settings.interval * 1000, () => {
    const current = st.cycleSpec
    if (current === null) {
      return
    }
    current.index = (current.index + 1) % current.images.length
    if (current.index === 0 && current.shuffle === true) {
      // A new order every round, not starting with the image just shown.
      current.images = shuffled(current.images, current.images.at(-1) ?? null)
    }
    void saveCycle($, current)
    void show(st, $, current.images[current.index]!, st.settings.fade).catch(error => {
      stopCycle(st, $)
      report($, error)
    })
  })
}

function stopCycle(st: Runtime, $: Dollar): void {
  st.cycle?.cancel()
  st.cycle = null
  if (st.cycleSpec !== null) {
    st.cycleSpec = null
    void saveCycle($, null)
    void saveProject(st, $)
  }
}

async function cycleFile($: Dollar): Promise<string> {
  const env = await $.process.hookEnv()
  return `${env.CLAUDE_PLUGIN_DATA ?? `${$.plugin.root}/.cache`}/kitty/cycle.json`
}

async function saveCycle($: Dollar, spec: CycleSpec | null): Promise<void> {
  const path = await cycleFile($)
  if (spec === null) {
    await $.fs.remove(path).catch(() => undefined)
  } else {
    await $.fs.write(path, JSON.stringify(spec))
  }
}

async function loadCycle($: Dollar): Promise<CycleSpec | null> {
  try {
    const spec = JSON.parse(await $.fs.read(await cycleFile($))) as CycleSpec
    return validCycle(spec) ? spec : null
  } catch {
    return null
  }
}

function validCycle(spec: CycleSpec): boolean {
  return (
    Array.isArray(spec.images) &&
    spec.images.length >= 2 &&
    spec.images.every(image => typeof image === 'string') &&
    Number.isInteger(spec.index) &&
    spec.index >= 0 &&
    spec.index < spec.images.length
  )
}

/** A random order; `avoidFirst` is not put first (so a new round does not repeat it). */
function shuffled(images: string[], avoidFirst: string | null): string[] {
  const out = [...images]
  for (let i = out.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1))
    ;[out[i], out[j]] = [out[j]!, out[i]!]
  }
  if (out.length > 1 && out[0] === avoidFirst) {
    ;[out[0], out[1]] = [out[1]!, out[0]!]
  }
  return out
}

// ---------------------------------------------------------------------------
// The token gauges.

type ContextReading = { percent?: number; tokens?: number; window: number }
type RateLimitReading = { kind: string; percentUsed: number; resetsAt?: string }

/** Draws the gauges from the last readings kept, then from the session's usage now; ticks the reset times. */
async function startGauge(st: Runtime, $: Dollar): Promise<void> {
  st.gaugeTimer?.cancel()
  if (!st.settings.gauge) {
    await clearGauges($)
    return
  }
  const kept = await loadGauges($)
  const drawn = await drawnSlots($)
  for (const slot of st.settings.off) {
    if (GAUGE_IDS.includes(slot) && drawn.includes(slot)) {
      await overlay($, ['--slot', slot, '--clear'])
    }
  }
  for (const gauge of st.gauges) {
    const last = kept[gauge.spec.slot]
    if (last === undefined) {
      continue
    }
    gauge.level = last.level
    gauge.resetsAt = last.resetsAt
    gauge.info = last.info ?? ''
    gauge.from = last.level
    // After a reload `refresh` has brought the last overlay back; after a session's end it was cleared.
    gauge.drawn = drawn.includes(gauge.spec.slot) ? last.drawn : null
  }
  const usage = await $.session.usage()
  await updateGauge(st, $, usage.context, usage.rateLimits)
  if (st.editing !== null) {
    return // arranging: the widgets are out of their timers until Done
  }
  tickGauges(st, $)
}

/** Redraws the gauges every 30 s, so the time to the reset moves. */
function tickGauges(st: Runtime, $: Dollar): void {
  st.gaugeTimer?.cancel()
  st.gaugeTimer = $.clock.every(30_000, () => {
    for (const gauge of st.gauges) {
      void drawGauge(st, $, gauge).catch(error => report($, error))
    }
  })
}

async function updateGauge(st: Runtime, $: Dollar, context: ContextReading, rateLimits: RateLimitReading[]): Promise<void> {
  for (const gauge of st.gauges) {
    if (gauge.spec.source === 'context') {
      const reading = contextGauge(context, gauge.level !== null)
      if (reading === null) {
        continue // nothing measured yet, and it shows the last reading
      }
      gauge.level = reading.level
      gauge.info = reading.info
    } else {
      const window = rateLimits.find(limit => limit.kind === gauge.spec.source)
      if (window === undefined) {
        continue // off a subscription, or nothing measured yet
      }
      gauge.level = Math.round(clamp(100 - window.percentUsed, 0, 100))
      gauge.resetsAt = window.resetsAt ?? null
    }
    await drawGauge(st, $, gauge)
  }
}

/**
 * The context gauge's level and text. Before the first response is measured
 * there is no percent: it is worked out from the tokens when they are known,
 * else the gauge waits at empty ("—"), unless it already shows a reading.
 */
function contextGauge(context: ContextReading, hasReading: boolean): { level: number; info: string } | null {
  const info = context.tokens === undefined ? '' : `${kilo(context.tokens)} / ${kilo(context.window)}`
  if (context.percent !== undefined && Number.isFinite(context.percent)) {
    return { level: Math.round(clamp(context.percent, 0, 100)), info }
  }
  if (context.tokens !== undefined && context.window > 0) {
    return { level: Math.round(clamp((100 * context.tokens) / context.window, 0, 100)), info }
  }
  return hasReading ? null : { level: 0, info: '—' }
}

/** What "show the gauge" answers, after (re)starting the gauges. */
function gaugeStatus(st: Runtime): string {
  if (st.gaugeError !== null) {
    return `The token gauges cannot render: ${st.gaugeError}`
  }
  if (st.gauges.every(gauge => gauge.level === null)) {
    return 'The token gauges are on. They show after the first reply.'
  }
  const waiting = st.gauges.filter(gauge => gauge.level === null).map(gauge => gauge.spec.label)
  return `Token gauges shown${waiting.length > 0 ? ` (${waiting.join(' and ')} after the first reply)` : ''}.`
}

/** Renders a gauge when its level or reset text changed; the needle eases from where it was. */
async function drawGauge(st: Runtime, $: Dollar, gauge: Gauge): Promise<void> {
  if (!isOn(st.settings, gauge.spec.slot) || st.editing !== null || gauge.level === null || st.gaugeError !== null) {
    return
  }
  const text =
    gauge.spec.source === 'context'
      ? gauge.info
      : gauge.resetsAt === null
        ? ''
        : formatReset(Date.parse(gauge.resetsAt) - (await $.clock.now()))
  const drawn = `${gauge.level}|${text}`
  if (drawn === gauge.drawn) {
    return
  }
  const before = gauge.drawn === null ? gauge.from : Number(gauge.drawn.split('|')[0])
  gauge.drawn = drawn
  const level = gauge.level
  const breathe = gauge.spec.breatheAbove !== undefined && level > gauge.spec.breatheAbove
  const job = st.gaugeQueue.then(() =>
    overlay($, [
      `${$.plugin.root}/${gauge.spec.template}`,
      '--slot', gauge.spec.slot,
      '--set', `label=${gauge.spec.label}`, '--set', `level=${level}`,
      '--set', `reset=${text}`, '--set', `info=${text}`, '--set', 'breath=0',
      ...(breathe ? ['--breathe', 'breath', '--period', '2.4'] : []),
      '--from', `level=${before}`,
      '--seconds', String(level === before ? 0 : Math.min(3, 1 + Math.abs(level - before) / 25)),
      '--size', String(GAUGE_SIZE),
      ...placement(st.settings, gauge.spec.slot, gaugePlace(gauge.spec)),
    ]),
  )
  st.gaugeQueue = job.catch(() => undefined)
  try {
    await job
    await saveGauges($, st.gauges)
  } catch (error) {
    // One message, not one every 30 s (an ffmpeg without librsvg, say); "show the gauge"
    // or a reload tries again, and says why it failed.
    st.gaugeError = errorText(error)
    gauge.drawn = null
    throw error
  }
}

async function drawnSlots($: Dollar): Promise<string[]> {
  return lines(await helper($, ['drawn']).catch(() => ''))
}

async function clearGauges($: Dollar): Promise<void> {
  for (const spec of GAUGES) {
    await overlay($, ['--slot', spec.slot, '--clear']).catch(() => undefined)
  }
}

function overlay($: Dollar, args: string[]): Promise<string> {
  return helper($, ['overlay', ...args])
}

/** 124000 -> "124k", 1000000 -> "1M". */
function kilo(tokens: number): string {
  if (tokens >= 1_000_000) {
    return `${Number((tokens / 1_000_000).toFixed(1))}M`
  }
  return tokens >= 1000 ? `${Math.round(tokens / 1000)}k` : String(tokens)
}

function formatReset(ms: number): string {
  if (!Number.isFinite(ms) || ms <= 0) {
    return ''
  }
  const minutes = Math.ceil(ms / 60_000)
  const hours = Math.floor(minutes / 60)
  const days = Math.floor(hours / 24)
  if (days > 0) {
    return `${days}d ${hours % 24}h`
  }
  return hours > 0 ? `${hours}h ${minutes % 60}m` : `${minutes}m`
}

type KeptGauge = { level: number; resetsAt: string | null; info?: string; drawn: string }

async function gaugeFile($: Dollar): Promise<string> {
  const env = await $.process.hookEnv()
  return `${env.CLAUDE_PLUGIN_DATA ?? `${$.plugin.root}/.cache`}/kitty/gauges.json`
}

async function saveGauges($: Dollar, gauges: Gauge[]): Promise<void> {
  const kept: Record<string, KeptGauge> = {}
  for (const gauge of gauges) {
    if (gauge.level !== null && gauge.drawn !== null) {
      kept[gauge.spec.slot] = { level: gauge.level, resetsAt: gauge.resetsAt, info: gauge.info, drawn: gauge.drawn }
    }
  }
  await $.fs.write(await gaugeFile($), JSON.stringify(kept))
}

async function loadGauges($: Dollar): Promise<Record<string, KeptGauge>> {
  try {
    const kept = JSON.parse(await $.fs.read(await gaugeFile($))) as Record<string, KeptGauge>
    return typeof kept === 'object' && kept !== null ? kept : {}
  } catch {
    return {}
  }
}

// ---------------------------------------------------------------------------
// Widgets: what is chosen, where each one is, and the program widgets' runs.

const LABEL_PLACE = { corner: 'br' as const, marginX: LABEL_MARGIN_X, margin: LABEL_MARGIN }

function gaugePlace(spec: GaugeSpec) {
  return { corner: 'tr' as const, marginX: GAUGE_MARGIN + spec.position * (GAUGE_SIZE + GAUGE_GAP), margin: GAUGE_MARGIN }
}

/** The helper's placement arguments: where the widget was moved to (cells), else its default (pixels). */
function placement(
  settings: Settings, id: string, fallback: { corner: string; marginX: number; margin: number },
): string[] {
  const spot = settings.layout?.[id]
  return spot === undefined
    ? ['--margin', String(fallback.margin), '--margin-x', String(fallback.marginX), '--corner', fallback.corner]
    : ['--units', 'cells', '--margin', String(spot.y), '--margin-x', String(spot.x), '--corner', spot.corner]
}

function isOn(settings: Settings, id: string): boolean {
  if (GAUGE_IDS.includes(id)) {
    return settings.gauge && !settings.off?.includes(id)
  }
  return id === 'label' ? settings.label : settings.widgets.includes(id)
}

/** A widget's overlay slot in the helper. */
function slotOf(id: string): string {
  return GAUGE_IDS.includes(id) || id === 'label' ? id : `w-${id}`
}

/** The program widgets: a folder each, the person's (data folder) before the shipped ones. */
async function loadSpecs($: Dollar): Promise<WidgetSpec[]> {
  const specs: WidgetSpec[] = []
  for (const folder of [`${await dataFolder($)}/widgets`, `${$.plugin.root}/widgets`]) {
    const entries = await $.fs.list(folder).catch(() => [])
    for (const entry of [...entries].sort((a, b) => a.name.localeCompare(b.name))) {
      if (entry.kind !== 'dir' || specs.some(spec => spec.id === entry.name)) {
        continue
      }
      const dir = `${folder}/${entry.name}`
      const spec = parseManifest(await $.fs.read(`${dir}/widget.json`).catch(() => ''), entry.name, dir)
      if (spec !== null) {
        specs.push(spec)
      }
    }
  }
  return specs
}

async function choiceFile($: Dollar): Promise<string> {
  return `${await dataFolder($)}/kitty/widgets.json`
}

/** The last choice of widgets made anywhere: what a directory with no setup starts from. */
async function loadChoice($: Dollar) {
  try {
    return parseChoice(JSON.parse(await $.fs.read(await choiceFile($))))
  } catch {
    return {}
  }
}

async function saveChoice(st: Runtime, $: Dollar): Promise<void> {
  const { widgets, off, layout } = st.settings
  await $.fs
    .write(await choiceFile($), JSON.stringify({ widgets, off, layout }))
    .catch(error => report($, `could not save the widgets: ${errorText(error)}`))
  await saveProject(st, $)
}

/** Runs a widget's program: the mod's JSON on its stdin, an SVG back, kept in a file for the helper. */
async function runWidget(
  st: Runtime, $: Dollar, spec: WidgetSpec, mode: 'background' | 'edit' | 'preview', action?: string,
): Promise<{ path: string; every?: number }> {
  const data = await dataFolder($)
  const done = await $.process.run(spec.command, {
    cwd: spec.dir,
    timeoutMs: 20_000,
    stdin: JSON.stringify({
      id: spec.id, mode, action, width: spec.width, height: spec.height,
      root: st.root, state_dir: `${data}/widget-state`,
    }),
  })
  const out = done.exitCode === 0 ? parseOutput(done.stdout) : null
  if (out === null) {
    const why = done.stderr.trim().split('\n').at(-1) || (done.exitCode === 0 ? 'printed no SVG' : `exit ${done.exitCode}`)
    throw new Error(`widget ${spec.id}: ${why}`)
  }
  const path = `${data}/kitty/widgets/${spec.id}.svg`
  await $.fs.write(path, out.svg)
  return { path, ...(out.every === undefined ? {} : { every: out.every }) }
}

/** Runs a program widget and draws it where it goes: under the text, or over it while arranging. */
async function drawWidget(st: Runtime, $: Dollar, spec: WidgetSpec, action?: string): Promise<void> {
  st.running.add(spec.id)
  try {
    const out = await runWidget(st, $, spec, st.editing === null ? 'background' : 'edit', action)
    const block = st.editing?.blocks.find(b => b.id === spec.id)
    if ((st.editing !== null && block === undefined) || !isOn(st.settings, spec.id)) {
      return
    }
    const job = st.gaugeQueue.then(() =>
      overlay($, [
        out.path, '--raw', '--slot', slotOf(spec.id), '--size', String(spec.width), '--height', String(spec.height),
        ...(block === undefined
          ? placement(st.settings, spec.id, spec.place ?? { corner: 'tl', marginX: 40, margin: 40 })
          : ['--units', 'cells', '--corner', 'tl', '--margin', String(block.row), '--margin-x', String(block.col), '--front']),
      ]),
    )
    st.gaugeQueue = job.catch(() => undefined)
    await job
    // The widget decides how often it runs: its manifest, or what it last said.
    if (st.editing === null) {
      schedule(st, $, spec, out.every ?? spec.every)
    }
  } finally {
    st.running.delete(spec.id)
  }
}

function schedule(st: Runtime, $: Dollar, spec: WidgetSpec, every: number): void {
  if (st.timers.get(spec.id)?.every === every) {
    return
  }
  st.timers.get(spec.id)?.cancel()
  const timer = $.clock.every(every * 1000, () => {
    if (st.running.has(spec.id)) {
      return // the last run has not finished
    }
    void drawWidget(st, $, spec).catch(error => {
      // One message, not one every run; choosing it again (or a new session) retries.
      st.timers.get(spec.id)?.cancel()
      st.timers.delete(spec.id)
      report($, error)
    })
  })
  st.timers.set(spec.id, { every, cancel: () => timer.cancel() })
}

function stopWidgetTimers(st: Runtime): void {
  for (const timer of st.timers.values()) {
    timer.cancel()
  }
  st.timers.clear()
}

async function drawWidgets(st: Runtime, $: Dollar): Promise<void> {
  for (const spec of st.specs.filter(spec => isOn(st.settings, spec.id))) {
    await drawWidget(st, $, spec).catch(error => report($, error))
  }
}

/** At session start: find the widgets, draw the chosen ones and take away the others left on screen. */
async function startWidgets(st: Runtime, $: Dollar): Promise<void> {
  stopWidgetTimers(st)
  st.specs = await loadSpecs($)
  const drawn = await drawnSlots($)
  for (const spec of st.specs.filter(spec => !isOn(st.settings, spec.id))) {
    if (drawn.includes(slotOf(spec.id))) {
      await overlay($, ['--slot', slotOf(spec.id), '--clear'])
    }
  }
  await drawWidgets(st, $)
}

// ---------------------------------------------------------------------------
// Hours: the shipped widget's program keeps the log and counts it.

async function hours(st: Runtime, $: Dollar, action: 'in' | 'out' | 'report'): Promise<string> {
  const root = st.root ?? (await $.session.root())
  const { exitCode, stdout, stderr } = await $.process.run(
    ['python3', `${$.plugin.root}/widgets/hours/widget.py`, action, root],
    { timeoutMs: 20_000 },
  )
  if (exitCode !== 0) {
    throw new Error(stderr.trim().split('\n').at(-1) || `exit ${exitCode}`)
  }
  return stdout.trim()
}

/** Clocks in or out, then shows today's total at once; clocking in adds the widget to this directory. */
async function clockInOut(st: Runtime, $: Dollar, action: 'in' | 'out'): Promise<string> {
  const said = await hours(st, $, action)
  if (action === 'in' && !st.settings.widgets.includes('hours')) {
    st.settings.widgets = [...st.settings.widgets, 'hours']
    await saveProject(st, $)
  }
  st.specs = await loadSpecs($)
  const spec = st.specs.find(spec => spec.id === 'hours')
  if (spec !== undefined && isOn(st.settings, spec.id)) {
    void drawWidget(st, $, spec).catch(error => report($, error))
  }
  return said
}

async function openReport(st: Runtime, $: Dollar): Promise<string> {
  st.report = JSON.parse(await hours(st, $, 'report')) as HoursReport
  await $.ui.open({ id: HOURS_PANE, title: 'Hours', focus: true, placement: 'full', closeOnEscape: true })
  $.ui.invalidate('ui.render')
  return 'Hours report opened. Esc closes it.'
}

async function closeReport(st: Runtime, $: Dollar): Promise<void> {
  st.report = null
  await $.ui.close({ id: HOURS_PANE })
  await redrawBackground(st, $)
}

// ---------------------------------------------------------------------------
// Choosing: thumbnails of the wallpapers or the widgets, in a full pane.

/** The moving wallpapers as picker cards; their thumbnails carry a play mark. */
async function liveItems($: Dollar): Promise<PickItem[]> {
  try {
    const found = JSON.parse(await live($, ['list'])) as { id: string; title: string; description: string; thumb: string | null }[]
    return found.map(one => ({
      id: LIVE + one.id, title: `\u25b6 ${one.title}`, description: one.description, thumb: one.thumb, width: 390, height: 210,
    }))
  } catch {
    return []
  }
}

async function openPicker(st: Runtime, $: Dollar, kind: 'wallpaper' | 'widgets'): Promise<boolean> {
  if (st.editing !== null) {
    await finishArrange(st, $, true)
  }
  let items: PickItem[]
  let chosen: string[] = []
  if (kind === 'wallpaper') {
    const images = (await listImages($, st.settings)).slice(0, MAX_THUMBNAILS)
    items = images.map(image => ({
      id: image, title: basename(image), description: '', thumb: null, width: 390, height: 210,
    }))
    items.unshift(...(await liveItems($)))
    chosen = st.current === null ? [] : [st.current]
    if (items.length === 0) {
      return false
    }
  } else {
    st.specs = await loadSpecs($)
    const all = [...BUILTINS, ...st.specs]
    items = all.map(spec => ({
      id: spec.id, title: spec.title, description: spec.description, thumb: null, width: spec.width, height: spec.height,
    }))
    chosen = all.filter(spec => isOn(st.settings, spec.id)).map(spec => spec.id)
  }
  const picker = { kind, items, chosen, loading: true }
  st.picker = picker
  st.typedLength = 0
  await $.ui.open({
    id: PICK_PANE, title: kind === 'wallpaper' ? 'Wallpapers' : 'Widgets',
    focus: true, placement: 'full', closeOnEscape: true,
  })
  $.ui.invalidate('ui.render')
  void loadThumbs(st, $, picker).catch(error => report($, error))
  return true
}

/**
 * The engine puts a dropped command's words back in the prompt box; take them
 * out, so a later click on the pane fills the window and Enter does not repeat it.
 */
async function clearDropped($: Dollar, typed: string): Promise<void> {
  for (let tries = 0; tries < DROP_TRIES; tries++) {
    await $.clock.sleep(DROP_WAIT_MS)
    if ((await $.prompt.read()).text.trim() === typed.trim()) {
      await $.prompt.fill({ text: '' })
      return
    }
  }
}

/** Fills the thumbnails in, a batch at a time, while the picker is still the one open. */
async function loadThumbs(st: Runtime, $: Dollar, picker: Omit<PickModel, 'columns'>): Promise<void> {
  const cache = `${await dataFolder($)}/kitty`
  for (let at = 0; at < picker.items.length && st.picker === picker; at += THUMB_BATCH) {
    const batch = picker.items.slice(at, at + THUMB_BATCH)
    if (picker.kind === 'wallpaper') {
      const stills = batch.filter(item => !item.id.startsWith(LIVE))
      if (stills.length > 0) {
        const paths = JSON.parse(await tool($, ['--cache', cache, 'thumbs', ...stills.map(item => item.id)])) as (string | null)[]
        stills.forEach((item, i) => (item.thumb = paths[i] ?? null))
      }
    } else {
      for (const item of batch) {
        item.thumb = await widgetPreview(st, $, item.id).catch(() => null)
      }
    }
    $.ui.invalidate('ui.render')
  }
  picker.loading = false
  $.ui.invalidate('ui.render')
}

/** A widget drawn once to a small PNG: a gauge from its template, a program widget by running it. */
async function widgetPreview(st: Runtime, $: Dollar, id: string): Promise<string> {
  const cache = `${await dataFolder($)}/kitty`
  const spec = [...BUILTINS, ...st.specs].find(spec => spec.id === id)!
  let args: string[]
  const gauge = st.gauges.find(gauge => gauge.spec.slot === id)
  if (gauge !== undefined) {
    args = [
      `${$.plugin.root}/${gauge.spec.template}`,
      '--set', `label=${gauge.spec.label}`, '--set', `level=${gauge.level ?? 60}`,
      '--set', 'reset=', '--set', `info=${gauge.info}`, '--set', 'breath=0',
    ]
  } else if (id === 'label') {
    const { name, branch } = await labelValues($, st.root ?? (await $.session.root()), st.settings.labelText)
    args = [`${$.plugin.root}/overlays/label.svg`, '--set', `name=${name}`, '--set', `branch=${branch}`]
  } else {
    args = [(await runWidget(st, $, spec, 'preview')).path, '--raw']
  }
  return tool($, ['--cache', cache, 'render', ...args, '--size', String(spec.width), '--height', String(spec.height)])
}

/** A picture picked, or a widget added or taken away. */
async function choose(st: Runtime, $: Dollar, index: number): Promise<void> {
  const picker = st.picker
  const item = picker?.items[index]
  if (picker === null || item === undefined) {
    return
  }
  if (picker.kind === 'widgets') {
    picker.chosen = picker.chosen.includes(item.id)
      ? picker.chosen.filter(id => id !== item.id)
      : [...picker.chosen, item.id]
    $.ui.invalidate('ui.render')
    return
  }
  await closePicker(st, $, false)
  stopCycle(st, $)
  await show(st, $, item.id, st.settings.fade)
}

async function typed(st: Runtime, $: Dollar, text: string): Promise<void> {
  const picker = st.picker
  if (picker === null) {
    return
  }
  const sources = picker.kind === 'wallpaper' ? droppedSources(text) : null
  const index = pickNumber(text, picker.items.length)
  if (sources !== null) {
    await addWallpapers(st, $, sources)
  } else if (index !== null) {
    await choose(st, $, index)
  } else if (/^\s*(?:cancel|q)\s*$/i.test(text)) {
    await closePicker(st, $)
  } else if (text.trim() === '' && picker.kind === 'widgets') {
    await chooseWidgets(st, $)
  } else {
    $.ui.toast(`${PLUGIN}: type a number from 1 to ${picker.items.length}, or "cancel"`)
  }
}

/** A drop arrives in one change; typing adds a letter at a time and waits for Enter. */
async function changed(st: Runtime, $: Dollar, text: string): Promise<void> {
  const grown = text.length - st.typedLength
  st.typedLength = text.length
  const sources = st.picker?.kind === 'wallpaper' && grown > 1 ? droppedSources(text) : null
  if (sources !== null) {
    await addWallpapers(st, $, sources)
  }
}

/** A submitted prompt's picture, whole, as base64; null when the engine cannot give it. */
async function readAttachment($: Dollar, id: string): Promise<string | null> {
  const bytes: string[] = []
  let offset: number | undefined
  do {
    const media = await $.prompt.media({ id, ...(offset === undefined ? {} : { offset }) })
    if (!('base64' in media) || media.base64 === undefined) {
      return null
    }
    bytes.push(media.base64)
    offset = media.next
  } while (offset !== undefined)
  return bytes.join('')
}

/**
 * Copies or downloads dropped pictures (paths and addresses, or attached bytes)
 * into the person's images folder, and shows the last one.
 */
async function addWallpapers(st: Runtime, $: Dollar, sources: (string | { base64: string; name: string })[]): Promise<void> {
  if (st.adding) {
    return
  }
  st.adding = true
  try {
    $.ui.toast(`${PLUGIN}: adding ${sources.length === 1 ? 'the picture' : `${sources.length} pictures`}…`)
    const [folder] = await imageFolders($, st.settings)
    const added: string[] = []
    for (const source of sources) {
      const { exitCode, stdout, stderr } = await $.process.run(
        ['python3', `${$.plugin.root}/scripts/add_image.py`, folder!,
          ...(typeof source === 'string' ? [source] : ['-', source.name])],
        { timeoutMs: 90_000, ...(typeof source === 'string' ? {} : { stdin: source.base64 }) },
      )
      if (exitCode === 0) {
        added.push(stdout.trim())
      } else {
        report($, stdout.trim() || stderr.trim().split('\n').at(-1) || `exit ${exitCode}`)
      }
    }
    const image = added.at(-1)
    if (image === undefined) {
      return // the picker stays, to try again
    }
    if (st.picker !== null) {
      await closePicker(st, $, false)
    }
    stopCycle(st, $)
    await show(st, $, image, st.settings.fade)
    $.ui.toast(`${PLUGIN}: added ${added.length === 1 ? basename(image) : `${added.length} pictures`} to your wallpapers`)
  } finally {
    st.adding = false
  }
}

async function closePicker(st: Runtime, $: Dollar, redraw = true): Promise<void> {
  st.picker = null
  await $.ui.close({ id: PICK_PANE })
  if (redraw) {
    await redrawBackground(st, $)
  }
}

/** A full pane may have painted over the images: send the background again. */
async function redrawBackground(st: Runtime, $: Dollar): Promise<void> {
  await $.clock.sleep(PANE_SETTLE_MS)
  if (st.current !== null) {
    await refreshScreen(st, $)
  }
}

/** The widgets picker's "Arrange": adds and takes away what changed, then arranges what is left. */
async function chooseWidgets(st: Runtime, $: Dollar): Promise<void> {
  const picker = st.picker
  if (picker === null || picker.kind !== 'widgets') {
    return
  }
  const chosen = new Set(picker.chosen)
  st.picker = null
  const settings = st.settings
  const gauges = GAUGE_IDS.filter(id => chosen.has(id))
  settings.gauge = gauges.length > 0
  settings.off = gauges.length > 0 ? GAUGE_IDS.filter(id => !chosen.has(id)) : []
  settings.label = chosen.has('label')
  const removed = st.specs.filter(spec => settings.widgets.includes(spec.id) && !chosen.has(spec.id))
  settings.widgets = st.specs.filter(spec => chosen.has(spec.id)).map(spec => spec.id)

  for (const id of [...GAUGE_IDS, 'label', ...removed.map(spec => spec.id)].filter(id => !chosen.has(id))) {
    st.timers.get(id)?.cancel()
    st.timers.delete(id)
    await overlay($, ['--slot', slotOf(id), '--clear']).catch(() => undefined)
    const gauge = st.gauges.find(gauge => gauge.spec.slot === id)
    if (gauge !== undefined) {
      gauge.drawn = null
    }
  }
  st.labelDrawn = null
  st.gaugeError = null
  await saveChoice(st, $)
  await $.ui.close({ id: PICK_PANE })
  if (!(await openArrange(st, $))) {
    await redrawBackground(st, $)
  }
}

// ---------------------------------------------------------------------------
// Arranging: the chosen widgets over the text, dragged into place, then back under it.

/** Where each chosen widget is now, in cells. */
function blocksFor(st: Runtime, geometry: Geometry): Block[] {
  let stacked = 2
  return [...BUILTINS, ...st.specs]
    .filter(spec => isOn(st.settings, spec.id))
    .map(spec => {
      const size = cellsOf(spec, geometry)
      const spot = st.settings.layout[spec.id]
      const gauge = st.gauges.find(gauge => gauge.spec.slot === spec.id)
      const fallback = gauge !== undefined ? gaugePlace(gauge.spec) : spec.id === 'label' ? LABEL_PLACE : (spec.place ?? null)
      let cell: Cell
      if (spot !== undefined) {
        cell = spotToCell(spot, size, geometry)
      } else if (fallback !== null) {
        cell = pixelsToCell(fallback.corner, fallback.marginX, fallback.margin, spec, geometry)
      } else {
        // A new program widget: down the left side.
        cell = clampCell({ col: 2, row: stacked }, size, geometry)
        stacked += size.h + 1
      }
      return { id: spec.id, title: spec.title, ...cell, ...size }
    })
}

/** Takes the places the canvas posted, each checked. */
function moveBlocks(editing: Editing, places: Record<string, Cell>): void {
  editing.blocks = editing.blocks.map(block => {
    const place = places[block.id]
    if (place === undefined || !Number.isFinite(place.col) || !Number.isFinite(place.row)) {
      return block
    }
    const cell = clampCell(place, block, editing.geometry)
    if (cell.col !== block.col || cell.row !== block.row) {
      editing.moved.add(block.id)
    }
    return { ...block, ...cell }
  })
}

/** Out of their timers and over the text, with the canvas to drag them; false with no widgets chosen. */
async function openArrange(st: Runtime, $: Dollar): Promise<boolean> {
  st.specs = await loadSpecs($)
  const geometry = JSON.parse(await helper($, ['geometry'])) as Geometry
  const blocks = blocksFor(st, geometry)
  if (blocks.length === 0) {
    return false
  }
  st.gaugeTimer?.cancel()
  stopWidgetTimers(st)
  const editing: Editing = { geometry, blocks, moved: new Set(), placing: false, again: false }
  // A new program widget's stacked place is kept even if it is not dragged.
  for (const block of blocks) {
    if (st.settings.layout[block.id] === undefined && st.specs.some(spec => spec.id === block.id)) {
      editing.moved.add(block.id)
    }
  }
  st.editing = editing
  await $.ui.open({ id: ARRANGE_PANE, title: 'Arrange widgets', focus: true, placement: 'full', closeOnEscape: true })
  $.ui.invalidate('ui.render')
  void drawInFront(st, $, editing).catch(error => report($, error))
  return true
}

async function drawInFront(st: Runtime, $: Dollar, editing: Editing): Promise<void> {
  await redrawBackground(st, $)
  for (const block of editing.blocks) {
    if (st.editing !== editing) {
      return
    }
    const spec = st.specs.find(spec => spec.id === block.id)
    if (spec !== undefined) {
      await drawWidget(st, $, spec).catch(error => report($, error))
      continue
    }
    const args = await frontArgs(st, $, block.id)
    const at = st.editing?.blocks.find(b => b.id === block.id)
    if (at === undefined || st.editing !== editing) {
      return
    }
    const job = st.gaugeQueue.then(() =>
      overlay($, [...args, '--units', 'cells', '--corner', 'tl', '--margin', String(at.row), '--margin-x', String(at.col), '--front']),
    )
    st.gaugeQueue = job.catch(() => undefined)
    await job.catch(error => report($, error))
  }
  // Dragged while they were being drawn.
  await queuePlace(st, $)
}

/** A gauge or the label, still, for the arranging: a gauge with no reading yet shows empty. */
async function frontArgs(st: Runtime, $: Dollar, id: string): Promise<string[]> {
  const gauge = st.gauges.find(gauge => gauge.spec.slot === id)
  if (gauge !== undefined) {
    return [
      `${$.plugin.root}/${gauge.spec.template}`, '--slot', id,
      '--set', `label=${gauge.spec.label}`, '--set', `level=${gauge.level ?? 0}`,
      '--set', 'reset=', '--set', `info=${gauge.info}`, '--set', 'breath=0', '--size', String(GAUGE_SIZE),
    ]
  }
  const { name, branch } = await labelValues($, st.root ?? (await $.session.root()), st.settings.labelText)
  return [
    `${$.plugin.root}/overlays/label.svg`, '--slot', 'label',
    '--set', `name=${name}`, '--set', `branch=${branch}`, '--size', String(LABEL_WIDTH), '--height', String(LABEL_HEIGHT),
  ]
}

/** Moves the pictures to their boxes: one helper run at a time, the latest places. */
async function queuePlace(st: Runtime, $: Dollar): Promise<void> {
  const editing = st.editing
  if (editing === null) {
    return
  }
  if (editing.placing) {
    editing.again = true
    return
  }
  editing.placing = true
  try {
    do {
      editing.again = false
      const spots = Object.fromEntries(editing.blocks.map(b => [slotOf(b.id), { corner: 'tl', x: b.col, y: b.row }]))
      await run(st, $, ['place', JSON.stringify(spots), '--front'])
    } while (editing.again && st.editing === editing)
  } finally {
    editing.placing = false
  }
}

/** A widget's button in the arranging pane: its program gets the action and is drawn again. */
async function act(st: Runtime, $: Dollar, id: string, action: string): Promise<void> {
  const spec = st.specs.find(spec => spec.id === id)
  if (spec !== undefined && st.editing !== null) {
    await drawWidget(st, $, spec, action)
  }
}

/** Done: the places kept, everything back under the text and on its timers. */
async function finishArrange(st: Runtime, $: Dollar, close: boolean): Promise<void> {
  const editing = st.editing
  if (editing === null) {
    return
  }
  st.editing = null
  const layout = { ...st.settings.layout }
  for (const block of editing.blocks) {
    if (editing.moved.has(block.id)) {
      layout[block.id] = cellToSpot(block, block, editing.geometry)
    }
  }
  st.settings.layout = layout
  if (close) {
    await $.ui.close({ id: ARRANGE_PANE })
  }
  await saveChoice(st, $)
  // After the last move, so it cannot land on top of what is drawn next.
  await st.queue
  await redrawBackground(st, $)
  // Draw each again under the text (a gauge not measured yet, or not chosen, goes).
  for (const gauge of st.gauges) {
    gauge.drawn = null
    if (gauge.level !== null) {
      gauge.from = gauge.level
    } else if (isOn(st.settings, gauge.spec.slot)) {
      await overlay($, ['--slot', gauge.spec.slot, '--clear']).catch(() => undefined)
    }
  }
  st.labelDrawn = null
  if (st.settings.gauge) {
    for (const gauge of st.gauges) {
      await drawGauge(st, $, gauge).catch(error => report($, error))
    }
    tickGauges(st, $)
  }
  await drawLabel(st, $).catch(error => report($, error))
  await drawWidgets(st, $)
}

// ---------------------------------------------------------------------------
// The directory's setup (issue #4) and the background label (issue #5).

/**
 * After a `/clear`: once the screen is redrawn, send the background again and
 * redraw the gauges and the label in full (not only re-placed: a terminal may
 * drop images when the screen is cleared). The new conversation's context is
 * empty, so that needle eases back to C until the first reply is measured.
 */
async function afterClear(st: Runtime, $: Dollar): Promise<void> {
  await $.clock.sleep(CLEAR_REDRAW_MS)
  if (st.current !== null) {
    await refreshScreen(st, $)
  }
  for (const gauge of st.gauges) {
    if (gauge.drawn !== null) {
      gauge.from = Number(gauge.drawn.split('|')[0])
    }
    gauge.drawn = null
    if (gauge.spec.source === 'context') {
      Object.assign(gauge, contextGauge({ window: 0 }, false))
    }
  }
  for (const gauge of st.gauges) {
    await drawGauge(st, $, gauge).catch(error => report($, error))
  }
  st.labelDrawn = null
  await drawLabel(st, $)
  await drawWidgets(st, $)
}

/** At session start: the directory's own setup if it has one, else the last background shown anywhere. */
async function restore(st: Runtime, $: Dollar): Promise<void> {
  st.root = await $.session.root()
  await adoptImages($, st.settings).catch(error => report($, error))
  // A reload leaves its panes up with nothing behind them.
  await $.ui.close({ id: HOURS_PANE }).catch(() => undefined)
  await $.ui.close({ id: PICK_PANE }).catch(() => undefined)
  await $.ui.close({ id: ARRANGE_PANE }).catch(() => undefined)
  Object.assign(st.settings, await loadChoice($))
  const setup = await loadProject($, st.root)
  if (setup !== null) {
    applyProject(st.settings, setup)
  }
  const cycle = await relocateCycle($, st.settings, setup !== null ? (setup.cycle ?? null) : await loadCycle($))
  const kept = setup?.image === undefined
    ? undefined
    : setup.image.startsWith(LIVE)
      ? setup.image
      : ((await findImage($, st.settings, setup.image)) ?? undefined)
  const own = setup === null ? undefined : (cycle?.images[cycle.index] ?? kept)
  let shown = false
  if (own !== undefined) {
    // Bring back the overlays only, then this directory's image (no flash of another one).
    await run(st, $, ['refresh', '--overlays-only']).catch(() => undefined)
    shown = await show(st, $, own, 0).then(
      () => true,
      () => false, // moved or deleted since: fall back to the last image
    )
  }
  if (!shown) {
    const said = await run(st, $, ['refresh'])
    if (said.startsWith('showing ')) {
      st.current = said.slice('showing '.length)
    } else {
      const image =
        st.settings.image !== '' ? resolvePath($.plugin.root, st.settings.image) : await defaultImage($, st.settings)
      if (image !== null) {
        await show(st, $, image, 0)
      }
    }
  }
  if (cycle !== null) {
    startCycle(st, $, cycle)
  }
  void startGauge(st, $).catch(error =>
    report($, `token gauges: ${errorText(error)} (then say "show the gauge" to try again)`),
  )
  st.labelDrawn = null
  void drawLabel(st, $).catch(error => report($, `background label: ${errorText(error)}`))
  void startWidgets(st, $).catch(error => report($, error))
  // From its first session, a directory keeps its own setup.
  await saveProject(st, $)
}

/** A kept cycle with its images found again after an update moved them; null when fewer than two are left. */
async function relocateCycle($: Dollar, settings: Settings, cycle: CycleSpec | null): Promise<CycleSpec | null> {
  if (cycle === null) {
    return null
  }
  const current = cycle.images[cycle.index]
  const images: string[] = []
  for (const image of cycle.images) {
    const found = await findImage($, settings, image)
    if (found !== null) {
      images.push(found)
    }
  }
  if (images.length < 2) {
    return null
  }
  const found = current === undefined ? null : await findImage($, settings, current)
  return { ...cycle, images, index: Math.max(0, found === null ? 0 : images.indexOf(found)) }
}

/** A file name for a directory: its name and a hash of its path ("kitty-mod-3f2a9c1b.json"). */
function projectKey(root: string): string {
  let hash = 0x811c9dc5
  for (let i = 0; i < root.length; i++) {
    hash = Math.imul(hash ^ root.charCodeAt(i), 0x01000193) >>> 0
  }
  const name = basename(root.replace(/\/+$/, '')).toLowerCase().replace(/[^a-z0-9._-]+/g, '-').slice(0, 40) || 'root'
  return `${name}-${hash.toString(16).padStart(8, '0')}.json`
}

async function projectFile($: Dollar, root: string): Promise<string> {
  const env = await $.process.hookEnv()
  return `${env.CLAUDE_PLUGIN_DATA ?? `${$.plugin.root}/.cache`}/kitty/projects/${projectKey(root)}`
}

async function loadProject($: Dollar, root: string): Promise<ProjectSetup | null> {
  try {
    const setup = JSON.parse(await $.fs.read(await projectFile($, root))) as ProjectSetup
    // A hash clash or a moved file: only the directory's own setup counts.
    return typeof setup === 'object' && setup !== null && setup.root === root ? setup : null
  } catch {
    return null
  }
}

/** Puts a kept setup's values into the settings, each checked as the options are. */
function applyProject(settings: Settings, setup: ProjectSetup): void {
  if (typeof setup.brightness === 'number' && Number.isFinite(setup.brightness)) {
    settings.brightness = clamp(setup.brightness, 0, 100)
  }
  if (typeof setup.blur === 'number' && Number.isFinite(setup.blur)) {
    settings.blur = clamp(setup.blur, 0, 50)
  }
  if (typeof setup.transition === 'string' && /^[a-z0-9_-]{1,40}$/i.test(setup.transition)) {
    settings.transition = setup.transition
  }
  if (typeof setup.gauge === 'boolean') {
    settings.gauge = setup.gauge
  }
  if (typeof setup.label === 'boolean') {
    settings.label = setup.label
  }
  if (typeof setup.labelText === 'string') {
    settings.labelText = setup.labelText.slice(0, LABEL_MAX)
  }
  Object.assign(settings, parseChoice(setup))
  if (setup.cycle !== undefined && setup.cycle !== null && !validCycle(setup.cycle)) {
    setup.cycle = null
  }
}

function projectSetup(st: Runtime, root: string): ProjectSetup {
  const { brightness, blur, transition, gauge, label, labelText } = st.settings
  return {
    root,
    ...(st.current !== null ? { image: st.current } : {}),
    cycle: st.cycleSpec,
    brightness,
    blur,
    transition,
    gauge,
    label,
    labelText,
    widgets: st.settings.widgets,
    off: st.settings.off,
    layout: st.settings.layout,
  }
}

async function saveProject(st: Runtime, $: Dollar): Promise<void> {
  if (st.root === null) {
    return // before session start has read the directory
  }
  await $.fs
    .write(await projectFile($, st.root), JSON.stringify(projectSetup(st, st.root), null, 1))
    .catch(error => report($, `could not save this directory's setup: ${errorText(error)}`))
}

/** Draws the label (the repo's name, or the text set, and the git branch) when it changed; says what it shows. */
async function drawLabel(st: Runtime, $: Dollar): Promise<string> {
  if (!st.settings.label || st.root === null) {
    return 'off'
  }
  if (st.editing !== null) {
    return 'being arranged'
  }
  const { name, branch } = await labelValues($, st.root, st.settings.labelText)
  const drawn = `${name}|${branch}`
  if (drawn === st.labelDrawn) {
    return labelSays(name, branch)
  }
  st.labelDrawn = drawn
  const job = st.gaugeQueue.then(() =>
    overlay($, [
      `${$.plugin.root}/overlays/label.svg`,
      '--slot', 'label',
      '--set', `name=${name}`, '--set', `branch=${branch}`,
      '--size', String(LABEL_WIDTH), '--height', String(LABEL_HEIGHT),
      ...placement(st.settings, 'label', LABEL_PLACE),
    ]),
  )
  st.gaugeQueue = job.catch(() => undefined)
  try {
    await job
  } catch (error) {
    st.labelDrawn = null
    throw error
  }
  return labelSays(name, branch)
}

function labelSays(name: string, branch: string): string {
  return branch === '' ? `"${name}"` : `"${name}" on ${branch}`
}

/** The repo's name (its git top folder, else the directory's) unless a text is set, and the branch ('' off git). */
async function labelValues($: Dollar, root: string, text: string): Promise<{ name: string; branch: string }> {
  const git = await $.process
    .run(['git', '-C', root, 'rev-parse', '--show-toplevel', '--abbrev-ref', 'HEAD'], { timeoutMs: 5000 })
    .catch(() => null)
  const [top, head] = git !== null && git.exitCode === 0 ? lines(git.stdout) : []
  const name = text !== '' ? text : basename((top ?? root).replace(/\/+$/, '')) || root
  return { name: name.slice(0, LABEL_MAX), branch: head === undefined || head === 'HEAD' ? '' : head.slice(0, LABEL_MAX) }
}

// ---------------------------------------------------------------------------
// Prompts.

const BACKGROUND = String.raw`(?:the\s+)?(?:background|wallpaper)(?:\s+image)?`

/** The command words that may be misspelt. Real words near each other ("darken", "darker") are all listed, so none becomes another. */
const COMMAND_WORDS = [
  'wallpaper', 'wallpapers', 'background', 'backgrounds', 'widget', 'widgets', 'gauge', 'gauges', 'label', 'watermark',
  'select', 'choose', 'browse', 'arrange', 'shuffle', 'cycle', 'cycling', 'change', 'switch', 'remove',
  'brightness', 'brighten', 'brighter', 'darken', 'darker', 'kitty',
]

/** The prompt's command, also with near-miss spellings ("select wallapaer"); null when it is for the model. */
function parseCommand(text: string): Command | null {
  const exact = parseExact(text)
  if (exact !== null || text.length > 500) {
    return exact
  }
  // Names a person gives (paths, folders, label text) are never respelt: with
  // everything respelt, only a command without one is taken.
  const whole = respell(text)
  const command = whole === text ? null : parseExact(whole)
  if (command !== null) {
    switch (command.kind) {
      case 'path':
      case 'transition':
      case 'interval': // matches anywhere in a sentence: too loose for a guess
        break
      case 'cycle':
        if (command.folder === null) return command
        break
      case 'label':
        if (!command.text) return command
        break
      default:
        return command
    }
  }
  // "change wallapaer to ~/sea.jpg": only what is before "to" is respelt.
  const to = /\s+to\s/i.exec(text)
  if (to === null) {
    return null
  }
  const head = text.slice(0, to.index)
  const fixed = respell(head)
  const named = fixed === head ? null : parseExact(fixed + text.slice(to.index))
  return named !== null && (named.kind === 'path' || named.kind === 'label') ? named : null
}

/** Puts right each word that is nearly a command word: one slip, or two in a word of eight letters or more. */
function respell(text: string): string {
  return text.replace(/[a-z]{5,}/gi, found => {
    const word = found.toLowerCase()
    // "changed", "removes": another form of the word, not a slip.
    if (COMMAND_WORDS.some(known => word === known || (word.startsWith(known) && /^(?:s|d|r|ed|er|ing)$/.test(word.slice(known.length))))) {
      return found
    }
    let best = found
    let least = word.length >= 8 ? 3 : 2
    for (const known of COMMAND_WORDS) {
      const slips = Math.abs(known.length - word.length) < least ? editDistance(word, known) : least
      if (slips < least) {
        best = known
        least = slips
      }
    }
    return best
  })
}

/** Letters added, dropped, changed or swapped with their neighbour. */
function editDistance(a: string, b: string): number {
  const rows = [Array.from({ length: b.length + 1 }, (_, j) => j)]
  for (let i = 1; i <= a.length; i++) {
    const row = [i]
    for (let j = 1; j <= b.length; j++) {
      const same = a[i - 1] === b[j - 1]
      let cost = Math.min(rows[i - 1]![j]! + 1, row[j - 1]! + 1, rows[i - 1]![j - 1]! + (same ? 0 : 1))
      if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) {
        cost = Math.min(cost, rows[i - 2]![j - 2]! + 1)
      }
      row.push(cost)
    }
    rows.push(row)
  }
  return rows[a.length]![b.length]!
}

function parseExact(text: string): Command | null {
  const line = text.trim().replace(/[.!]+$/, '')

  // "live fps 15", "set the wallpaper refresh rate to 30", "wallpaper load"
  const fps = /^(?:set\s+)?(?:the\s+)?(?:live(?:\s+wallpaper)?|wallpaper|background)\s+(?:fps|refresh\s+rate|frame\s+rate)\s+(?:to\s+)?(\d+)(?:\s*fps)?$/i.exec(line)
  if (fps !== null) {
    return { kind: 'fps', value: Math.min(60, Math.max(1, Number(fps[1]))) }
  }
  if (/^(?:show\s+)?(?:the\s+)?(?:live(?:\s+wallpaper)?|wallpaper)\s+(?:load|stats)$/i.test(line)) {
    return { kind: 'load' }
  }

  if (/^stop\s+(?:the\s+)?cycl(?:e|ing)(?:\s+(?:the\s+)?(?:backgrounds?|wallpapers?))?$/i.test(line)) {
    return { kind: 'stop' }
  }

  // "cycle every 15 seconds", "slow down the cycling, switch every 15 seconds",
  // "set the cycle interval to 15"
  const interval =
    /\bcycl\w*\b.*?\bevery\s+(\d+(?:\.\d+)?)\s*(?:s|secs?|seconds?)\b/i.exec(line) ??
    /^(?:set\s+|change\s+)?(?:the\s+)?(?:cycle\s+|cycling\s+|background\s+)?interval\s+(?:to\s+)?(\d+(?:\.\d+)?)\s*(?:s|secs?|seconds?)?$/i.exec(line)
  if (interval !== null) {
    return { kind: 'interval', seconds: Math.min(3600, Math.max(1, Number(interval[1]))) }
  }

  if (/^(?:please\s+)?(?:select|choose|pick|browse)\s+(?:a\s+|an\s+|the\s+|my\s+)?(?:new\s+)?(?:background|wallpaper)s?(?:\s+(?:image|picture|photo))?(?:\s+please)?$/i.test(line)) {
    return { kind: 'pick', what: 'wallpaper' }
  }
  // "select widgets", "add a kitty widget"; adding or removing needs "kitty": "add a widget" is someone's code.
  if (
    /^(?:please\s+)?(?:(?:select|choose|pick|manage)\s+(?:a\s+|some\s+|the\s+|my\s+)?(?:kitty\s+)?|(?:add|remove)\s+(?:a\s+|some\s+|the\s+)?kitty\s+)widgets?(?:\s+please)?$/i.test(line)
  ) {
    return { kind: 'pick', what: 'widgets' }
  }
  if (/^(?:please\s+)?(?:arrange|edit|move|organi[sz]e)\s+(?:the\s+|my\s+)?(?:kitty\s+)?widgets(?:\s+please)?$/i.test(line)) {
    return { kind: 'arrange' }
  }

  const clock = /^(?:please\s+)?clock[\s-]+(in|out|report)(?:\s+please)?$/i.exec(line)
  if (clock !== null) {
    return { kind: 'clock', action: clock[1]!.toLowerCase() as 'in' | 'out' | 'report' }
  }

  const brightness = parseLevel(line, 'brightness', String.raw`dim|darken`, String.raw`brighten|lighten`, String.raw`darker|dimmer`, String.raw`brighter|lighter`)
  if (brightness !== null) {
    return { kind: 'brightness', ...brightness }
  }
  const blur = parseLevel(line, 'blur', String.raw`unblur|sharpen`, String.raw`blur`, String.raw`sharper|less\s+blurry`, String.raw`blurr(?:y|ier)|more\s+blurry`)
  if (blur !== null) {
    return { kind: 'blur', ...blur }
  }

  const cycle =
    /^(?:start\s+)?(cycl(?:e|ing)|shuffl(?:e|ing))\s+(?:through\s+)?(?:the\s+)?(?:backgrounds?|wallpapers?)(?:\s+images?)?(?:\s+(.*))?$/i.exec(line)
  if (cycle !== null) {
    let rest = (cycle[2] ?? '').trim()
    const recursive = /\brecursive(?:ly)?\b/i.test(rest)
    const shuffle = /^shuffl/i.test(cycle[1]!) || SHUFFLED.test(rest)
    rest = rest
      .replace(/,?\s*\brecursive(?:ly)?\b\s*/i, ' ')
      .replace(SHUFFLED, ' ')
      .replace(/\s+/g, ' ')
      .trim()
      .replace(/^(?:in|from|of|under)\s+/i, '')
      .replace(/^(?:the\s+)?(?:folder|directory|dir)\s+/i, '')
    const folder = unquote(rest)
    return { kind: 'cycle', folder: folder === '' ? null : folder, recursive, shuffle }
  }

  // "switch to another image", "next background", "a different wallpaper please"
  if (
    /^(?:please\s+)?(?:(?:switch|change|go|move)\s+(?:it\s+)?to\s+)?(?:another|a\s+different|a\s+new|the\s+next|next)\s+(?:background\s+|wallpaper\s+)?(?:image|picture|photo|background|wallpaper)(?:\s+please)?$/i.test(
      line,
    )
  ) {
    return { kind: 'random' }
  }

  // "add kitty tokens gauge", "remove kitty token gauge", "hide the gauge", "show the token gauges"
  const gauge =
    /^(?:please\s+)?(add|hide|show|remove|bring\s+back)\s+(?:the\s+)?(?:kitty\s+)?(?:tokens?\s+|fuel\s+)?gauges?(?:\s+please)?$/i.exec(
      line,
    )
  if (gauge !== null) {
    return { kind: 'gauge', on: /^(?:add|show|bring)/i.test(gauge[1]!) }
  }

  // The background label: "add kitty label", "hide the background watermark",
  // "set the kitty label to Work", "reset the background label". "kitty" or
  // "background" is needed: "remove the label" is someone's code.
  const LABEL = String.raw`(?:the\s+)?(?:kitty|background)\s+(?:label|watermark)`
  const label = new RegExp(String.raw`^(?:please\s+)?(add|hide|show|remove|bring\s+back)\s+${LABEL}(?:\s+please)?$`, 'i').exec(line)
  if (label !== null) {
    return { kind: 'label', on: /^(?:add|show|bring)/i.test(label[1]!) }
  }
  const labelText = new RegExp(String.raw`^(?:set|change)\s+${LABEL}(?:\s+text)?\s+to\s+(.+)$`, 'i').exec(text.trim())
  if (labelText !== null) {
    const value = unquote(labelText[1]!.trim()).replace(/[\u0000-\u001f\u007f]/g, '').trim()
    return value === '' ? null : { kind: 'label', on: true, text: value }
  }
  if (new RegExp(String.raw`^reset\s+${LABEL}$`, 'i').test(line)) {
    return { kind: 'label', on: true, text: '' }
  }

  if (/^(?:list|show)\s+(?:the\s+)?(?:background\s+)?transitions$|^what\s+transitions\b/i.test(line)) {
    return { kind: 'transitions' }
  }
  const transition =
    /^(?:use|set|change|switch)\s+(?:the\s+)?(?:background\s+)?transition\s+(?:to\s+)?(.+)$/i.exec(line) ??
    /^use\s+(?:a\s+|an\s+|the\s+)?(.+?)\s+transition$/i.exec(line)
  if (transition !== null) {
    return { kind: 'transition', name: transition[1]!.toLowerCase().replace(/[\s_-]+/g, '') }
  }

  const change = new RegExp(
    String.raw`^(?:please\s+)?(?:change|set|switch)\s+${BACKGROUND}\s+to\s+(.+)$`,
    'i',
  ).exec(line)
  if (change === null) {
    return null
  }
  const target = change[1]!.trim()
  if (/^(?:a\s+)?random(?:\s+(?:image|picture|photo|one|choice))?(?:\s+(?:from|in|of)\s+.*)?$/i.test(target)) {
    return { kind: 'random' }
  }
  const path = unquote(target)
  // Only something that looks like a file: otherwise it is a request for the model.
  const looksLikePath = path.includes('/') || path.startsWith('~') || isImage(path)
  return looksLikePath ? { kind: 'path', path } : null
}

const SHUFFLED = /,?\s*\b(?:shuffled|randomly|at\s+random|in\s+(?:a\s+)?random\s+order)\b\s*/i

/**
 * "dim the background", "make the wallpaper brighter", "background brightness 50",
 * "set the background blur to 8", "blur the background more", "unblur the background":
 * a level to set, or a step down/up. Steps: 10 for brightness, 6 for blur.
 */
function parseLevel(
  line: string,
  field: 'brightness' | 'blur',
  downVerb: string,
  upVerb: string,
  downAdj: string,
  upAdj: string,
): { set?: number; by?: number } | null {
  const step = field === 'brightness' ? 10 : 6
  const set = new RegExp(
    String.raw`^(?:please\s+)?(?:set\s+|change\s+)?${BACKGROUND}\s+${field}\s+(?:to\s+)?(\d+(?:\.\d+)?)\s*%?$`,
    'i',
  ).exec(line)
  if (set !== null) {
    return { set: Number(set[1]) }
  }
  if (field === 'blur' && new RegExp(String.raw`^(?:please\s+)?(?:remove\s+the\s+blur|no\s+blur)\s+(?:on|from)\s+${BACKGROUND}$|^no\s+${BACKGROUND}\s+blur$`, 'i').test(line)) {
    return { set: 0 }
  }
  const verb = new RegExp(
    String.raw`^(?:please\s+)?(${downVerb}|${upVerb})\s+${BACKGROUND}(?:\s+(?:a\s+(?:bit|little)|more|less|some))?(?:\s+please)?$`,
    'i',
  ).exec(line)
  if (verb !== null) {
    const up = new RegExp(String.raw`^(?:${upVerb})$`, 'i').test(verb[1]!)
    const less = /\sless(?:\s+please)?$/i.test(line)
    if (field === 'blur' && !up) {
      return { set: 0 } // "unblur", "sharpen"
    }
    return { by: (up !== less ? 1 : -1) * step }
  }
  const adj = new RegExp(
    String.raw`^(?:please\s+)?(?:make\s+)?${BACKGROUND}\s+(?:a\s+(?:bit|little)\s+)?(${downAdj}|${upAdj})(?:\s+please)?$|^(?:a\s+)?(${downAdj}|${upAdj})\s+(?:background|wallpaper)(?:\s+please)?$`,
    'i',
  ).exec(line)
  if (adj !== null) {
    const word = adj[1] ?? adj[2]!
    const up = new RegExp(String.raw`^(?:${upAdj})$`, 'i').test(word)
    return { by: (up ? 1 : -1) * step }
  }
  return null
}

/**
 * What a drop pastes: file paths (the terminal escapes them with backslashes) or
 * web addresses. Null unless all of the text is such.
 */
function droppedSources(text: string): string[] | null {
  const whole = text.trim()
  const words = (whole.match(/"[^"]*"|'[^']*'|(?:\\.|[^\s\\"'])+/g) ?? []).map(word =>
    /^["']/.test(word) ? word.slice(1, -1) : word.replace(/\\(.)/g, '$1'),
  )
  const source = (word: string) => /^(?:https?|file):\/\/[^\s]+$/i.test(word) || (/^(?:~?\/)/.test(word) && isImage(word))
  if (words.length > 0 && words.every(source)) {
    return words
  }
  // A path with spaces, not escaped ("Copy as Pathname").
  return /^(?:~?\/)[^\n]*$/.test(whole) && isImage(whole) ? [whole] : null
}

function unquote(text: string): string {
  return text.replace(/^["'`](.*)["'`]$/, '$1')
}

async function dataFolder($: Dollar): Promise<string> {
  const env = await $.process.hookEnv()
  return env.CLAUDE_PLUGIN_DATA ?? `${$.plugin.root}/.cache`
}

/**
 * Where the images are. A relative `folder` (the default, `background-images`) is
 * two folders: the person's own in the data folder, which updates keep (issue #6),
 * then the samples shipped with the mod, in its folder for this version.
 */
async function imageFolders($: Dollar, settings: Settings): Promise<string[]> {
  if (settings.folder.startsWith('/') || settings.folder.startsWith('~')) {
    return [settings.folder]
  }
  return [`${await dataFolder($)}/${settings.folder}`, `${$.plugin.root}/${settings.folder}`]
}

/** The images of the folders, the person's first, by name; a name in both is the person's. */
async function listImages($: Dollar, settings: Settings): Promise<string[]> {
  const seen = new Set<string>()
  const images: string[] = []
  for (const folder of await imageFolders($, settings)) {
    const entries = await $.fs.list(folder).catch(() => [])
    for (const name of entries
      .filter(entry => entry.kind === 'file' && isImage(entry.name))
      .map(entry => entry.name)
      .sort((a, b) => a.localeCompare(b))) {
      if (!seen.has(name)) {
        seen.add(name)
        images.push(`${folder}/${name}`)
      }
    }
  }
  return images
}

/**
 * An image kept by path (a setup, a cycle) that is gone, as an update moves the
 * mod's folder: the same name in the image folders, else null.
 */
async function findImage($: Dollar, settings: Settings, path: string): Promise<string | null> {
  if (await $.fs.exists(path).catch(() => false)) {
    return path
  }
  for (const folder of await imageFolders($, settings)) {
    const moved = `${folder}/${basename(path)}`
    if (await $.fs.exists(moved).catch(() => false)) {
      return moved
    }
  }
  return null
}

/** Copies images left in an earlier version's folder into the person's folder; says how many. */
async function adoptImages($: Dollar, settings: Settings): Promise<void> {
  const [own] = await imageFolders($, settings)
  if (own === undefined || !own.startsWith(await dataFolder($))) {
    return // a folder of the person's choosing: nothing to carry over
  }
  const copied = lines(await tool($, ['adopt', $.plugin.root, own]))
  if (copied.length > 0) {
    $.ui.toast(`${PLUGIN}: kept ${copied.length} image${copied.length === 1 ? '' : 's'} from an earlier version in ${own}`)
  }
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
