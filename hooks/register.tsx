import type { EngineInterface, Register } from 'claude-code'

/**
 * kitty-mod: a fixed background image behind the terminal's text.
 *
 * The image is painted into the `Underlay` layer, which Claude Code draws under
 * its fullscreen interface, the size of the window, and does not scroll with
 * the chat. Each cell holds 2x2 pixels as a quadrant block glyph (▘▝▀▖▌▞▛…)
 * in two colours, so the picture has twice the window's columns and rows
 * (or 1x2 with upper half blocks in the "half" resolution). The interface always wins: wherever
 * there is text, a border or a fill, that cell shows the interface instead.
 */

const PLUGIN = 'kitty-mod'
const HALF_BLOCK = 0x2580
const SPACE = 0x20
const DEFAULT_COLOR = 0x01000000
// Quadrant glyphs by bit mask: 1 upper left, 2 upper right, 4 lower left, 8 lower right.
const QUADRANTS = [
  SPACE, 0x2598, 0x259d, 0x2580, 0x2596, 0x258c, 0x259e, 0x259b,
  0x2597, 0x259a, 0x2590, 0x259c, 0x2584, 0x2599, 0x259f, 0x2588,
]
const DECODE_MAX_SIDE = 1400
// The Raster palette paints 1024 colour pairs at once (the rest as their
// nearest): use the richest palette whose pairs fit.
const MAX_PAIRS = 1024
const PALETTE_SIZES = [128, 96, 64, 48, 32]
const PALETTE_SAMPLE = 6000
const IMAGE_EXTENSIONS = ['.jpg', '.jpeg', '.png', '.webp', '.bmp', '.gif', '.heic', '.tiff']

type Mode = 'quadrant' | 'half' | 'braille'

type Pixels = { width: number; height: number; rgb: Uint8Array }

type Loaded =
  | { state: 'idle' }
  | { state: 'loading' }
  | { state: 'ready'; pixels: Pixels; source: string }
  | { state: 'failed'; reason: string }

export const register: Register = (on, options) => {
  let loaded: Loaded = { state: 'idle' }
  let cached: { key: string; cells: string } | null = null

  const brightness = clamp(Number(options.brightness ?? 35), 0, 100) / 100
  const configured = typeof options.image === 'string' ? options.image.trim() : ''
  const mode: Mode =
    options.resolution === 'half' || options.resolution === 'braille' ? options.resolution : 'quadrant'

  on('ui.render', { component: 'Underlay' }, async ($, e, next) => {
    if (e.surface !== 'terminal' || (e.plugin !== undefined && e.plugin !== PLUGIN)) {
      return next(e)
    }

    if (loaded.state === 'idle') {
      loaded = { state: 'loading' }
      void loadImage($, configured).then(
        result => {
          loaded = result
          cached = null
          if (result.state === 'failed') {
            $.ui.log(`${PLUGIN}: ${result.reason}`)
          }
          $.ui.invalidate('ui.render')
        },
        (error: unknown) => {
          loaded = { state: 'failed', reason: String(error) }
          $.ui.log(`${PLUGIN}: ${String(error)}`)
        },
      )
    }

    if (loaded.state !== 'ready') {
      return next(e)
    }

    const columns = Math.min(512, e.props.columns)
    const rows = Math.min(256, e.props.rows)
    if (columns < 1 || rows < 1) {
      return next(e)
    }

    const key = `${columns}x${rows}`
    if (cached === null || cached.key !== key) {
      cached = { key, cells: buildCells(loaded.pixels, columns, rows, brightness, mode) }
    }

    const { Box, Raster } = $.ui.resolve(e)

    return (
      <Box width={columns} height={rows}>
        <Raster key="background" columns={columns} rows={rows} cells={cached.cells} />
      </Box>
    )
  })
}

// ---------------------------------------------------------------------------
// Loading: convert the image to a BMP with a host tool, then parse it here.

type Dollar = EngineInterface

