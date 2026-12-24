#!/usr/bin/env python3
"""kitty-mod's renderer: draws a background image and overlays (the gauges)
under the terminal's text with the kitty graphics protocol.

Claude Code owns the terminal, so this helper writes to the terminal device of
the Claude Code process (found from its pid) in single, self-contained writes:
save the cursor, move to a cell, place an image under the cells' backgrounds,
restore the cursor.

Pixels go to the terminal through memory, never through files: each image is
put in a POSIX shared-memory object that the terminal reads and removes
(`t=s`), or, where there is none, inline as base64 (`t=d`, KITTY_MOD_TRANSPORT=direct).
ffmpeg streams cross-fade frames through a pipe, and overlay SVGs are rendered
by librsvg's rsvg-convert from stdin to stdout. The only files are the cache of
prepared (scaled, dimmed) background stills and small JSON state.

Usage:
  kitty_bg.py --pid PID --cache DIR show IMAGE [--brightness 35] [--blur 0] [--fade 1.5] [--transition fade] [--fps 15]
  kitty_bg.py --pid PID --cache DIR refresh [--overlays-only]   # re-send the last image (and re-place overlays): a resize, a reload
  kitty_bg.py --pid PID --cache DIR clear
  kitty_bg.py --pid PID --cache DIR overlay TEMPLATE.svg [--set k=v ...] [--from k=v ...] [--seconds 1.5]
              [--slot NAME] [--size 150] [--height H] [--margin 50] [--margin-x 50] [--corner tr]
              [--breathe KEY [--period 2] [--loop-fps 8]]
                                                 # an SVG template over the background, under the text;
                                                 # --breathe keeps it playing, KEY going 0 -> 1 -> 0 each period
  kitty_bg.py --pid PID --cache DIR overlay --slot NAME --clear
  kitty_bg.py --pid PID --cache DIR overlay ... [--units cells] [--front] [--raw]
                                                 # margins in cells; --front draws over the text (arranging);
                                                 # --raw takes the SVG as it is, no expressions (program widgets)
  kitty_bg.py --pid PID --cache DIR place '{"SLOT": {"corner": "tl", "x": 3, "y": 2}}' [--front]
                                                 # move drawn overlays (cells from a corner), no pixels sent
  kitty_bg.py --pid PID --cache DIR drawn        # the overlay slots drawn on this terminal
  kitty_bg.py --pid PID --cache DIR geometry     # {"cols", "rows", "xpixels", "ypixels"}
  kitty_bg.py --cache DIR thumbs IMAGE...        # a small PNG of each, as a JSON list (null: unreadable)
  kitty_bg.py --cache DIR render FILE.svg [--set k=v ...] [--raw] --size W [--height H]
                                                 # one SVG to a PNG file (a widget's preview); prints its path
  kitty_bg.py transitions                        # the transition names, one per line
  kitty_bg.py list DIR [--recursive]             # the images in DIR, one absolute path per line
  kitty_bg.py adopt ROOT DEST                    # copy images added to earlier versions' folders into DEST

Overlay templates are SVG with double-brace expressions over the --set values
(numbers or text; numbers in both --from and --set are animated). The
expressions are a small, safe language: arithmetic, comparisons, `a if c else b`,
and the functions in TEMPLATE_FUNCTIONS; no attributes, no imports.
Needs ffmpeg, and rsvg-convert (brew install librsvg) for overlays (else an
ffmpeg built with librsvg, through a temporary folder). Prints one line: what
it did, or the error (exit status 1).
"""

import argparse
import ast
import base64
import fcntl
import functools
import glob
import hashlib
import json
import math
import mmap
import os
import re
import secrets
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time
from concurrent.futures import ThreadPoolExecutor

try:
    import _posixshmem
except ImportError:  # no POSIX shared memory: send inline
    _posixshmem = None

# Transitions: ffmpeg xfade's built-in ones, plus CUSTOM ones defined as an
# xfade `custom` expression (see `ffmpeg -h filter=xfade`: A and B are the two
# images' pixel values, P the progress from 1 down to 0, X/Y/W/H the position
# and size). To add a transition, add an entry to CUSTOM.
BUILTIN = (
    'fade fadeblack fadewhite fadegrays fadefast fadeslow dissolve pixelize radial distance '
    'wipeleft wiperight wipeup wipedown wipetl wipetr wipebl wipebr '
    'slideleft slideright slideup slidedown smoothleft smoothright smoothup smoothdown '
    'circlecrop rectcrop circleopen circleclose vertopen vertclose horzopen horzclose '
    'diagtl diagtr diagbl diagbr hlslice hrslice vuslice vdslice hblur squeezeh squeezev zoomin '
    'hlwind hrwind vuwind vdwind coverleft coverright coverup coverdown '
    'revealleft revealright revealup revealdown'
).split()
CUSTOM = {}
TRANSITIONS = ['none', *BUILTIN, *CUSTOM]
IMAGE_EXTENSIONS = ('.jpg', '.jpeg', '.png', '.webp', '.bmp', '.gif', '.heic', '.tiff')

# Layer: below INT32_MIN/2 draws under the cells' own background colours, so the
# selection highlight and any coloured cell show over the image; plain cells
# (the default background) stay see-through.
# Overlays (the token gauge) sit above the background, still under the cells' backgrounds.
Z_INDEX = -1073741900
OVERLAY_Z = -1073741830
FRONT_Z = 1  # over the text: while the widgets are being arranged
THUMB_SIZE = (390, 210)

