/**
 * The arranging canvas, a `Client` surface module: a box for each widget, moved
 * by dragging or with the arrows. The widgets' pictures are drawn over it by the
 * helper; this only takes the pointer and posts the places to the hooks module.
 * Written with `h` (not JSX) so node can load it in tests.
 */
import type { ClientSurface } from 'claude-code'
import type { ArrangeProps, Block } from './views'

export type ArrangeState = {
  places: Record<string, { col: number; row: number }>
  selected: number
  // The pointer's offset in the grabbed box, in window cells.
  grab: { id: string; dx: number; dy: number } | null
}

/** Where each block is now: moved ones where they were put. */
export function placed(blocks: Block[], state: ArrangeState): Block[] {
  return blocks.map(b => ({ ...b, ...state.places[b.id] }))
}

export function moved(state: ArrangeState, block: Block, col: number, row: number, window: { cols: number; rows: number }): ArrangeState {
  const place = {
    col: Math.max(0, Math.min(window.cols - block.w, Math.round(col))),
    row: Math.max(0, Math.min(window.rows - block.h, Math.round(row))),
  }
  return { ...state, places: { ...state.places, [block.id]: place } }
}

export default function Arrange(props: ArrangeProps, surface: ClientSurface<ArrangeState>) {
  const { Box, Text } = surface.elements
  const state = surface.state ?? { places: {}, selected: 0, grab: null }
  const blocks = placed(props.blocks, state)
  // The latest state, for events that come before the next draw.
  let now: ArrangeState = state
  const set = (next: ArrangeState) => {
    now = next
    surface.setState(next)
  }
  const send = (done: boolean) => surface.post({ done, places: now.places })
  // Canvas cells to window cells.
  const toWindow = (x: number, y: number) => ({ col: x / props.scale + props.left, row: y / props.scale + props.top })

  surface.onPointer(event => {
    const at = toWindow(event.x, event.y)
    if (event.type === 'down') {
      // A cell of slack: the canvas's place in the window is worked out, not measured.
      const current = placed(props.blocks, now)
      let hit = -1
      current.forEach((b, i) => {
        if (at.col >= b.col - 1 && at.col <= b.col + b.w && at.row >= b.row - 1 && at.row <= b.row + b.h) {
          hit = i
        }
      })
      if (hit >= 0) {
        const b = current[hit]!
        set({ ...now, selected: hit, grab: { id: b.id, dx: at.col - b.col, dy: at.row - b.row } })
      }
    } else if (now.grab !== null && (event.type === 'move' || event.type === 'up')) {
      const grab = now.grab
      const block = props.blocks.find(b => b.id === grab.id)
      if (block === undefined) {
        return
      }
      const next = moved(now, block, at.col - grab.dx, at.row - grab.dy, props)
      set(event.type === 'up' ? { ...next, grab: null } : next)
      send(false)
    }
  })

  surface.onKey(event => {
    if (event.key === 'return') {
      send(true)
      return
    }
    if (event.key === ' ' || event.key === 'space' || event.key === 'n') {
      set({ ...now, selected: (now.selected + 1) % Math.max(1, props.blocks.length) })
      return
    }
    const step = event.shift ? 5 : 1
    const by = { left: [-step, 0], right: [step, 0], up: [0, -step], down: [0, step] }[event.key]
    const block = placed(props.blocks, now)[now.selected]
    if (by !== undefined && block !== undefined) {
      set(moved(now, block, block.col + by[0]!, block.row + by[1]!, props))
      send(false)
    }
  })

  return h(
    Box,
    { width: props.columns, height: props.height },
    ...blocks.map((b, i) =>
      h(
        Box,
        {
          key: b.id,
          position: 'absolute',
          left: Math.round((b.col - props.left) * props.scale),
          top: Math.round((b.row - props.top) * props.scale),
          width: Math.max(3, Math.round(b.w * props.scale)),
          height: Math.max(2, Math.round(b.h * props.scale)),
          borderStyle: 'round',
          borderColor: i === state.selected ? 'success' : 'inactive',
        },
        h(Text, { bold: i === state.selected, wrap: 'truncate-end' }, b.title),
      ),
    ),
  )
}