async function loadImage($: Dollar, configured: string): Promise<Loaded> {
  const root = $.plugin.root
  const source = configured !== '' ? resolvePath(root, configured) : await findDefaultImage($, root)
  if (source === null) {
    return { state: 'failed', reason: `no image found: set the "image" option or put a .jpg/.png in ${root}` }
  }

  const env = await $.process.hookEnv()
  const dataDir = env.CLAUDE_PLUGIN_DATA ?? `${root}/.cache`
  const out = `${dataDir}/background-${hash(source)}.bmp`

  const attempts: string[][] = [
    ['sips', '-s', 'format', 'bmp', '-Z', String(DECODE_MAX_SIDE), source, '--out', out],
    [
      'ffmpeg', '-y', '-loglevel', 'error', '-i', source,
      '-vf', `scale='min(${DECODE_MAX_SIDE},iw)':-2`,
      '-frames:v', '1', '-pix_fmt', 'bgr24', out,
    ],
    ['magick', source, '-resize', `${DECODE_MAX_SIDE}x${DECODE_MAX_SIDE}>`, `BMP3:${out}`],
  ]

  const errors: string[] = []
  for (const argv of attempts) {
    try {
      const { exitCode, stderr } = await $.process.run(argv, { timeoutMs: 60_000 })
      if (exitCode === 0) {
        const { base64 } = await $.fs.read(out, { as: 'bytes' })
        return { state: 'ready', pixels: parseBmp(Uint8Array.fromBase64(base64)), source }
      }
      errors.push(`${argv[0]}: ${stderr.trim().split('\n')[0] ?? `exit ${exitCode}`}`)
    } catch (error) {
      errors.push(`${argv[0]}: ${String(error)}`)
    }
  }

  return { state: 'failed', reason: `could not decode ${source} (${errors.join('; ')})` }
}

async function findDefaultImage($: Dollar, root: string): Promise<string | null> {
  const entries = await $.fs.list(root)
  const image = entries
    .filter(entry => entry.kind === 'file' && IMAGE_EXTENSIONS.some(ext => entry.name.toLowerCase().endsWith(ext)))
    .sort((a, b) => a.name.localeCompare(b.name))[0]

  return image === undefined ? null : `${root}/${image.name}`
}

function resolvePath(root: string, path: string): string {
  return path.startsWith('/') ? path : `${root}/${path}`
}

function parseBmp(bytes: Uint8Array): Pixels {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
  if (view.getUint16(0, false) !== 0x424d) {
    throw new Error('not a BMP file')
  }

  const offset = view.getUint32(10, true)
  const width = view.getInt32(18, true)
  const rawHeight = view.getInt32(22, true)
  const bpp = view.getUint16(28, true)
  if (bpp !== 24 && bpp !== 32) {
    throw new Error(`unsupported BMP depth ${bpp}`)
  }

  const height = Math.abs(rawHeight)
  const isTopDown = rawHeight < 0
  const bytesPerPixel = bpp / 8
  const stride = Math.ceil((width * bytesPerPixel) / 4) * 4
  const rgb = new Uint8Array(width * height * 3)

  for (let y = 0; y < height; y++) {
    const row = offset + (isTopDown ? y : height - 1 - y) * stride
    for (let x = 0; x < width; x++) {
      const at = row + x * bytesPerPixel
      const to = (y * width + x) * 3
      rgb[to] = bytes[at + 2]!
      rgb[to + 1] = bytes[at + 1]!
      rgb[to + 2] = bytes[at]!
    }
  }

  return { width, height, rgb }
}

// ---------------------------------------------------------------------------
// Drawing: cover-crop to the window, average, dim, quantize, pack the cells.

