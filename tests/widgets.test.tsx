// @ts-nocheck: the fake engine answers only the fields the mod reads.
/**
 * The pickers and the arranging pane, mounted as the engine draws them.
 * Run: claude plugin test .
 */
import { expect, test } from 'claude-code/testing'

const SCROLL = { offset: 0, bodyRows: 40 }
const pane = (requestId: string) =>
  ({
    plugin: 'kitty-mod',
    component: 'Pane',
    requestId,
    surface: 'terminal',
    props: { title: 'kitty', isFocused: true, bodyColumns: 120, placement: 'full', scroll: SCROLL, view: {} },
  }) as const

const MANIFEST = JSON.stringify({
  title: 'Clock', width: 200, height: 100, every: 5, command: ['python3', 'widget.py'],
  actions: [{ id: 'hours', label: '12/24h' }],
})

/** A fake engine: two wallpapers, one program widget, and a record of what was run. */
// What `live.py list` says; empty unless a test sets it.
const moving: { id: string; title: string; description: string; thumb: string | null }[] = []

function engine(on: Parameters<Parameters<typeof test>[1]>[1]) {
  const ran: string[][] = []
  const timers: number[] = []
  const written: Record<string, string> = {}
  on('process.hookEnv', () => ({ value: { CLAUDE_PID: '1', CLAUDE_PLUGIN_DATA: '/data' } }))
  on('process.run', (_, e) => {
    const argv = e.argv
    ran.push(argv)
    const words = argv.join(' ')
    const stdout = words.includes('add_image.py')
      ? '/data/background-images/new.jpg'
      : words.includes('hours/widget.py')
      ? argv[2] === 'report'
        ? JSON.stringify({
            project: 'repo', since: '09:00', notes: [],
            periods: [{ title: 'This week', total: '3h 00m  (3.00 h)', days: [['Mon 01 Dec', '3h 00m  (3.00 h)']] }],
          })
        : 'Clocked in at 09:00.'
      : words.includes('live.py') && words.endsWith(' list') && moving.length > 0
      ? JSON.stringify(moving)
      : words.includes(' geometry')
      ? '{"cols":120,"rows":40,"xpixels":1200,"ypixels":800}'
      : words.includes(' thumbs ')
        ? '["/t/a.png","/t/b.png"]'
        : words.includes(' render ')
          ? '/t/w.png'
          : words.includes('widget.py')
            ? '<svg xmlns="http://www.w3.org/2000/svg"/>'
            : 'ok'
    return { value: { exitCode: 0, stdout, stderr: '' } }
  })
  on('fs.list', (_, e) => ({
    value: e.path.endsWith('/background-images') && e.path.startsWith('/data')
      ? [{ name: 'a.jpg', kind: 'file' }, { name: 'b.jpg', kind: 'file' }]
      : e.path === '/data/widgets'
        ? [{ name: 'clock', kind: 'dir' }]
        : [],
  }))
  on('fs.read', (_, e) => {
    if (e.path === '/data/widgets/clock/widget.json') {
      return { value: MANIFEST }
    }
    throw new Error('no such file')
  })
  on('fs.write', (_, e) => {
    written[e.path] = e.text
    return { value: undefined }
  })
  on('fs.exists', () => ({ value: false }))
  on('session.root', () => ({ value: '/repo' }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('ui.close', () => ({ value: undefined }))
  on('ui.invalidate', () => ({ value: undefined }))
  on('ui.toast', () => ({ value: undefined }))
  on('ui.log', () => ({ value: undefined }))
  on('config.list', () => ({ value: [] }))
  on('clock.sleep', () => ({ value: undefined }))
  on('clock.now', () => ({ value: 0 }))
  on('clock.every', (_, e) => {
    timers.push(e.ms)
    return { value: undefined }
  })
  // A dropped command comes back to the prompt box, as the engine does it.
  const box = { text: '' }
  on('prompt.submit', (_, e) => {
    box.text = e.text
    return {}
  })
  on('prompt.read', () => ({ value: { text: box.text, cursor: box.text.length } }))
  on('prompt.fill', (_, e) => {
    box.text = e.text
    return { isFilled: true, text: e.text, cursor: e.text.length }
  })
  return { ran, timers, written, box }
}

const settle = () => new Promise(resolve => setTimeout(resolve, 100))
const helper = (ran: string[][], command: string) => ran.filter(argv => argv.includes(command))

test('a wallpaper is picked by its number', async ($, on) => {
  const { ran } = engine(on)

  await $.prompt.submit({ text: 'select a wallpaper' })
  await settle()
  const ui = await $.ui.mount(pane('kitty-pick'))
  expect((await ui.find({ type: 'Button', text: /\[2\] b\.jpg/ })) !== undefined).toBe(true)
  await ui.input({ key: 'number', text: '2' })
  await settle()

  const shown = helper(ran, 'show')
  expect(shown.at(-1)?.at(-1)).toBe('/data/background-images/b.jpg')
  await ui.unmount()
})

test('a live wallpaper is listed first and starts its animation; a picture stops it', async ($, on) => {
  const { ran } = engine(on)
  moving.push({ id: 'spirals', title: 'Spirals', description: '', thumb: '/t/live.png' })
  const live = () => ran.filter(argv => argv.join(' ').includes('live.py')).map(argv => argv.slice(6))

  await $.prompt.submit({ text: 'select a wallpaper' })
  await settle()
  let ui = await $.ui.mount(pane('kitty-pick'))
  expect((await ui.find({ type: 'Button', text: /\[1\] \u25b6 Spirals/ })) !== undefined).toBe(true)
  await ui.input({ key: 'number', text: '1' })
  await settle()
  expect(live()).toContainEqual(['start', 'spirals'])
  await ui.unmount()

  await $.prompt.submit({ text: 'select a wallpaper' })
  await settle()
  ui = await $.ui.mount(pane('kitty-pick'))
  await ui.input({ key: 'number', text: '2' })
  await settle()
  expect(live()).toContainEqual(['stop'])
  await ui.unmount()
  moving.length = 0
})

test('the dropped command is cleared from the prompt', async ($, on) => {
  const { box } = engine(on)

  await $.prompt.submit({ text: 'select a wallpaper' })
  await settle()
  expect(box.text).toBe('')
})

test('a wallpaper is picked with the mouse, and Cancel shows nothing', async ($, on) => {
  const { ran } = engine(on)

  await $.prompt.submit({ text: 'select a wallpaper' })
  await settle()
  const ui = await $.ui.mount(pane('kitty-pick'))
  await ui.press({ key: 'cancel' })
  await settle()
  expect(helper(ran, 'show').length).toBe(0)

  await $.prompt.submit({ text: 'select a wallpaper' })
  await settle()
  await ui.press({ key: 'pick-0' })
  await settle()
  expect(helper(ran, 'show').at(-1)?.at(-1)).toBe('/data/background-images/a.jpg')
  await ui.unmount()
})

test('a chosen widget is arranged in front, then runs on its own timer behind', async ($, on) => {
  const { ran, timers, written } = engine(on)

  await $.prompt.submit({ text: 'select widgets' })
  await settle()
  const pick = await $.ui.mount(pane('kitty-pick'))
  // The gauges and label are on already; the clock is the fifth.
  await pick.press({ key: 'pick-4' })
  await pick.press({ key: 'done' })
  await settle()

  const front = helper(ran, 'overlay').filter(argv => argv.includes('w-clock'))
  expect(front.length > 0 && front.at(-1)!.includes('--front')).toBe(true)
  expect(timers.includes(5000)).toBe(false) // arranging: out of its timer

  const arrange = await $.ui.mount(pane('kitty-arrange'))
  await arrange.post({ done: false, places: { 'clock': { col: 100, row: 30 } } }, { in: 'canvas' })
  await settle()
  expect(helper(ran, 'place').length > 0).toBe(true)
  await arrange.press({ key: 'done' })
  await settle()

  const back = helper(ran, 'overlay').filter(argv => argv.includes('w-clock'))
  expect(back.at(-1)!.includes('--front')).toBe(false)
  expect(timers.includes(5000)).toBe(true)
  const kept = JSON.parse(written['/data/kitty/widgets.json']!)
  expect(kept.widgets).toEqual(['clock'])
  expect(kept.layout.clock).toEqual({ corner: 'br', x: 0, y: 5 })
  await pick.unmount()
  await arrange.unmount()
})

test('a widget is dragged on the canvas', async ($, on) => {
  const { ran } = engine(on)

  await $.prompt.submit({ text: 'arrange widgets' })
  await settle()
  const ui = await $.ui.mount(pane('kitty-arrange'))
  // The session gauge starts at the top right: grab its box and drag it left and down.
  await ui.pointer({ type: 'down', x: 105, y: 2, button: 'left' }, { in: 'canvas' })
  await ui.pointer({ type: 'move', x: 45, y: 12, button: 'left' }, { in: 'canvas' })
  await ui.pointer({ type: 'up', x: 45, y: 12, button: 'left' }, { in: 'canvas' })
  await settle()

  const spots = JSON.parse(helper(ran, 'place').at(-1)!.at(-2)!)
  expect(spots.session.x < 60).toBe(true)
  expect(spots.session.y > 8).toBe(true)
  await ui.unmount()
})

test('after Done the gauges are under the text again', async ($, on) => {
  const { ran } = engine(on)
  on('session.measure', () => ({ changed: [] }))

  await $.session.measure({
    changed: ['context', 'rateLimits'],
    context: { percent: 40, tokens: 80000, window: 200000 },
    rateLimits: [{ kind: 'five_hour', percentUsed: 20 }],
  })
  await settle()
  await $.prompt.submit({ text: 'arrange widgets' })
  await settle()
  const session = () => helper(ran, 'overlay').filter(argv => argv[argv.indexOf('--slot') + 1] === 'session')
  expect(session().at(-1)!.includes('--front')).toBe(true)
  await $.prompt.submit({ text: 'done' })
  await settle()
  expect(session().at(-1)!.includes('--front')).toBe(false)
  expect(session().at(-1)!.includes('--clear')).toBe(false)
})

test('clock report opens a pane with the totals, and Close shuts it', async ($, on) => {
  const { box } = engine(on)

  await $.prompt.submit({ text: 'clock report' })
  await settle()
  expect(box.text).toBe('')
  const ui = await $.ui.mount(pane('kitty-hours'))
  expect((await ui.find({ type: 'Text', text: /This week: 3h 00m/ })) !== undefined).toBe(true)
  await ui.press({ key: 'close' })
  await settle()
  await ui.unmount()
})

test('clock in runs the hours program in the project', async ($, on) => {
  const { ran } = engine(on)

  await $.prompt.submit({ text: 'clock in' })
  await settle()
  const run = ran.find(argv => argv.some(part => part.endsWith('/widgets/hours/widget.py')))!
  expect(run.slice(2)).toEqual(['in', '/repo'])
})

test('a picture dropped on the wallpaper picker is added and shown', async ($, on) => {
  const { ran } = engine(on)

  await $.prompt.submit({ text: 'select a wallpaper' })
  await settle()
  const ui = await $.ui.mount(pane('kitty-pick'))
  await ui.input({ key: 'number', text: '/tmp/new.jpg', kind: 'change' })
  await settle()

  const added = ran.find(argv => argv.some(part => part.endsWith('/scripts/add_image.py')))!
  expect(added.slice(2)).toEqual(['/data/background-images', '/tmp/new.jpg'])
  expect(helper(ran, 'show').at(-1)?.at(-1)).toBe('/data/background-images/new.jpg')
  await ui.unmount()
})
