/**
 * The pickers' and the arranging pane's trees. Pure: elements and handlers come
 * in, a tree goes out. Written with `h` (not JSX) so node can load it in tests.
 */

import type { RenderElement } from 'claude-code'

export type PickItem = { id: string; title: string; description: string; thumb: string | null; width: number; height: number }

export type PickModel = {
  kind: 'wallpaper' | 'widgets'
  items: PickItem[]
  chosen: string[]
  // True while the thumbnails are being made.
  loading: boolean
  columns: number
}

export type PickHandlers = {
  choose: (index: number) => Promise<void>
  typed: (text: string) => Promise<void>
  changed: (text: string) => Promise<void>
  done: () => Promise<void>
  cancel: () => Promise<void>
}

export const CARD_COLUMNS = 26
const THUMB_ROWS = 7

/** A thumbnail's box in cells (cells are about 1:2), fitted in the card. */
export function thumbBox(width: number, height: number): { columns: number; rows: number } {
  const columns = Math.max(4, Math.min(CARD_COLUMNS - 3, Math.round((THUMB_ROWS * 2 * width) / height)))
  const rows = Math.max(1, Math.min(THUMB_ROWS, Math.round((columns * height) / width / 2)))
  return { columns, rows }
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Elements = Record<string, any>

export function pickerView(el: Elements, model: PickModel, on: PickHandlers): RenderElement {
  const { Box, Text, Button, Image, Input } = el
  const widgets = model.kind === 'widgets'
  const across = Math.max(1, Math.floor(model.columns / (CARD_COLUMNS + 1)))
  const card = (item: PickItem, index: number) => {
    const number = index + 1
    const marked = model.chosen.includes(item.id)
    const box = thumbBox(item.width, item.height)
    return h(
      Box,
      { key: `card-${item.id}`, flexDirection: 'column', width: CARD_COLUMNS, borderStyle: 'round', borderColor: marked ? 'success' : 'inactive' },
      // The picture and its name are one button: a click on either picks it.
      h(
        Button,
        { key: `pick-${index}`, plain: true, onPress: () => on.choose(index) },
        h(
          Box,
          { flexDirection: 'column' },
          h(
            Box,
            { height: THUMB_ROWS, justifyContent: 'center', alignItems: 'center' },
            item.thumb === null
              ? h(Text, { dimColor: true }, model.loading ? 'loading…' : 'no preview')
              : h(Image, { source: { file: item.thumb, format: 'png' }, columns: box.columns, rows: box.rows, alt: item.title }),
          ),
          h(Text, { wrap: 'truncate-end' }, `[${number}] ${marked ? '✓ ' : ''}${item.title}`),
        ),
      ),
      item.description === '' ? null : h(Text, { dimColor: true, wrap: 'truncate-end' }, item.description),
    )
  }
  const grid: unknown[] = []
  for (let at = 0; at < model.items.length; at += across) {
    grid.push(
      h(Box, { key: `row-${at}`, flexDirection: 'row', gap: 1 }, ...model.items.slice(at, at + across).map((item, i) => card(item, at + i))),
    )
  }
  return h(
    Box,
    { flexDirection: 'column' },
    h(Text, { bold: true }, widgets ? 'Choose widgets' : 'Choose a wallpaper'),
    h(
      Text,
      { dimColor: true },
      widgets
        ? 'Click a widget or type its number to add or remove it, then Arrange. Esc cancels.'
        : 'Click a picture or type its number. To add one, drop a picture file or a link here. Esc cancels.',
    ),
    h(
      Box,
      { flexDirection: 'row', gap: 2 },
      h(Input, {
        key: 'number',
        autoFocus: true,
        value: '',
        placeholder: widgets ? 'number (empty: arrange)' : 'number, or drop a picture',
        onInput: (text: string) => on.changed(text),
        onSubmit: (text: string) => on.typed(text),
      }),
      widgets ? h(Button, { key: 'done', variant: 'primary', label: 'Arrange', onPress: () => on.done() }) : null,
      h(Button, { key: 'cancel', role: 'dismiss', label: 'Cancel', onPress: () => on.cancel() }),
    ),
    h(Box, { overflowY: 'scroll', flexDirection: 'column' }, ...grid),
  ) as RenderElement
}

// The `clock report` pane: what the hours widget's program says.
export type HoursReport = {
  project: string
  since: string | null
  periods: { title: string; total: string; days: [string, string][] }[]
  notes: string[]
}

export function hoursView(el: Elements, report: HoursReport, on: { close: () => Promise<void> }): RenderElement {
  const { Box, Text, Button } = el
  return h(
    Box,
    { flexDirection: 'column' },
    h(Text, { bold: true }, `Hours on ${report.project}`),
    h(Text, { dimColor: true }, report.since === null ? 'Clocked out.' : `Clocked in since ${report.since}.`),
    ...report.notes.map(note => h(Text, { key: note, color: 'warning' }, note)),
    h(Box, { flexDirection: 'row' }, h(Button, { key: 'close', role: 'dismiss', label: 'Close', onPress: () => on.close() })),
    h(
      Box,
      { overflowY: 'scroll', flexDirection: 'column' },
      ...report.periods.map(period =>
        h(
          Box,
          { key: period.title, flexDirection: 'column', marginTop: 1 },
          h(Text, { bold: true }, `${period.title}: ${period.total}`),
          ...period.days.map(([day, time]) => h(Text, { key: day }, `  ${day}   ${time}`)),
        ),
      ),
    ),
  ) as RenderElement
}

// The arranging canvas: what `arrange.ts` draws from. A widget's box in window cells.
export type Block = { id: string; title: string; col: number; row: number; w: number; h: number }

export type ArrangeProps = {
  blocks: Block[]
  // The window, and where the canvas's top-left cell is in it; scale < 1 draws a small map.
  cols: number
  rows: number
  left: number
  top: number
  scale: number
  columns: number
  height: number
  // Beside the chat instead of over it: the canvas is only a map until clicked.
  docked?: boolean
}

/** The canvas's place over the window: cell for cell when it covers it, else a scaled map. */
export function canvasMap(window: { cols: number; rows: number }, body: { columns: number; rows: number }, headerRows: number) {
  const height = Math.max(4, body.rows - headerRows)
  const covers = body.columns >= window.cols - 6 && body.rows >= window.rows - 8
  if (covers) {
    return { left: Math.max(0, Math.floor((window.cols - body.columns) / 2)), top: 1 + headerRows, scale: 1, height }
  }
  return { left: 0, top: 0, scale: Math.min(1, body.columns / window.cols, height / window.rows), height }
}

export function arrangeView(
  el: Elements,
  props: ArrangeProps,
  actions: { widget: string; id: string; label: string }[],
  on: { action: (widget: string, id: string) => void; done: () => void },
): RenderElement {
  const { Box, Text, Button, Client } = el
  return h(
    Box,
    { flexDirection: 'column' },
    h(
      Text,
      props.docked ? { color: 'warning', bold: true, wrap: 'truncate-end' } : { dimColor: true, wrap: 'truncate-end' },
      props.docked
        ? 'Click in this panel first, then drag. Until then, widgets cannot be dragged.'
        : 'Drag widgets with the mouse, or Space to select and arrows to move. Enter when done.',
    ),
    h(
      Box,
      { flexDirection: 'row', gap: 1 },
      h(Button, { key: 'done', variant: 'primary', label: 'Done', onPress: () => on.done() }),
      ...actions.map(a => h(Button, { key: `${a.widget}-${a.id}`, label: a.label, onPress: () => on.action(a.widget, a.id) })),
    ),
    h(Client, { key: 'canvas', module: './arrange.ts', props, width: props.columns, height: props.height, autoFocus: true }),
  ) as RenderElement
}