function buildCells(image: Pixels, columns: number, rows: number, brightness: number, mode: Mode): string {
  const across = mode === 'half' ? 1 : 2
  const down = mode === 'braille' ? 4 : 2
  const gridW = columns * across
  const gridH = rows * down
  // A cell is about twice as tall as it is wide: the window's true aspect.
  const target = coverCrop(image, gridW, gridH, columns / (rows * 2), brightness)

  // Try the richest palette whose (foreground, background) pairs still fit
  // the Raster's 1024 at once; fall back to fewer colours if they do not.
  let words = new Uint32Array(0)
  for (const size of PALETTE_SIZES) {
    const palette = medianCut(target, size)
    const nearest = new Map<number, number>()
    const pairs = new Set<number>()
    words = new Uint32Array(columns * rows * 3)

    for (let row = 0; row < rows; row++) {
      for (let col = 0; col < columns; col++) {
        const cell =
          mode === 'quadrant'
            ? quadrantCell(target, gridW, col * 2, row * 2)
            : mode === 'braille'
              ? brailleCell(target, gridW, col * 2, row * 4)
              : halfCell(target, gridW, col, row * 2)
        const fg = paletteIndex(palette, nearest, cell.fg)
        const bg = paletteIndex(palette, nearest, cell.bg)
        const at = (row * columns + col) * 3
        if (fg === bg || cell.glyph === SPACE) {
          words[at] = SPACE
          words[at + 1] = DEFAULT_COLOR
          words[at + 2] = palette[bg]!
          pairs.add(bg)
        } else {
          words[at] = cell.glyph
          words[at + 1] = palette[fg]!
          words[at + 2] = palette[bg]!
          pairs.add(fg * 256 + bg + 65536)
        }
      }
    }

    if (pairs.size <= MAX_PAIRS) break
  }

  return new Uint8Array(words.buffer).toBase64()
}

type Cell = { glyph: number; fg: number; bg: number }

/** One cell from a 1x2 block: the upper half block, top pixel as foreground. */
function halfCell(rgb: Uint8Array, gridW: number, x: number, y: number): Cell {
  const top = pixelAt(rgb, gridW, x, y)
  const bottom = pixelAt(rgb, gridW, x, y + 1)
  return { glyph: HALF_BLOCK, fg: top, bg: bottom }
}

/**
 * One cell from a 2x2 block: of the 16 quadrant glyphs, the two-colour split
 * with the least error. The larger group is the background, since a cell
 * crowded by text shows its background alone.
 */
function quadrantCell(rgb: Uint8Array, gridW: number, x: number, y: number): Cell {
  // Order matches the quadrant bits: 1 upper left, 2 upper right, 4 lower left, 8 lower right.
  const px = [
    pixelAt(rgb, gridW, x, y),
    pixelAt(rgb, gridW, x + 1, y),
    pixelAt(rgb, gridW, x, y + 1),
    pixelAt(rgb, gridW, x + 1, y + 1),
  ]

  let bestMask = 0
  let bestError = Infinity
  let bestFg = 0
  let bestBg = 0
  // Masks 0..7 with bit 8 clear cover each split once (a mask and its complement are the same split).
  for (let mask = 0; mask < 8; mask++) {
    const a = meanOf(px, mask)
    const b = meanOf(px, ~mask & 15)
    let error = 0
    for (let i = 0; i < 4; i++) {
      error += distance(px[i]!, (mask >> i) & 1 ? a : b)
    }
    if (error < bestError) {
      bestError = error
      bestMask = mask
      bestFg = a
      bestBg = b
    }
  }

  if (bestMask === 0) {
    return { glyph: SPACE, fg: bestBg, bg: bestBg }
  }

  // Make the foreground the minority (or, on a tie, keep it as found).
  if (popcount(bestMask) > 2) {
    return { glyph: QUADRANTS[~bestMask & 15]!, fg: bestBg, bg: bestFg }
  }
  return { glyph: QUADRANTS[bestMask]!, fg: bestFg, bg: bestBg }
}

// Braille dot bits by position in the 2x4 cell, row-major.
const BRAILLE_BITS = [0x01, 0x08, 0x02, 0x10, 0x04, 0x20, 0x40, 0x80]

/**
 * One cell from a 2x4 block as a braille glyph: the pixels are split by
 * brightness into the two groups that differ least within themselves; the
 * brighter group becomes the dots, the darker the cell's background.
 */
