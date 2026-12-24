/**
 * Widgets and their places: pure functions, no engine. A widget is something
 * drawn over the background: the built-in gauges and label, or a folder with a
 * `widget.json` and a program that prints an SVG.
 */

export type WidgetKind = 'gauge' | 'label' | 'program'

export type WidgetAction = { id: string; label: string }

export type WidgetSpec = {
  id: string
  title: string
  description: string
  kind: WidgetKind
  // Size on screen, in pixels.
  width: number
  height: number
  // A program widget's: seconds between runs, its command and folder, its buttons in edit mode.
  every: number
  command: string[]
  dir: string
  actions: WidgetAction[]
  // Where a program widget goes until it is dragged, in pixels from a corner.
  place?: { corner: Corner; marginX: number; margin: number }
}

// A widget's place: cells from a corner of the window.
export type Corner = 'tl' | 'tr' | 'bl' | 'br'
export type Spot = { corner: Corner; x: number; y: number }
export type Cell = { col: number; row: number }
export type Geometry = { cols: number; rows: number; xpixels: number; ypixels: number }

export const BUILTIN_IDS = ['session', 'weekly', 'context', 'label']
export const GAUGE_IDS = ['session', 'weekly', 'context']
const ID = /^[a-z0-9][a-z0-9-]{0,28}$/

function builtin(id: string, title: string, description: string, kind: WidgetKind, width: number, height: number): WidgetSpec {
  return { id, title, description, kind, width, height, every: 0, command: [], dir: '', actions: [] }
}

export const BUILTINS: WidgetSpec[] = [
  builtin('session', 'Session tokens', 'Fuel gauge of the five-hour window', 'gauge', 150, 150),
  builtin('weekly', 'Weekly tokens', 'Fuel gauge of the seven-day window', 'gauge', 150, 150),
  builtin('context', 'Context', 'How full the context window is', 'gauge', 150, 150),
  builtin('label', 'Label', 'The repo name and git branch', 'label', 360, 80),
]

/** A widget folder's manifest, checked; null when it is not one. */
export function parseManifest(text: string, id: string, dir: string): WidgetSpec | null {
  if (!ID.test(id) || BUILTIN_IDS.includes(id)) {
    return null
  }
  let raw: Record<string, unknown>
  try {
    raw = JSON.parse(text) as Record<string, unknown>
  } catch {
    return null
  }
  if (typeof raw !== 'object' || raw === null) {
    return null
  }
  const command = raw.command
  if (!Array.isArray(command) || command.length === 0 || !command.every(part => typeof part === 'string' && part !== '')) {
    return null
  }
  const number = (value: unknown, fallback: number, min: number, max: number) =>
    typeof value === 'number' && Number.isFinite(value) ? Math.min(max, Math.max(min, value)) : fallback
  const string = (value: unknown, fallback: string) =>
    typeof value === 'string' && value.trim() !== '' ? value.replace(/[\u0000-\u001f\u007f]/g, ' ').trim().slice(0, 80) : fallback
  const actions = (Array.isArray(raw.actions) ? raw.actions : [])
    .filter((a): a is WidgetAction => typeof a?.id === 'string' && ID.test(a.id) && typeof a.label === 'string')
    .slice(0, 6)
    .map(a => ({ id: a.id, label: string(a.label, a.id) }))
  const at = raw.place as { corner?: unknown; x?: unknown; y?: unknown } | undefined
  const place = typeof at === 'object' && at !== null && ['tl', 'tr', 'bl', 'br'].includes(at.corner as string)
    ? { corner: at.corner as Corner, marginX: number(at.x, 40, 0, 4000), margin: number(at.y, 40, 0, 4000) }
    : undefined
  return {
    ...(place === undefined ? {} : { place }),
    id,
    title: string(raw.title, id),
    description: string(raw.description, ''),
    kind: 'program',
    width: Math.round(number(raw.width, 200, 16, 1024)),
    height: Math.round(number(raw.height, 100, 16, 1024)),
    every: number(raw.every, 60, 1, 86400),
    command: command as string[],
    dir,
    actions,
  }
}

/** What a widget's program printed: an SVG, or `{"svg": …, "every": seconds}`; null when neither. */
export function parseOutput(stdout: string): { svg: string; every?: number } | null {
  const text = stdout.trim()
  if (text.startsWith('{')) {
    try {
      const out = JSON.parse(text) as { svg?: unknown; every?: unknown }
      if (typeof out.svg !== 'string' || !out.svg.includes('<svg')) {
        return null
      }
      const every = typeof out.every === 'number' && Number.isFinite(out.every) ? Math.min(86400, Math.max(1, out.every)) : undefined
      return { svg: out.svg, ...(every === undefined ? {} : { every }) }
    } catch {
      return null
    }
  }
  return text.startsWith('<') && text.includes('<svg') ? { svg: text } : null
}