IDS = (4242, 4243)  # the background: two image ids, swapped on every frame so a new frame lands before the old one goes
SLOT_BASE = 4300    # overlay slots: a block of SLOT_IDS ids each, in the order slots were first drawn (slots.json)
SLOT_IDS = 64       # [0], [1]: the drawn frame, swapped; [2:]: a breathing loop's frames, sent once
MAX_WIDTH = 1920
CACHE_BYTES = 48 * 1024 * 1024  # prepared images kept, newest first (the shown one always stays)
SHM_WAIT = float(os.environ.get('KITTY_MOD_SHM_WAIT', '1.5'))  # how long the terminal gets to take shared memory


def fail(message):
    print(message)
    sys.exit(1)


def find_tty(pid):
    tty = subprocess.run(['ps', '-o', 'tty=', '-p', str(pid)], capture_output=True, text=True).stdout.strip()
    if not tty or tty in ('?', '??'):
        fail(f'no terminal found for process {pid}')
    return tty if tty.startswith('/dev/') else f'/dev/{tty}'


def window_size(tty):
    fd = os.open(tty, os.O_RDONLY | os.O_NOCTTY)
    try:
        rows, cols, xpixels, ypixels = struct.unpack('HHHH', fcntl.ioctl(fd, termios.TIOCGWINSZ, b'\0' * 8))
    finally:
        os.close(fd)
    if xpixels == 0 or ypixels == 0:
        # The terminal does not report pixels: assume 10x20 cells.
        xpixels, ypixels = cols * 10, rows * 20
    return max(1, cols), max(1, rows), xpixels, ypixels


# ---------------------------------------------------------------------------
# Talking to the terminal.

def apc(keys, payload=''):
    """One graphics command. q=2: the terminal never answers, so nothing lands in Claude Code's input."""
    return f'\x1b_G{keys},q=2;{payload}\x1b\\' if payload else f'\x1b_G{keys},q=2\x1b\\'