function brailleCell(rgb: Uint8Array, gridW: number, x: number, y: number): Cell {
  const px: number[] = []
  for (let dy = 0; dy < 4; dy++) {
    for (let dx = 0; dx < 2; dx++) {
      px.push(pixelAt(rgb, gridW, x + dx, y + dy))
    }
  }
  const order = [0, 1, 2, 3, 4, 5, 6, 7].sort((a, b) => luma(px[a]!) - luma(px[b]!))

  let bestSplit = 0
  let bestError = Infinity
  let bestDark = 0
  let bestLight = 0
  for (let split = 1; split < 8; split++) {
    let darkMask = 0
    for (let i = 0; i < split; i++) darkMask |= 1 << order[i]!
    const dark = meanOfN(px, darkMask)
    const light = meanOfN(px, ~darkMask & 0xff)
    let error = 0
    for (let i = 0; i < 8; i++) {
      error += distance(px[i]!, (darkMask >> i) & 1 ? dark : light)
    }
    if (error < bestError) {
      bestError = error
      bestSplit = split
      bestDark = dark
      bestLight = light
    }
  }

  if (distance(bestDark, bestLight) < BRAILLE_FLAT) {
    return { glyph: SPACE, fg: meanOfN(px, 0xff), bg: meanOfN(px, 0xff) }
  }

  let glyph = 0x2800
  for (let i = bestSplit; i < 8; i++) glyph |= BRAILLE_BITS[order[i]!]!
  return { glyph, fg: bestLight, bg: bestDark }
}

// Below this colour distance a cell's two groups read as one: draw it flat.
const BRAILLE_FLAT = 120

function luma(c: number): number {
  return 2 * ((c >> 16) & 0xff) + 5 * ((c >> 8) & 0xff) + ((c & 0xff))
}

function meanOfN(px: number[], mask: number): number {
  let r = 0
  let g = 0
  let b = 0
  let n = 0
  for (let i = 0; i < px.length; i++) {
    if ((mask >> i) & 1) {
      const c = px[i]!
      r += (c >> 16) & 0xff
      g += (c >> 8) & 0xff
      b += c & 0xff
      n++
    }
  }
  if (n === 0) return 0
  return (Math.round(r / n) << 16) | (Math.round(g / n) << 8) | Math.round(b / n)
}

function pixelAt(rgb: Uint8Array, gridW: number, x: number, y: number): number {
  const at = (y * gridW + x) * 3
  return (rgb[at]! << 16) | (rgb[at + 1]! << 8) | rgb[at + 2]!
}

function meanOf(px: number[], mask: number): number {
  let r = 0
  let g = 0
  let b = 0
  let n = 0
  for (let i = 0; i < 4; i++) {
    if ((mask >> i) & 1) {
      const c = px[i]!
      r += (c >> 16) & 0xff
      g += (c >> 8) & 0xff
      b += c & 0xff
      n++
    }
  }
  if (n === 0) return 0
  return (Math.round(r / n) << 16) | (Math.round(g / n) << 8) | Math.round(b / n)
}

function distance(c1: number, c2: number): number {
  const dr = ((c1 >> 16) & 0xff) - ((c2 >> 16) & 0xff)
  const dg = ((c1 >> 8) & 0xff) - ((c2 >> 8) & 0xff)
  const db = (c1 & 0xff) - (c2 & 0xff)
  return 2 * dr * dr + 4 * dg * dg + 3 * db * db
}

function popcount(mask: number): number {
  return (mask & 1) + ((mask >> 1) & 1) + ((mask >> 2) & 1) + ((mask >> 3) & 1)
}

function paletteIndex(palette: number[], cache: Map<number, number>, color: number): number {
  let found = cache.get(color)
  if (found === undefined) {
    found = nearestColor(palette, (color >> 16) & 0xff, (color >> 8) & 0xff, color & 0xff)
    cache.set(color, found)
  }
  return found
}

/**
 * Scale the image to cover a gridW x gridH grid whose whole is `aspect` wide
 * per unit of height on screen, cropping the centre.
 */
