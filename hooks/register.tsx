import type { EngineInterface, Register } from 'claude-code'

/**
 * kitty-mod: a fixed background image behind the terminal's text.
 *
 * The image is painted into the `Underlay` layer, which Claude Code draws under
 * its fullscreen interface, the size of the window, and does not scroll with
 * the chat. Each cell is an upper-half block (▀): its foreground is the top
 * pixel and its background the bottom one, so the picture has twice as many
 * pixel rows as the window has text rows. The interface always wins: wherever
 * there is text, a border or a fill, that cell shows the interface instead.
 */

const PLUGIN = 'kitty-mod'
const HALF_BLOCK = 0x2580
const DECODE_MAX_SIDE = 1024
// The Raster palette paints 1024 colour pairs at once; 32 colours keeps every
// (top, bottom) pair within that.
const PALETTE_SIZE = 32
const IMAGE_EXTENSIONS = ['.jpg', '.jpeg', '.png', '.webp', '.bmp', '.gif', '.heic', '.tiff']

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
      cached = { key, cells: buildCells(loaded.pixels, columns, rows, brightness) }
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

function buildCells(image: Pixels, columns: number, rows: number, brightness: number): string {
  const targetW = columns
  const targetH = rows * 2
  const target = coverCrop(image, targetW, targetH, brightness)

  const palette = medianCut(target, PALETTE_SIZE)
  const index = new Uint8Array(targetW * targetH)
  const nearest = new Map<number, number>()
  for (let i = 0; i < index.length; i++) {
    const r = target[i * 3]!
    const g = target[i * 3 + 1]!
    const b = target[i * 3 + 2]!
    const packed = (r << 16) | (g << 8) | b
    let found = nearest.get(packed)
    if (found === undefined) {
      found = nearestColor(palette, r, g, b)
      nearest.set(packed, found)
    }
    index[i] = found
  }

  const words = new Uint32Array(columns * rows * 3)
  for (let row = 0; row < rows; row++) {
    for (let col = 0; col < columns; col++) {
      const top = palette[index[row * 2 * targetW + col]!]!
      const bottom = palette[index[(row * 2 + 1) * targetW + col]!]!
      const at = (row * columns + col) * 3
      words[at] = HALF_BLOCK
      words[at + 1] = top
      words[at + 2] = bottom
    }
  }

  return new Uint8Array(words.buffer).toBase64()
}

/** Scale the image to cover targetW x targetH square pixels, cropping the centre. */
function coverCrop(image: Pixels, targetW: number, targetH: number, brightness: number): Uint8Array {
  const targetAspect = targetW / targetH
  const sourceAspect = image.width / image.height
  let cropW = image.width
  let cropH = image.height
  if (sourceAspect > targetAspect) {
    cropW = image.height * targetAspect
  } else {
    cropH = image.width / targetAspect
  }
  const left = (image.width - cropW) / 2
  const top = (image.height - cropH) / 2
  const stepX = cropW / targetW
  const stepY = cropH / targetH

  const out = new Uint8Array(targetW * targetH * 3)
  for (let ty = 0; ty < targetH; ty++) {
    const y0 = Math.floor(top + ty * stepY)
    const y1 = Math.max(y0 + 1, Math.min(image.height, Math.floor(top + (ty + 1) * stepY)))
    for (let tx = 0; tx < targetW; tx++) {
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
      const to = (ty * targetW + tx) * 3
      out[to] = Math.round((r / n) * brightness)
      out[to + 1] = Math.round((g / n) * brightness)
      out[to + 2] = Math.round((b / n) * brightness)
    }
  }

  return out
}

/** A small median-cut palette: returns colours as 0xRRGGBB. */
function medianCut(rgb: Uint8Array, size: number): number[] {
  const count = rgb.length / 3
  let boxes: Uint32Array[] = [Uint32Array.from({ length: count }, (_, i) => i)]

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