class Terminal:
    """Writes to the tty, one write per update; pixels through shared memory (or inline)."""

    def __init__(self, tty):
        self.tty = tty
        self.fd = os.open(tty, os.O_WRONLY | os.O_NOCTTY)
        self.shm = _posixshmem is not None and os.environ.get('KITTY_MOD_TRANSPORT', 'shm') != 'direct'
        self.pending = []  # shared-memory names the terminal has not taken yet

    def write(self, text):
        view = memoryview(text.encode() if isinstance(text, str) else text)
        while view:
            view = view[os.write(self.fd, view):]

    def transmit(self, data, keys):
        """The command(s) that send `data` with `keys` (a=T/a=t, f, s, v, i, placement keys)."""
        if self.shm:
            name = f'/kmod-{secrets.token_hex(8)}'  # unguessable; created exclusively, owner-only
            fd = _posixshmem.shm_open(name, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
            try:
                os.ftruncate(fd, len(data))
                with mmap.mmap(fd, len(data)) as view:
                    view[:] = data
            except BaseException:
                _posixshmem.shm_unlink(name)
                raise
            finally:
                os.close(fd)
            self.pending.append(name)
            return apc(f'{keys},t=s,S={len(data)}', base64.b64encode(name.encode()).decode())
        encoded = base64.b64encode(data).decode()
        chunks = [encoded[i:i + 4096] for i in range(0, len(encoded), 4096)] or ['']
        out = []
        for index, chunk in enumerate(chunks):
            more = int(index < len(chunks) - 1)
            out.append(apc(f'{keys},t=d,m={more}' if index == 0 else f'm={more}', chunk))
        return ''.join(out)

    def close(self):
        """Give the terminal a moment to take what was sent; remove what it left."""
        deadline = time.monotonic() + SHM_WAIT
        while self.pending and time.monotonic() < deadline:
            self.pending = [name for name in self.pending if shm_exists(name)]
            if self.pending:
                time.sleep(0.01)
        for name in self.pending:
            try:
                _posixshmem.shm_unlink(name)
            except OSError:
                pass
        self.pending = []
        os.close(self.fd)


def shm_exists(name):
    try:
        os.close(_posixshmem.shm_open(name, os.O_RDONLY, 0))
        return True
    except OSError:
        return False


def at_cell(row, col, commands):
    """Save the cursor, go to a cell, run the commands, restore the cursor: one unit."""
    return f'\x1b7\x1b[{row + 1};{col + 1}H{commands}\x1b8'


def delete(image_id, free=True):
    """Remove an image's placements; `free` drops its data too (d=I), else it stays for re-placing (d=i)."""
    return apc(f'a=d,d={"I" if free else "i"},i={image_id}')


def background_keys(width, height, cols, rows, image_id):
    return f'a=T,f=24,s={width},v={height},i={image_id},p=1,c={cols},r={rows},C=1,z={Z_INDEX}'


def overlay_spot(size, geometry, corner, margin, margin_x, height=None, units='px'):
    """The cell and pixel offset of a `size` x `height` overlay (square by default) `margin_x` px from its side,
    `margin` from top/bottom."""
    cols, rows, xpixels, ypixels = geometry
    cell_w, cell_h = max(1, xpixels // cols), max(1, ypixels // rows)
    height = size if height is None else height
    if units == 'cells':
        # Whole cells from the corner, as the module's `spotToCell` works them out.
        wide, tall = -(-size // cell_w), -(-height // cell_h)
        col = margin_x if 'l' in corner else cols - margin_x - wide
        row = margin if 't' in corner else rows - margin - tall
        return max(0, min(rows - tall, row)), max(0, min(cols - wide, col)), 0, 0
    x = margin_x if 'l' in corner else xpixels - margin_x - size
    y = margin if 't' in corner else ypixels - margin - height
    x, y = max(0, x), max(0, y)
    col, row = min(cols - 1, x // cell_w), min(rows - 1, y // cell_h)
    return row, col, x - col * cell_w, y - row * cell_h


def overlay_place_keys(spot, image_id, front=False):
    _, _, dx, dy = spot
    return f'i={image_id},p=1,X={dx},Y={dy},C=1,z={FRONT_Z if front else OVERLAY_Z}'


def state_spot(state, geometry):
    return overlay_spot(state['size'], geometry, state['corner'], state['margin'], state['margin_x'],
                        state.get('height'), state.get('units', 'px'))


# ---------------------------------------------------------------------------
# Overlay templates: SVG with double-brace expressions, evaluated safely.

# librsvg draws emoji in one colour (the text's), so the coloured circles and
# squares are tinted their own colour instead.
EMOJI_TINTS = {
    '🔴': '#e8322b', '🟠': '#f7911b', '🟡': '#fdcb2e', '🟢': '#5fb846', '🔵': '#1f8ee8',
    '🟣': '#a35fd0', '🟤': '#9a6a3d', '⚫': '#222222', '⚪': '#f2f2f2',
    '🟥': '#e8322b', '🟧': '#f7911b', '🟨': '#fdcb2e', '🟩': '#5fb846', '🟦': '#1f8ee8',
    '🟪': '#a35fd0', '🟫': '#9a6a3d', '⬛': '#222222', '⬜': '#f2f2f2',
}


def mix(a, b, t):
    """A colour between `a` and `b` (#rrggbb), `t` from 0 to 1."""
    if not all(isinstance(c, str) and re.fullmatch(r'#[0-9a-fA-F]{6}', c) for c in (a, b)):
        raise ValueError('mix() takes two #rrggbb colours')
    t = min(1.0, max(0.0, float(t)))
    pa = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    pb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return '#' + ''.join(f'{round(x + (y - x) * t):02x}' for x, y in zip(pa, pb))


TEMPLATE_FUNCTIONS = {'mix': mix, 'sin': math.sin, 'cos': math.cos, 'rad': math.radians, 'min': min, 'max': max,
                      'round': round, 'abs': abs, 'int': int, 'str': str, 'len': len}
MAX_TEXT = 1000  # longest text an expression may make


class TemplateError(Exception):
    pass


@functools.lru_cache(maxsize=256)
def parse_expression(source):
    try:
        return ast.parse(source.strip(), mode='eval').body
    except SyntaxError as error:
        raise TemplateError(f'cannot read {{{{{source}}}}}: {error.msg}') from None


def evaluate(node, values):
    """A small expression language over numbers and text: no attributes, subscripts, imports or lambdas."""
    def number(x):
        if isinstance(x, bool) or not isinstance(x, (int, float)):
            raise TemplateError('expected a number')
        return x

    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, str, bool)):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in values:
            return values[node.id]
        raise TemplateError(f'unknown name {node.id!r}')
    if isinstance(node, ast.BinOp):
        left, right = evaluate(node.left, values), evaluate(node.right, values)
        if isinstance(node.op, ast.Add) and isinstance(left, str) and isinstance(right, str):
            if len(left) + len(right) > MAX_TEXT:
                raise TemplateError('text too long')
            return left + right
        ops = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
               ast.Div: lambda a, b: a / b, ast.Mod: lambda a, b: a % b, ast.FloorDiv: lambda a, b: a // b}
        if type(node.op) not in ops:
            raise TemplateError(f'operator {type(node.op).__name__} is not allowed')
        try:
            return ops[type(node.op)](number(left), number(right))
        except ZeroDivisionError:
            raise TemplateError('division by zero') from None
    if isinstance(node, ast.UnaryOp):
        operand = evaluate(node.operand, values)
        if isinstance(node.op, ast.Not):
            return not operand
        if isinstance(node.op, ast.USub):
            return -number(operand)
        if isinstance(node.op, ast.UAdd):
            return +number(operand)
    if isinstance(node, ast.BoolOp):
        result = None
        for value in node.values:
            result = evaluate(value, values)
            if isinstance(node.op, ast.And) and not result or isinstance(node.op, ast.Or) and result:
                return result
        return result
    if isinstance(node, ast.Compare):
        left = evaluate(node.left, values)
        ops = {ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b, ast.Lt: lambda a, b: a < b,
               ast.LtE: lambda a, b: a <= b, ast.Gt: lambda a, b: a > b, ast.GtE: lambda a, b: a >= b}
        for op, comparator in zip(node.ops, node.comparators):
            right = evaluate(comparator, values)
            if type(op) not in ops:
                raise TemplateError(f'comparison {type(op).__name__} is not allowed')
            try:
                if not ops[type(op)](left, right):
                    return False
            except TypeError:
                raise TemplateError('cannot compare text with a number') from None
            left = right
        return True
    if isinstance(node, ast.IfExp):
        return evaluate(node.body if evaluate(node.test, values) else node.orelse, values)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        function = TEMPLATE_FUNCTIONS.get(node.func.id)
        if function is None or node.func.id in values:
            raise TemplateError(f'unknown function {node.func.id!r}')
        args = [evaluate(arg, values) for arg in node.args]
        try:
            result = function(*args)
        except (TypeError, ValueError, OverflowError) as error:
            raise TemplateError(f'{node.func.id}(): {error}') from None
        if isinstance(result, str) and len(result) > MAX_TEXT:
            raise TemplateError('text too long')
        return result
    raise TemplateError(f'{type(node).__name__} is not allowed in a template')


def fill_template(template, values):
    """Replace each double-brace expression with its value (numbers rounded, text escaped for XML)."""
    def value(match):
        result = evaluate(parse_expression(match.group(1)), values)
        if isinstance(result, bool):
            result = int(result)
        if isinstance(result, float):
            result = f'{result:.3f}'.rstrip('0').rstrip('.')
        text = str(result).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')
        for emoji, colour in EMOJI_TINTS.items():
            text = text.replace(emoji, f'<tspan fill="{colour}">{emoji}</tspan>')
        return text
    return re.sub(r'\{\{(.*?)\}\}', value, template, flags=re.S)


def parse_values(pairs):
    values = {}
    for pair in pairs:
        key, _, text = pair.partition('=')
        if not re.fullmatch(r'[A-Za-z_]\w*', key):
            fail(f'bad value name: {key!r}')
        try:
            number = float(text)
            values[key] = number if math.isfinite(number) else text
        except ValueError:
            values[key] = text
    return values


def render_svgs(svgs, size, height=None):
    """Render SVG documents to images `size` px wide, `height` high (default square), in order: (data, format) each.

    rsvg-convert reads stdin and writes PNG to stdout: nothing touches the disk.
    Without it, an ffmpeg built with librsvg renders them through a temporary folder.
    """
    height = size if height is None else height
    if shutil.which('rsvg-convert'):
        def one(svg):
            done = subprocess.run(['rsvg-convert', '-w', str(size), '-h', str(height), '-f', 'png'],
                                  input=svg.encode(), capture_output=True, timeout=30)
            if done.returncode != 0 or not done.stdout:
                raise RuntimeError(f'rsvg-convert failed: {done.stderr.decode().strip()[-200:]}')
            return done.stdout, 100
        with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as pool:
            yield from pool.map(one, svgs)
        return
    if shutil.which('ffmpeg') is None or 'librsvg' not in subprocess.run(
            ['ffmpeg', '-hide_banner', '-decoders'], capture_output=True, text=True).stdout:
        fail('no SVG renderer: install rsvg-convert (brew install librsvg)')
    with tempfile.TemporaryDirectory(prefix='kitty-mod-') as folder:
        for index, svg in enumerate(svgs):
            with open(os.path.join(folder, f's{index:04d}.svg'), 'w') as f:
                f.write(svg)
        done = subprocess.run(['ffmpeg', '-loglevel', 'error', '-width', str(size), '-height', str(height),
                               '-keep_ar', '0', '-i', os.path.join(folder, 's%04d.svg'),
                               # librsvg hands over premultiplied alpha; the terminal expects it straight.
                               '-vf', 'format=gbrap,unpremultiply=inplace=1,format=rgba',
                               '-f', 'rawvideo', '-pix_fmt', 'rgba', 'pipe:1'], capture_output=True)
        if done.returncode != 0:
            fail(f'ffmpeg failed: {done.stderr.decode().strip()[-200:]}')
        frame = size * height * 4
        for i in range(0, len(done.stdout) - frame + 1, frame):
            yield done.stdout[i:i + frame], 32


def image_keys(fmt, size, height=None):
    return 'f=100' if fmt == 100 else f'f={fmt},s={size},v={size if height is None else height}'


# ---------------------------------------------------------------------------
# Overlay slots.

def slot_ids(cache, slot, register=True):
    """The slot's block of image ids; None for a slot never drawn when not registering."""
    path = os.path.join(cache, 'slots.json')
    try:
        with open(path) as f:
            slots = json.load(f)
    except (OSError, ValueError):
        slots = []
    if slot not in slots:
        if not register:
            return None
        slots.append(slot)
        with open(path, 'w') as f:
            json.dump(slots, f)
    base = SLOT_BASE + SLOT_IDS * slots.index(slot)
    return list(range(base, base + SLOT_IDS))


def screen_dir(cache, tty):
    """What is on one terminal (its image, overlays and loops): every session has its own, so none
    re-places or clears another's. Only the stills, the slot ids and the last image are shared."""
    path = os.path.join(cache, 'screens', re.sub(r'[^A-Za-z0-9]+', '-', tty).strip('-'))
    os.makedirs(path, exist_ok=True)
    return path


def overlay_states(screen):
    return sorted(glob.glob(os.path.join(screen, 'overlay-*.json')))


def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, value):
    tmp = f'{path}.{os.getpid()}.tmp'
    with open(tmp, 'w') as f:
        json.dump(value, f)
    os.replace(tmp, path)


def stop_loop(cache, slot):
    """Stop a slot's breathing loop, if one runs; True if it did."""
    path = os.path.join(cache, f'loop-{slot}.pid')
    stopped = False
    try:
        with open(path) as f:
            pid = int(f.read().strip())
        # Only our own loop: the pid file could be stale and the pid reused.
        command = subprocess.run(['ps', '-o', 'command=', '-p', str(pid)], capture_output=True, text=True).stdout
        if 'kitty_bg.py' in command and f'--slot {slot}' in command:
            os.kill(pid, signal.SIGTERM)
            stopped = True
    except (OSError, ValueError):
        pass
    if os.path.exists(path):
        os.remove(path)
    return stopped


def loop_command(args, tty, cache):
    """Play a slot's breath over and over (placements only: the frames are in the terminal already),
    until stopped or Claude Code is gone."""
    state = read_json(os.path.join(screen_dir(cache, tty), f'overlay-{args.slot}.json'), {})
    loop = state.get('loop')
    if not loop:
        return
    frames, interval = loop['ids'], 1 / loop['fps']
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    term = Terminal(tty)
    previous = state['id']
    geometry, spot, checked = None, None, 0.0
    next_time = time.monotonic()
    try:
        while True:
            for frame in frames:
                now = time.monotonic()
                if now - checked > 1:
                    os.kill(args.pid, 0)  # Claude Code still there? (OSError ends the loop)
                    checked = now
                size_now = window_size(tty)
                if size_now != geometry:
                    geometry = size_now
                    spot = state_spot(state, geometry)
                term.write(at_cell(spot[0], spot[1], apc(f'a=p,{overlay_place_keys(spot, frame)}') +
                                   delete(previous, free=False)))
                previous = frame
                next_time += interval
                time.sleep(max(0.0, next_time - time.monotonic()))
    except OSError:
        return


def overlay_command(args, tty, cache):
    screen = screen_dir(cache, tty)
    looped = stop_loop(screen, args.slot)
    state_path = os.path.join(screen, f'overlay-{args.slot}.json')
    state = read_json(state_path, {})
    if args.clear:
        ids = slot_ids(cache, args.slot, register=False)
        if ids is not None and (state or looped):
            term = Terminal(tty)
            term.write(''.join(delete(i) for i in [*ids[:2], *state.get('loop', {}).get('ids', [])]))
            term.close()
        if os.path.exists(state_path):
            os.remove(state_path)
        print('overlay cleared')
        return
    if not args.template or not os.path.isfile(args.template):
        fail(f'no such overlay template: {args.template}')
    height = args.size if args.height is None else args.height
    if not (16 <= args.size <= 1024 and 16 <= height <= 1024):
        fail('--size and --height must be 16 to 1024')
    with open(args.template) as f:
        template = f.read()
    ids = slot_ids(cache, args.slot)
    end = parse_values(args.set)
    start = {**end, **parse_values(args.from_)}
    animated = [k for k, v in end.items() if isinstance(v, float) and isinstance(start.get(k), float) and start[k] != v]
    count = max(1, min(120, round(args.seconds * args.fps))) if animated else 1
    breath = max(2, min(SLOT_IDS - 2, round(args.period * args.loop_fps))) if args.breathe else 0
    try:
        svgs = [template] if args.raw else []
        for index in range(0 if args.raw else count):
            eased = 1 - (1 - (index + 1) / count) ** 3
            svgs.append(fill_template(template, {**end,
                                                 **{k: start[k] + (end[k] - start[k]) * eased for k in animated}}))
        breaths = [fill_template(template, {**end,
                                            args.breathe: (1 - math.cos(2 * math.pi * i / breath)) / 2})
                   for i in range(breath)]
    except TemplateError as error:
        fail(f'{os.path.basename(args.template)}: {error}')

    margin_x = args.margin if args.margin_x is None else args.margin_x
    geometry = window_size(tty)
    spot = overlay_spot(args.size, geometry, args.corner, args.margin, margin_x, height, args.units)
    term = Terminal(tty)
    previous = state.get('id')
    old_loop = state.get('loop', {}).get('ids', [])
    try:
        interval = args.seconds / count if count > 1 else 0
        start_time = time.monotonic()
        for index, (data, fmt) in enumerate(render_svgs(svgs, args.size, height)):
            image_id = ids[1] if previous == ids[0] else ids[0]
            # The old frame (and a stopped loop's frames) go in the same write the new one lands in.
            drop = ''.join(delete(i) for i in ([previous] if previous is not None else []) + old_loop)
            old_loop = []
            term.write(at_cell(spot[0], spot[1],
                               term.transmit(data, f'a=T,{image_keys(fmt, args.size, height)},{overlay_place_keys(spot, image_id, args.front)}')
                               + drop))
            previous = image_id
            delay = start_time + (index + 1) * interval - time.monotonic()
            if delay > 0 and index < count - 1:
                time.sleep(delay)
        new_state = {'size': args.size, 'height': height, 'corner': args.corner, 'margin': args.margin, 'margin_x': margin_x,
                     'id': previous, 'units': args.units}
        if breath:
            # One breath, sent once (a=t: data only) to ids of its own; a process of its own places them in turn.
            loop_ids = ids[2:2 + breath]
            for frame_id, (data, fmt) in zip(loop_ids, render_svgs(breaths, args.size, height)):
                term.write(term.transmit(data, f'a=t,{image_keys(fmt, args.size, height)},i={frame_id}'))
            new_state['loop'] = {'ids': loop_ids, 'fps': args.loop_fps}
        write_json(state_path, new_state)
    finally:
        term.close()
    if breath:
        child = subprocess.Popen(
            [sys.executable, os.path.abspath(__file__), '--pid', str(args.pid), '--cache', cache, '--tty', tty,
             'loop', '--slot', args.slot],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        with open(os.path.join(screen, f'loop-{args.slot}.pid'), 'w') as f:
            f.write(str(child.pid))
    print(f'overlay {os.path.basename(args.template)}{" (breathing)" if breath else ""}')


def place_command(args, tty, cache):
    """Move drawn overlays: placements only, so it is quick enough to follow a drag."""
    spots = json.loads(args.spots)
    geometry = window_size(tty)
    commands = []
    for slot, place in spots.items():
        path = os.path.join(screen_dir(cache, tty), f'overlay-{slot_name(slot)}.json')
        state = read_json(path)
        if not state or 'id' not in state or place.get('corner') not in ('tl', 'tr', 'bl', 'br'):
            continue
        if state.get('loop'):
            stop_loop(screen_dir(cache, tty), slot)
            state.pop('loop')
        state.update(corner=place['corner'], margin=int(place['y']), margin_x=int(place['x']), units='cells')
        write_json(path, state)
        spot = state_spot(state, geometry)
        commands.append(at_cell(spot[0], spot[1], apc(f'a=p,{overlay_place_keys(spot, state["id"], args.front)}')))
    if commands:
        term = Terminal(tty)
        try:
            term.write(''.join(commands))
        finally:
            term.close()
    print(f'placed {len(commands)}')


def thumb_path(cache, key):
    folder = os.path.join(cache, 'thumbs')
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, f'{hashlib.sha1(key).hexdigest()[:16]}.png')


def thumbnail(image, cache):
    """A cover-cropped small PNG of an image, kept by path and time; None when it cannot be read."""
    width, height = THUMB_SIZE
    try:
        image = os.path.abspath(os.path.expanduser(image))
        out = thumb_path(cache, f'{image}|{os.stat(image).st_mtime_ns}'.encode())
        if not os.path.exists(out):
            tmp = f'{out}.{os.getpid()}.tmp.png'
            done = subprocess.run(
                ['ffmpeg', '-nostdin', '-y', '-loglevel', 'error', '-i', image, '-vf',
                 f'scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}',
                 '-frames:v', '1', tmp], capture_output=True)
            if done.returncode != 0:
                return None
            os.replace(tmp, out)
        return out
    except OSError:
        return None


def render_command(args, cache):
    if not os.path.isfile(args.template):
        fail(f'no such file: {args.template}')
    height = args.size if args.height is None else args.height
    if not (16 <= args.size <= 1024 and 16 <= height <= 1024):
        fail('--size and --height must be 16 to 1024')
    with open(args.template) as f:
        svg = f.read()
    if not args.raw:
        try:
            svg = fill_template(svg, parse_values(args.set))
        except TemplateError as error:
            fail(f'{os.path.basename(args.template)}: {error}')
    out = thumb_path(cache, f'{args.size}x{height}|{svg}'.encode())
    if not os.path.exists(out):
        data, fmt = next(iter(render_svgs([svg], args.size, height)))
        if fmt != 100:
            fail('no PNG renderer for previews: brew install librsvg')
        with open(out, 'wb') as f:
            f.write(data)
    print(out)


def refresh_overlays(term, screen, geometry):
    """Re-place every overlay at its corner (a resize moves it): the image is in the terminal already."""
    done = False
    for path in overlay_states(screen):
        state = read_json(path)
        if not state or 'id' not in state:
            continue
        if state.get('loop'):
            done = True  # its loop re-places it every frame, at the new size too
            continue
        spot = state_spot(state, geometry)
        # Always back under the text: a reload in the middle of arranging must not leave them over it.
        term.write(at_cell(spot[0], spot[1], apc(f'a=p,{overlay_place_keys(spot, state["id"])}')))
        done = True
    return done


# ---------------------------------------------------------------------------
# The background.

def prepare(image, cache, width, height, brightness, blur=0):
    """Scale to cover width x height, crop the centre, blur, dim: raw RGB, cached (the one kind of file kept)."""
    stat = os.stat(image)
    key = hashlib.sha1(f'{image}|{stat.st_mtime_ns}|{width}x{height}|{brightness}|{blur}'.encode()).hexdigest()[:16]
    out = os.path.join(cache, f'img-{key}.rgb')
    if not os.path.exists(out):
        b = f'{brightness:.3f}'
        vf = (f'scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},'
              + (f'gblur=sigma={blur:g},' if blur > 0 else '')
              + f'colorchannelmixer={b}:0:0:0:0:{b}:0:0:0:0:{b}')
        data = run_ffmpeg(['-i', image, '-vf', vf, '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', 'pipe:1'])
        if len(data) != width * height * 3:
            fail(f'ffmpeg made {len(data)} bytes, not a {width}x{height} image')
        tmp = f'{out}.{os.getpid()}.tmp'
        with open(tmp, 'wb') as f:
            f.write(data)
        os.replace(tmp, out)
    return out


def run_ffmpeg(args):
    """Run ffmpeg, its output on stdout; returns it."""
    if shutil.which('ffmpeg') is None:
        fail('ffmpeg not found: install it (brew install ffmpeg)')
    # `-nostdin`: never read the terminal; '-i' paths are absolute, so none is taken for an option.
    done = subprocess.run(['ffmpeg', '-nostdin', '-y', '-loglevel', 'error', *args], capture_output=True)
    if done.returncode != 0:
        message = done.stderr.decode(errors='replace').strip()
        fail(f'ffmpeg failed: {message.splitlines()[-1] if message else done.returncode}')
    return done.stdout


def fade_frames(from_raw, to_raw, width, height, seconds, fps, transition):
    """Blend from_raw into to_raw: raw RGB frames streamed from ffmpeg's stdout as it makes them."""
    count = max(2, round(seconds * fps))
    raw = ['-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{width}x{height}', '-framerate', str(fps)]
    process = subprocess.Popen(
        ['ffmpeg', '-nostdin', '-loglevel', 'error',
         '-stream_loop', '-1', *raw, '-i', from_raw,
         '-stream_loop', '-1', *raw, '-i', to_raw,
         '-filter_complex', f'[0:v][1:v]xfade={xfade_args(transition)}:duration={seconds}:offset=0,format=rgb24',
         '-frames:v', str(count), '-f', 'rawvideo', '-pix_fmt', 'rgb24', 'pipe:1'],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    size = width * height * 3
    try:
        while True:
            frame = read_exactly(process.stdout, size)
            if frame is None:
                break
            yield frame
    finally:
        process.stdout.close()
        process.kill() if process.poll() is None else None
        process.wait()


def read_exactly(stream, size):
    buffer = bytearray()
    while len(buffer) < size:
        chunk = stream.read(size - len(buffer))
        if not chunk:
            return None
        buffer += chunk
    return bytes(buffer)


def xfade_args(transition):
    if transition in CUSTOM:
        return f"transition=custom:expr='{CUSTOM[transition]}'"
    return f'transition={transition}'


def list_images(folder, recursive):
    folder = os.path.abspath(os.path.expanduser(folder))
    if not os.path.isdir(folder):
        fail(f'no such folder: {folder}')
    found = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.'))
        found += [os.path.join(root, f) for f in sorted(files) if f.lower().endswith(IMAGE_EXTENSIONS)]
        if not recursive:
            break
    return found


def adopt_images(root, dest):
    """Copy the images a person added to an earlier version's folder (issue #6) into `dest`, which updates keep.

    An installed mod lives in a folder per version (.../kitty-mod/<version>/); an update makes a new one,
    so images saved into the old `background-images/` (or the mod's own folder) would be left behind.
    Looks only at sibling folders that are this mod (their plugin.json says so), takes only image files
    the mod did not ship (not in this version's `background-images/`), and never overwrites or deletes.
    """
    root = os.path.realpath(root)
    shipped = set(os.listdir(os.path.join(root, 'background-images'))) if os.path.isdir(
        os.path.join(root, 'background-images')) else set()
    parent = os.path.dirname(root)
    copied = []
    for name in sorted(os.listdir(parent)) if os.path.isdir(parent) else []:
        old = os.path.join(parent, name)
        if os.path.realpath(old) == root or os.path.islink(old) or not os.path.isdir(old):
            continue
        try:
            with open(os.path.join(old, '.claude-plugin', 'plugin.json')) as f:
                if json.load(f).get('name') != 'kitty-mod':
                    continue
        except (OSError, ValueError, AttributeError):
            continue
        for folder in (os.path.join(old, 'background-images'), old):
            if not os.path.isdir(folder):
                continue
            for file in sorted(os.listdir(folder)):
                path = os.path.join(folder, file)
                if (file in shipped or not file.lower().endswith(IMAGE_EXTENSIONS) or file.startswith('.')
                        or os.path.islink(path) or not os.path.isfile(path)):
                    continue
                target = os.path.join(dest, file)
                if os.path.exists(target):
                    continue
                os.makedirs(dest, exist_ok=True)
                shutil.copy2(path, target)
                copied.append(target)
    return copied


def prune(cache, keep):
    """Keep the newest prepared images (a few MB each) within CACHE_BYTES and drop the rest, and older versions' files."""
    images = sorted(glob.glob(os.path.join(cache, 'img-*.rgb')), key=os.path.getmtime, reverse=True)
    used = sum(os.path.getsize(path) for path in images if path in keep)
    for path in images:
        if path in keep:
            continue
        used += os.path.getsize(path)
        if used > CACHE_BYTES:
            os.remove(path)
    for pattern in ('fade-*', 'overlay-[0-9]*', 'loop-*'):  # older versions' frame folders
        for folder in glob.glob(os.path.join(cache, pattern)):
            if os.path.isdir(folder):
                shutil.rmtree(folder, ignore_errors=True)
    for path in glob.glob(os.path.join(cache, 'ovl-*.rgba')):  # older versions' overlay frames
        os.remove(path)
    # `overlay-*.json` here is from before each terminal had its own folder.
    for path in (os.path.join(cache, 'overlay.json'), os.path.join(cache, 'gauge.json'),
                 *glob.glob(os.path.join(cache, 'overlay-*.json'))):
        if os.path.exists(path):
            os.remove(path)


LAST_KEYS = ('image', 'brightness', 'blur')


def load_state(cache, screen):
    """This terminal's background; one not drawn on yet gets the last image shown anywhere."""
    state = read_json(os.path.join(screen, 'state.json'))
    if state is None:
        last = read_json(os.path.join(cache, 'state.json'), {})
        state = {k: last[k] for k in LAST_KEYS if k in last}
    return state


def save_state(cache, screen, state):
    write_json(os.path.join(screen, 'state.json'), state)
    write_json(os.path.join(cache, 'state.json'), {k: state[k] for k in LAST_KEYS if k in state})


def main():
    if sys.argv[1:2] == ['transitions']:
        print('\n'.join(TRANSITIONS))
        return
    if sys.argv[1:2] == ['adopt']:
        adopter = argparse.ArgumentParser()
        adopter.add_argument('command')
        adopter.add_argument('root', help="the mod's folder (this version's)")
        adopter.add_argument('dest', help='where the images go: the data folder, which updates keep')
        options = adopter.parse_args()
        print('\n'.join(adopt_images(options.root, options.dest)))
        return

    if sys.argv[1:2] == ['list']:
        lister = argparse.ArgumentParser()
        lister.add_argument('command')
        lister.add_argument('folder')
        lister.add_argument('--recursive', action='store_true')
        options = lister.parse_args()
        print('\n'.join(list_images(options.folder, options.recursive)))
        return

    parser = argparse.ArgumentParser()
    parser.add_argument('--pid', type=int)
    parser.add_argument('--cache', required=True)
    parser.add_argument('--tty', help='the terminal device (default: the one of --pid)')
    sub = parser.add_subparsers(dest='command', required=True)
    show = sub.add_parser('show')
    show.add_argument('image')
    show.add_argument('--brightness', type=float, default=35)
    show.add_argument('--blur', type=float, default=0)
    show.add_argument('--fade', type=float, default=0)
    show.add_argument('--fps', type=float, default=15)
    show.add_argument('--transition', default='fade')
    refresh = sub.add_parser('refresh')
    refresh.add_argument('--overlays-only', dest='overlays_only', action='store_true',
                         help='re-place the overlays, not the background (a project shows its own image next)')
    sub.add_parser('clear')
    sub.add_parser('geometry')
    sub.add_parser('drawn')  # the overlay slots on this terminal, one per line
    place = sub.add_parser('place')
    place.add_argument('spots')
    place.add_argument('--front', action='store_true')
    thumbs = sub.add_parser('thumbs')
    thumbs.add_argument('images', nargs='*')
    render = sub.add_parser('render')
    render.add_argument('template')
    render.add_argument('--set', action='append', default=[], metavar='KEY=VALUE')
    render.add_argument('--raw', action='store_true')
    render.add_argument('--size', type=int, default=150)
    render.add_argument('--height', type=int)
    overlay = sub.add_parser('overlay')
    overlay.add_argument('template', nargs='?')
    overlay.add_argument('--set', action='append', default=[], metavar='KEY=VALUE')
    overlay.add_argument('--from', dest='from_', action='append', default=[], metavar='KEY=VALUE')
    overlay.add_argument('--seconds', type=float, default=0)
    overlay.add_argument('--fps', type=float, default=12)
    overlay.add_argument('--size', type=int, default=150, help='width in px (and height, unless --height)')
    overlay.add_argument('--height', type=int)
    overlay.add_argument('--slot', default='main', type=slot_name)
    overlay.add_argument('--margin', type=int, default=50)
    overlay.add_argument('--margin-x', dest='margin_x', type=int)
    overlay.add_argument('--corner', choices=('tr', 'tl', 'br', 'bl'), default='tr')
    overlay.add_argument('--clear', action='store_true')
    overlay.add_argument('--units', choices=('px', 'cells'), default='px')
    overlay.add_argument('--front', action='store_true')
    overlay.add_argument('--raw', action='store_true')
    overlay.add_argument('--breathe', metavar='KEY')
    overlay.add_argument('--period', type=float, default=2)
    overlay.add_argument('--loop-fps', dest='loop_fps', type=float, default=8)
    loop = sub.add_parser('loop')
    loop.add_argument('--slot', required=True, type=slot_name)
    args = parser.parse_args()

    os.makedirs(args.cache, exist_ok=True)
    if args.command == 'thumbs':
        with ThreadPoolExecutor(max_workers=4) as pool:
            print(json.dumps(list(pool.map(lambda image: thumbnail(image, args.cache), args.images))))
        return
    if args.command == 'render':
        render_command(args, args.cache)
        return
    if args.pid is None:
        fail('--pid is needed')
    tty = args.tty or find_tty(args.pid)
    if args.command == 'geometry':
        print(json.dumps(dict(zip(('cols', 'rows', 'xpixels', 'ypixels'), window_size(tty)))))
        return
    if args.command == 'place':
        place_command(args, tty, args.cache)
        return
    if args.command == 'overlay':
        if args.fps <= 0 or args.loop_fps <= 0 or args.seconds < 0 or args.period <= 0:
            fail('--fps, --loop-fps and --period must be above 0, --seconds 0 or more')
        overlay_command(args, tty, args.cache)
        return
    if args.command == 'loop':
        loop_command(args, tty, args.cache)
        return
    screen = screen_dir(args.cache, tty)
    if args.command == 'drawn':
        for path in overlay_states(screen):
            print(os.path.basename(path)[len('overlay-'):-len('.json')])
        return
    state = load_state(args.cache, screen)
    current_id = state.get('id')

    if args.command == 'clear':
        for pid_file in glob.glob(os.path.join(screen, 'loop-*.pid')):
            stop_loop(screen, os.path.basename(pid_file)[len('loop-'):-len('.pid')])
        ids = list(IDS)
        for path in overlay_states(screen):
            slot_state = read_json(path, {})
            slot = os.path.basename(path)[len('overlay-'):-len('.json')]
            block = slot_ids(args.cache, slot, register=False) or []
            ids += [*block[:2], *slot_state.get('loop', {}).get('ids', [])]
            os.remove(path)
        term = Terminal(tty)
        term.write(''.join(delete(i) for i in dict.fromkeys(ids)))
        term.close()
        # Keep which image it was, so the next session can bring it back.
        save_state(args.cache, screen, {k: state[k] for k in LAST_KEYS if k in state})
        print('cleared')
        return

    if args.command == 'refresh':
        term = Terminal(tty)
        try:
            overlaid = refresh_overlays(term, screen, window_size(tty))
        finally:
            term.close()
        if args.overlays_only or not state.get('image') or not os.path.isfile(state['image']):
            print('refreshed the overlays' if overlaid else 'nothing to refresh')
            return
        image, brightness, blur, fade = state['image'], state['brightness'], state.get('blur', 0), 0
    else:
        image = os.path.abspath(os.path.expanduser(args.image))
        brightness, blur, fade = min(100.0, max(0.0, args.brightness)), min(50.0, max(0.0, args.blur)), args.fade
        if args.transition not in TRANSITIONS:
            fail(f'unknown transition: {args.transition}')
        if args.transition == 'none':
            fade = 0
        fade = min(10.0, max(0.0, fade))
        if not os.path.isfile(image):
            fail(f'no such image: {image}')

    cols, rows, xpixels, ypixels = window_size(tty)
    width = min(xpixels, MAX_WIDTH)
    height = max(1, round(width * ypixels / xpixels))
    to_raw = prepare(image, args.cache, width, height, brightness / 100, blur)

    from_raw = state.get('raw')
    same_size = state.get('size') == [width, height]
    next_id = IDS[1] if current_id == IDS[0] else IDS[0]
    with open(to_raw, 'rb') as f:
        final = f.read()

    term = Terminal(tty)
    try:
        if fade > 0 and from_raw and same_size and os.path.exists(from_raw) and from_raw != to_raw:
            fps = min(30.0, max(1.0, args.fps))
            interval = 1 / fps
            start = time.monotonic()
            previous = current_id
            for index, frame in enumerate(fade_frames(from_raw, to_raw, width, height, fade, fps, args.transition)):
                image_id = IDS[1] if previous == IDS[0] else IDS[0]
                term.write(at_cell(0, 0, term.transmit(frame, background_keys(width, height, cols, rows, image_id))
                                   + (delete(previous) if previous is not None else '')))
                previous = image_id
                delay = start + (index + 1) * interval - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
            next_id = IDS[1] if previous == IDS[0] else IDS[0]
            current_id = previous
        term.write(at_cell(0, 0, term.transmit(final, background_keys(width, height, cols, rows, next_id))
                           + (delete(current_id) if current_id is not None else '')))
    finally:
        term.close()

    prune(args.cache, {to_raw})
    save_state(args.cache, screen, {'image': image, 'raw': to_raw, 'size': [width, height], 'id': next_id,
                            'brightness': brightness, 'blur': blur})
    print(f'showing {image}')


def slot_name(text):
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,31}', text):
        raise argparse.ArgumentTypeError('a slot name is lowercase letters, digits and dashes')
    return text


if __name__ == '__main__':
    main()