function coverCrop(image: Pixels, gridW: number, gridH: number, aspect: number, brightness: number): Uint8Array {
  const sourceAspect = image.width / image.height
  let cropW = image.width
  let cropH = image.height
  if (sourceAspect > aspect) {
    cropW = image.height * aspect
  } else {
    cropH = image.width / aspect
  }
  const left = (image.width - cropW) / 2
  const top = (image.height - cropH) / 2
  const stepX = cropW / gridW
  const stepY = cropH / gridH

  const out = new Uint8Array(gridW * gridH * 3)
  for (let ty = 0; ty < gridH; ty++) {
    const y0 = Math.floor(top + ty * stepY)
    const y1 = Math.max(y0 + 1, Math.min(image.height, Math.floor(top + (ty + 1) * stepY)))
    for (let tx = 0; tx < gridW; tx++) {
      const x0 = Math.floor(left + tx * stepX)
      const x1 = Math.max(x0 + 1, Math.min(image.width, Math.floor(left + (tx + 1) * stepX)))
      let r = 0
      let g = 0
      let b = 0
      let n = 0
      for (let y = y0; y < y1; y++) {
        let at = (y * image.width + x0) * 3
        for (let x = x0; x < x1; x++) {
          r += image.rgb[at]!
          g += image.rgb[at + 1]!
          b += image.rgb[at + 2]!
          at += 3
          n++
        }
      }
      const to = (ty * gridW + tx) * 3
      out[to] = Math.round((r / n) * brightness)
      out[to + 1] = Math.round((g / n) * brightness)
      out[to + 2] = Math.round((b / n) * brightness)
    }
  }

  return out
}

/** A small median-cut palette: returns colours as 0xRRGGBB. */
function medianCut(rgb: Uint8Array, size: number): number[] {
  // Build the palette from at most PALETTE_SAMPLE pixels, spread evenly.
  const count = rgb.length / 3
  const step = Math.max(1, Math.floor(count / PALETTE_SAMPLE))
  let boxes: Uint32Array[] = [Uint32Array.from({ length: Math.ceil(count / step) }, (_, i) => i * step)]

  while (boxes.length < size) {
    let widest = -1
    let widestRange = 0
    let widestChannel = 0
    boxes.forEach((box, i) => {
      if (box.length < 2) return
      for (let c = 0; c < 3; c++) {
        let min = 255
        let max = 0
        for (const p of box) {
          const v = rgb[p * 3 + c]!
          if (v < min) min = v
          if (v > max) max = v
        }
        if (max - min > widestRange) {
          widestRange = max - min
          widest = i
          widestChannel = c
        }
      }
    })
    if (widest < 0 || widestRange === 0) break

    const box = boxes[widest]!
    const c = widestChannel
    const sorted = Array.from(box).sort((a, b) => rgb[a * 3 + c]! - rgb[b * 3 + c]!)
    const half = sorted.length >> 1
    boxes = [
      ...boxes.slice(0, widest),
      Uint32Array.from(sorted.slice(0, half)),
      Uint32Array.from(sorted.slice(half)),
      ...boxes.slice(widest + 1),
    ]
  }

  return boxes.map(box => {
    let r = 0
    let g = 0
    let b = 0
    for (const p of box) {
      r += rgb[p * 3]!
      g += rgb[p * 3 + 1]!
      b += rgb[p * 3 + 2]!
    }
    const n = Math.max(1, box.length)
    return (Math.round(r / n) << 16) | (Math.round(g / n) << 8) | Math.round(b / n)
  })
}

function nearestColor(palette: number[], r: number, g: number, b: number): number {
  let best = 0
  let bestDistance = Infinity
  for (let i = 0; i < palette.length; i++) {
    const color = palette[i]!
    const dr = ((color >> 16) & 0xff) - r
    const dg = ((color >> 8) & 0xff) - g
    const db = (color & 0xff) - b
    const distance = 2 * dr * dr + 4 * dg * dg + 3 * db * db
    if (distance < bestDistance) {
      bestDistance = distance
      best = i
    }
  }
  return best
}

function clamp(value: number, min: number, max: number): number {
  return Number.isFinite(value) ? Math.min(max, Math.max(min, value)) : min
}

function hash(text: string): string {
  let h = 2166136261
  for (let i = 0; i < text.length; i++) {
    h = Math.imul(h ^ text.charCodeAt(i), 16777619)
  }
  return (h >>> 0).toString(16)
}