export function cellSize(geometry: Geometry): { width: number; height: number } {
  return {
    width: Math.max(1, Math.floor(geometry.xpixels / Math.max(1, geometry.cols))),
    height: Math.max(1, Math.floor(geometry.ypixels / Math.max(1, geometry.rows))),
  }
}

/** A widget's size in whole cells. */
export function cellsOf(spec: { width: number; height: number }, geometry: Geometry): { w: number; h: number } {
  const cell = cellSize(geometry)
  return { w: Math.ceil(spec.width / cell.width), h: Math.ceil(spec.height / cell.height) }
}

/** Where a spot's top-left cell is (the helper's `overlay_spot` in cells does the same). */
export function spotToCell(spot: Spot, size: { w: number; h: number }, geometry: Geometry): Cell {
  const col = spot.corner.endsWith('l') ? spot.x : geometry.cols - spot.x - size.w
  const row = spot.corner.startsWith('t') ? spot.y : geometry.rows - spot.y - size.h
  return clampCell({ col, row }, size, geometry)
}

export function clampCell(cell: Cell, size: { w: number; h: number }, geometry: Geometry): Cell {
  return {
    col: Math.max(0, Math.min(geometry.cols - size.w, Math.round(cell.col))),
    row: Math.max(0, Math.min(geometry.rows - size.h, Math.round(cell.row))),
  }
}

/** The spot from the corner nearest the cell, so a resize keeps it by that corner. */
export function cellToSpot(cell: Cell, size: { w: number; h: number }, geometry: Geometry): Spot {
  const { col, row } = clampCell(cell, size, geometry)
  const top = row + size.h / 2 <= geometry.rows / 2
  const left = col + size.w / 2 <= geometry.cols / 2
  return {
    corner: `${top ? 't' : 'b'}${left ? 'l' : 'r'}` as Corner,
    x: Math.max(0, left ? col : geometry.cols - col - size.w),
    y: Math.max(0, top ? row : geometry.rows - row - size.h),
  }
}

/** The cell of a place given in pixels from a corner (the gauges' and label's default places). */
export function pixelsToCell(
  corner: Corner, marginX: number, margin: number, spec: { width: number; height: number }, geometry: Geometry,
): Cell {
  const cell = cellSize(geometry)
  const x = corner.endsWith('l') ? marginX : geometry.xpixels - marginX - spec.width
  const y = corner.startsWith('t') ? margin : geometry.ypixels - margin - spec.height
  return clampCell({ col: Math.floor(x / cell.width), row: Math.floor(y / cell.height) }, cellsOf(spec, geometry), geometry)
}

export function validSpot(spot: unknown): spot is Spot {
  const s = spot as Spot
  return (
    typeof s === 'object' && s !== null && ['tl', 'tr', 'bl', 'br'].includes(s.corner) &&
    Number.isInteger(s.x) && s.x >= 0 && s.x < 2000 && Number.isInteger(s.y) && s.y >= 0 && s.y < 2000
  )
}

/** The person's widget choices, each checked: from a kept file. */
export function parseChoice(raw: unknown): { widgets?: string[]; off?: string[]; layout?: Record<string, Spot> } {
  const value = (typeof raw === 'object' && raw !== null ? raw : {}) as Record<string, unknown>
  const ids = (list: unknown) =>
    Array.isArray(list) ? list.filter((id): id is string => typeof id === 'string' && ID.test(id)) : undefined
  const widgets = ids(value.widgets)
  const off = ids(value.off)
  const layout =
    typeof value.layout === 'object' && value.layout !== null
      ? Object.fromEntries(Object.entries(value.layout).filter(([id, spot]) => ID.test(id) && validSpot(spot)))
      : undefined
  return {
    ...(widgets ? { widgets } : {}),
    ...(off ? { off } : {}),
    ...(layout ? { layout: layout as Record<string, Spot> } : {}),
  }
}

/** A typed choice in a picker: its number (1 to `count`) as an index, else null. */
export function pickNumber(text: string, count: number): number | null {
  const match = /^\s*#?(\d{1,4})\s*$/.exec(text)
  const number = match === null ? 0 : Number(match[1])
  return number >= 1 && number <= count ? number - 1 : null
}
