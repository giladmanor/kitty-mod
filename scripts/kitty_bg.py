#!/usr/bin/env python3
"""kitty-mod's renderer: draws a background image under the terminal's text
with the kitty graphics protocol, and cross-fades between images.

Claude Code owns the terminal, so this helper writes to the terminal device of
the Claude Code process (found from its pid) in single, self-contained writes:
save the cursor, move to the top-left cell, place the image under the cells' backgrounds
(Z_INDEX), restore the cursor.

Usage:
  kitty_bg.py --pid PID --cache DIR show IMAGE [--brightness 35] [--blur 0] [--fade 1.5] [--transition fade] [--fps 15]
  kitty_bg.py --pid PID --cache DIR refresh      # re-send the last image (and overlay) shown (a resize, a reload, a new session)
  kitty_bg.py --pid PID --cache DIR clear
  kitty_bg.py --pid PID --cache DIR overlay TEMPLATE.svg [--set k=v ...] [--from k=v ...] [--seconds 1.5]
              [--slot NAME] [--size 150] [--margin 50] [--margin-x 50] [--corner tr]
              [--breathe KEY [--period 2] [--loop-fps 8]]
                                                 # an SVG template over the background, under the text;
                                                 # --breathe keeps it playing, KEY going 0 -> 1 -> 0 each period
  kitty_bg.py --pid PID --cache DIR overlay --slot NAME --clear
  kitty_bg.py transitions                        # the transition names, one per line
  kitty_bg.py list DIR [--recursive]             # the images in DIR, one absolute path per line

Overlay templates are SVG with double-brace Python expressions over the --set values
(numbers or text; numbers in both --from and --set are animated). Needs ffmpeg
built with librsvg for overlays. Prints one line: what it did, or the error (exit status 1).
"""

import argparse
import base64
import fcntl
import glob
import hashlib
import json
import math
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import termios
import time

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

IDS = (4242, 4243)  # two image ids, swapped on every frame so a new frame lands before the old one goes
OVERLAY_IDS = (4250, 4251)  # the first slot's pair; later slots get their own pairs


def overlay_ids(cache, slot):
    """Two image ids per overlay slot, kept in slots.json so each slot keeps its pair."""
    path = os.path.join(cache, 'slots.json')
    try:
        with open(path) as f:
            slots = json.load(f)
    except (OSError, ValueError):
        slots = []
    if slot not in slots:
        slots.append(slot)
        with open(path, 'w') as f:
            json.dump(slots, f)
    base = OVERLAY_IDS[0] + 2 * slots.index(slot)
    return (base, base + 1)


def overlay_states(cache):
    return sorted(glob.glob(os.path.join(cache, 'overlay-*.json')))
MAX_WIDTH = 1920
CACHE_BYTES = 48 * 1024 * 1024  # prepared images kept, newest first (the shown one always stays)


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
    return cols, rows, xpixels, ypixels


def write_tty(tty, data):
    fd = os.open(tty, os.O_WRONLY | os.O_NOCTTY)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
    finally:
        os.close(fd)


def place(raw_path, width, height, cols, rows, image_id, delete_id=None):
    """One write: place a raw RGB file at the top-left cell, under the text; drop the old image."""
    payload = base64.b64encode(raw_path.encode()).decode()
    seq = '\x1b7\x1b[1;1H'
    seq += f'\x1b_Ga=T,f=24,t=f,s={width},v={height},i={image_id},p=1,c={cols},r={rows},C=1,z={Z_INDEX},q=2;{payload}\x1b\\'
    if delete_id is not None:
        seq += f'\x1b_Ga=d,d=I,i={delete_id},q=2\x1b\\'
    seq += '\x1b8'
    return seq.encode()


def place_overlay(raw_path, size, cols, rows, xpixels, ypixels, corner, margin, margin_x, image_id, delete_id=None):
    """One write: place a square RGBA file in a corner, `margin_x` pixels from its side, `margin` from top/bottom."""
    cell_w, cell_h = max(1, xpixels // cols), max(1, ypixels // rows)
    x = margin_x if 'l' in corner else xpixels - margin_x - size
    y = margin if 't' in corner else ypixels - margin - size
    x, y = max(0, x), max(0, y)
    col, row = min(cols - 1, x // cell_w), min(rows - 1, y // cell_h)
    payload = base64.b64encode(raw_path.encode()).decode()
    seq = f'\x1b7\x1b[{row + 1};{col + 1}H'
    seq += (f'\x1b_Ga=T,f=32,t=f,s={size},v={size},i={image_id},p=1,X={x - col * cell_w},Y={y - row * cell_h},'
            f'C=1,z={OVERLAY_Z},q=2;{payload}\x1b\\')
    if delete_id is not None:
        seq += f'\x1b_Ga=d,d=I,i={delete_id},q=2\x1b\\'
    seq += '\x1b8'
    return seq.encode()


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
    t = min(1.0, max(0.0, float(t)))
    pa = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    pb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return '#' + ''.join(f'{round(x + (y - x) * t):02x}' for x, y in zip(pa, pb))


TEMPLATE_NAMES = {'mix': mix, 'sin': math.sin, 'cos': math.cos, 'rad': math.radians, 'min': min, 'max': max,
                  'round': round, 'abs': abs, 'int': int, 'str': str}


def fill_template(template, values):
    """Replace each double-brace expression with its value (numbers rounded, text escaped)."""
    def value(match):
        result = eval(match.group(1), {'__builtins__': {}, **TEMPLATE_NAMES}, dict(values))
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
        try:
            values[key] = float(text)
        except ValueError:
            values[key] = text
    return values


def svg_decoder_check():
    if shutil.which('ffmpeg') is None:
        fail('ffmpeg not found: install it (brew install ffmpeg)')
    decoders = subprocess.run(['ffmpeg', '-hide_banner', '-decoders'], capture_output=True, text=True).stdout
    if not re.search(r'\slibrsvg\s', decoders):
        fail('ffmpeg has no SVG decoder: install one built with librsvg '
             '(brew install homebrew-ffmpeg/ffmpeg/ffmpeg --with-librsvg)')


def render_overlay(cache, template_path, start, end, seconds, fps, size):
    """Render the template at `size` px: one RGBA file per frame, easing numbers from `start` to `end`."""
    animated = [k for k, v in end.items() if isinstance(v, float) and isinstance(start.get(k), float) and start[k] != v]
    count = max(1, round(seconds * fps)) if animated else 1
    frames = []
    for index in range(count):
        eased = 1 - (1 - (index + 1) / count) ** 3
        frames.append({**end, **{k: start[k] + (end[k] - start[k]) * eased for k in animated}})
    return render_frames(os.path.join(cache, f'overlay-{os.getpid()}'), template_path, frames, fps, size)


def render_frames(folder, template_path, frames, fps, size):
    """Render one RGBA file per set of values into `folder` (made afresh), in order."""
    with open(template_path) as f:
        template = f.read()
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder)
    for index, values in enumerate(frames):
        with open(os.path.join(folder, f's{index:04d}.svg'), 'w') as f:
            f.write(fill_template(template, values))
    run_ffmpeg([
        '-width', str(size), '-height', str(size), '-keep_ar', '0',
        '-framerate', str(fps), '-i', os.path.join(folder, 's%04d.svg'),
        # librsvg hands over premultiplied alpha; the terminal expects it straight.
        '-vf', 'format=gbrap,unpremultiply=inplace=1,format=rgba',
        '-f', 'image2', '-c:v', 'rawvideo', '-pix_fmt', 'rgba', os.path.join(folder, 'f%04d.rgba'),
    ])
    return folder, sorted(glob.glob(os.path.join(folder, 'f*.rgba')))


def stop_loop(cache, slot):
    """Stop a slot's breathing loop, if one runs."""
    path = os.path.join(cache, f'loop-{slot}.pid')
    try:
        with open(path) as f:
            os.kill(int(f.read().strip()), signal.SIGTERM)
    except (OSError, ValueError):
        pass
    if os.path.exists(path):
        os.remove(path)


def loop_command(args, tty, cache):
    """Play a slot's loop frames over and over, until stopped or Claude Code is gone."""
    with open(os.path.join(cache, f'overlay-{args.slot}.json')) as f:
        state = json.load(f)
    loop = state['loop']
    frames = sorted(glob.glob(os.path.join(loop['dir'], 'f*.rgba')))
    ids = state['ids']
    previous = state.get('id')
    interval = 1 / loop['fps']
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    next_time = time.monotonic()
    while frames:
        for frame in frames:
            try:
                os.kill(args.pid, 0)
                cols, rows, xpixels, ypixels = window_size(tty)
                image_id = ids[1] if previous == ids[0] else ids[0]
                write_tty(tty, place_overlay(frame, state['size'], cols, rows, xpixels, ypixels, state['corner'],
                                             state['margin'], state['margin_x'], image_id, previous))
            except OSError:
                return
            previous = image_id
            next_time += interval
            time.sleep(max(0.0, next_time - time.monotonic()))


def overlay_command(args, tty, cache):
    stop_loop(cache, args.slot)
    state_path = os.path.join(cache, f'overlay-{args.slot}.json')
    try:
        with open(state_path) as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    current_id = state.get('id')
    if args.clear:
        ids = state.get('ids', [])  # a slot never drawn has nothing to clear
        write_tty(tty, b''.join(f'\x1b_Ga=d,d=I,i={i},q=2\x1b\\'.encode() for i in ids))
        if os.path.exists(state_path):
            os.remove(state_path)
        print('overlay cleared')
        return
    if not args.template or not os.path.isfile(args.template):
        fail(f'no such overlay template: {args.template}')
    svg_decoder_check()
    ids = overlay_ids(cache, args.slot)
    end = parse_values(args.set)
    start = {**end, **parse_values(args.from_)}
    folder, frames = render_overlay(cache, args.template, start, end, args.seconds, args.fps, args.size)
    if not frames:
        fail('the overlay rendered no frames')
    # Keep the last frame for `refresh`, named by its content.
    with open(frames[-1], 'rb') as f:
        final = f.read()
    raw = os.path.join(cache, f'ovl-{hashlib.sha1(final).hexdigest()[:16]}.rgba')
    if not os.path.exists(raw):
        os.replace(frames[-1], raw)
    frames[-1] = raw
    cols, rows, xpixels, ypixels = window_size(tty)
    margin_x = args.margin if args.margin_x is None else args.margin_x
    interval = args.seconds / len(frames) if len(frames) > 1 else 0
    start_time = time.monotonic()
    previous = current_id
    for index, frame in enumerate(frames):
        image_id = ids[1] if previous == ids[0] else ids[0]
        write_tty(tty, place_overlay(frame, args.size, cols, rows, xpixels, ypixels, args.corner, args.margin,
                                     margin_x, image_id, previous))
        previous = image_id
        delay = start_time + (index + 1) * interval - time.monotonic()
        if delay > 0 and index < len(frames) - 1:
            time.sleep(delay)
    time.sleep(0.3)
    shutil.rmtree(folder, ignore_errors=True)
    in_use = {raw} | {json.load(open(p)).get('raw') for p in overlay_states(cache)}
    for old in sorted(glob.glob(os.path.join(cache, 'ovl-*.rgba')), key=os.path.getmtime, reverse=True)[12:]:
        if old not in in_use:
            os.remove(old)
    with open(state_path, 'w') as f:
        json.dump({'raw': raw, 'size': args.size, 'corner': args.corner, 'margin': args.margin,
                   'margin_x': margin_x, 'id': previous, 'ids': list(ids)}, f)
    if args.breathe:
        # One breath, KEY easing 0 -> 1 -> 0, rendered once and played by a process of its own.
        count = max(2, round(args.period * args.loop_fps))
        breaths = [{**end, args.breathe: (1 - math.cos(2 * math.pi * i / count)) / 2} for i in range(count)]
        loop_dir = os.path.join(cache, f'loop-{args.slot}')
        render_frames(loop_dir, args.template, breaths, args.loop_fps, args.size)
        for svg in glob.glob(os.path.join(loop_dir, '*.svg')):
            os.remove(svg)
        with open(state_path) as f:
            state = json.load(f)
        state['loop'] = {'dir': loop_dir, 'fps': args.loop_fps}
        with open(state_path, 'w') as f:
            json.dump(state, f)
        child = subprocess.Popen(
            [sys.executable, os.path.abspath(__file__), '--pid', str(args.pid), '--cache', cache, 'loop', '--slot', args.slot],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        with open(os.path.join(cache, f'loop-{args.slot}.pid'), 'w') as f:
            f.write(str(child.pid))
    print(f'overlay {os.path.basename(args.template)}{" (breathing)" if args.breathe else ""}')


def refresh_overlay(tty, cache):
    """Re-place every overlay slot's last frame (a resize moves the corner)."""
    done = False
    cols, rows, xpixels, ypixels = window_size(tty)
    for path in overlay_states(cache):
        try:
            with open(path) as f:
                state = json.load(f)
        except (OSError, ValueError):
            continue
        if not os.path.exists(state.get('raw', '')) or 'ids' not in state:
            continue
        ids = state['ids']
        image_id = ids[1] if state.get('id') == ids[0] else ids[0]
        write_tty(tty, place_overlay(state['raw'], state['size'], cols, rows, xpixels, ypixels, state['corner'],
                                     state['margin'], state.get('margin_x', state['margin']), image_id, state.get('id')))
        state['id'] = image_id
        with open(path, 'w') as f:
            json.dump(state, f)
        done = True
    return done


def prepare(image, cache, width, height, brightness, blur=0):
    """Scale to cover width x height, crop the centre, blur, dim: a raw RGB file, cached."""
    stat = os.stat(image)
    key = hashlib.sha1(f'{image}|{stat.st_mtime_ns}|{width}x{height}|{brightness}|{blur}'.encode()).hexdigest()[:16]
    out = os.path.join(cache, f'img-{key}.rgb')
    if not os.path.exists(out):
        b = f'{brightness:.3f}'
        vf = (f'scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},'
              + (f'gblur=sigma={blur:g},' if blur > 0 else '')
              + f'colorchannelmixer={b}:0:0:0:0:{b}:0:0:0:0:{b}')
        tmp = out + '.tmp'
        run_ffmpeg(['-i', image, '-vf', vf, '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', tmp])
        os.replace(tmp, out)
    return out


def run_ffmpeg(args):
    if shutil.which('ffmpeg') is None:
        fail('ffmpeg not found: install it (brew install ffmpeg)')
    done = subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', *args], capture_output=True, text=True)
    if done.returncode != 0:
        fail(f'ffmpeg failed: {done.stderr.strip().splitlines()[-1] if done.stderr.strip() else done.returncode}')


def fade_frames(cache, from_raw, to_raw, width, height, seconds, fps, transition):
    """Blend from_raw into to_raw: one raw RGB file per frame, oldest first."""
    folder = os.path.join(cache, f'fade-{os.getpid()}')
    os.makedirs(folder, exist_ok=True)
    count = max(2, round(seconds * fps))
    raw = ['-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{width}x{height}', '-framerate', str(fps)]
    run_ffmpeg([
        '-stream_loop', '-1', *raw, '-i', from_raw,
        '-stream_loop', '-1', *raw, '-i', to_raw,
        '-filter_complex', f'[0:v][1:v]xfade={xfade_args(transition)}:duration={seconds}:offset=0,format=rgb24',
        '-frames:v', str(count), '-f', 'image2', '-c:v', 'rawvideo', '-pix_fmt', 'rgb24',
        os.path.join(folder, 'f%04d.rgb'),
    ])
    return folder, sorted(glob.glob(os.path.join(folder, 'f*.rgb')))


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


def prune(cache, keep):
    """Keep the newest prepared images (a few MB each) within CACHE_BYTES and drop the rest."""
    images = sorted(glob.glob(os.path.join(cache, 'img-*.rgb')), key=os.path.getmtime, reverse=True)
    used = sum(os.path.getsize(path) for path in images if path in keep)
    for path in images:
        if path in keep:
            continue
        used += os.path.getsize(path)
        if used > CACHE_BYTES:
            os.remove(path)
    for folder in glob.glob(os.path.join(cache, 'fade-*')):
        if time.time() - os.path.getmtime(folder) > 60:
            shutil.rmtree(folder, ignore_errors=True)


def load_state(cache):
    try:
        with open(os.path.join(cache, 'state.json')) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(cache, state):
    with open(os.path.join(cache, 'state.json'), 'w') as f:
        json.dump(state, f)


def main():
    if sys.argv[1:2] == ['transitions']:
        print('\n'.join(TRANSITIONS))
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
    parser.add_argument('--pid', required=True, type=int)
    parser.add_argument('--cache', required=True)
    sub = parser.add_subparsers(dest='command', required=True)
    show = sub.add_parser('show')
    show.add_argument('image')
    show.add_argument('--brightness', type=float, default=35)
    show.add_argument('--blur', type=float, default=0)
    show.add_argument('--fade', type=float, default=0)
    show.add_argument('--fps', type=float, default=15)
    show.add_argument('--transition', default='fade')
    sub.add_parser('refresh')
    sub.add_parser('clear')
    overlay = sub.add_parser('overlay')
    overlay.add_argument('template', nargs='?')
    overlay.add_argument('--set', action='append', default=[], metavar='KEY=VALUE')
    overlay.add_argument('--from', dest='from_', action='append', default=[], metavar='KEY=VALUE')
    overlay.add_argument('--seconds', type=float, default=0)
    overlay.add_argument('--fps', type=float, default=12)
    overlay.add_argument('--size', type=int, default=150)
    overlay.add_argument('--slot', default='main')
    overlay.add_argument('--margin', type=int, default=50)
    overlay.add_argument('--margin-x', dest='margin_x', type=int)
    overlay.add_argument('--corner', choices=('tr', 'tl', 'br', 'bl'), default='tr')
    overlay.add_argument('--clear', action='store_true')
    overlay.add_argument('--breathe', metavar='KEY')
    overlay.add_argument('--period', type=float, default=2)
    overlay.add_argument('--loop-fps', dest='loop_fps', type=float, default=8)
    loop = sub.add_parser('loop')
    loop.add_argument('--slot', required=True)
    args = parser.parse_args()

    os.makedirs(args.cache, exist_ok=True)
    tty = find_tty(args.pid)
    if args.command == 'overlay':
        overlay_command(args, tty, args.cache)
        return
    if args.command == 'loop':
        loop_command(args, tty, args.cache)
        return
    state = load_state(args.cache)
    current_id = state.get('id')

    if args.command == 'clear':
        ids = [*IDS, *OVERLAY_IDS]
        for pid_file in glob.glob(os.path.join(args.cache, 'loop-*.pid')):
            stop_loop(args.cache, os.path.basename(pid_file)[len('loop-'):-len('.pid')])
        for path in overlay_states(args.cache):
            try:
                with open(path) as f:
                    ids += json.load(f).get('ids', [])
            except (OSError, ValueError):
                pass
            os.remove(path)
        write_tty(tty, b''.join(f'\x1b_Ga=d,d=I,i={i},q=2\x1b\\'.encode() for i in dict.fromkeys(ids)))
        # Keep which image it was, so the next session can bring it back.
        save_state(args.cache, {k: state[k] for k in ('image', 'brightness', 'blur') if k in state})
        print('cleared')
        return

    if args.command == 'refresh':
        overlaid = refresh_overlay(tty, args.cache)
        if not state.get('image') or not os.path.isfile(state['image']):
            print('refreshed the overlay' if overlaid else 'nothing to refresh')
            return
        image, brightness, blur, fade = state['image'], state['brightness'], state.get('blur', 0), 0
    else:
        image = os.path.abspath(os.path.expanduser(args.image))
        brightness, blur, fade = args.brightness, max(0, args.blur), args.fade
        if args.transition not in TRANSITIONS:
            fail(f'unknown transition: {args.transition}')
        if args.transition == 'none':
            fade = 0
        if not os.path.isfile(image):
            fail(f'no such image: {image}')

    cols, rows, xpixels, ypixels = window_size(tty)
    width = min(xpixels, MAX_WIDTH)
    height = max(1, round(width * ypixels / xpixels))
    to_raw = prepare(image, args.cache, width, height, brightness / 100, blur)

    from_raw = state.get('raw')
    same_size = state.get('size') == [width, height]
    next_id = IDS[1] if current_id == IDS[0] else IDS[0]

    if fade > 0 and from_raw and same_size and os.path.exists(from_raw) and from_raw != to_raw:
        folder, frames = fade_frames(args.cache, from_raw, to_raw, width, height, fade, args.fps, args.transition)
        interval = fade / len(frames)
        start = time.monotonic()
        previous = current_id
        for index, frame in enumerate(frames):
            image_id = IDS[index % 2] if previous != IDS[index % 2] else IDS[(index + 1) % 2]
            write_tty(tty, place(frame, width, height, cols, rows, image_id, previous))
            previous = image_id
            delay = start + (index + 1) * interval - time.monotonic()
            if delay > 0:
                time.sleep(delay)
        # The terminal reads each file as it parses the command: give it a moment, then clean up.
        next_id = IDS[1] if previous == IDS[0] else IDS[0]
        write_tty(tty, place(to_raw, width, height, cols, rows, next_id, previous))
        time.sleep(0.3)
        shutil.rmtree(folder, ignore_errors=True)
    else:
        write_tty(tty, place(to_raw, width, height, cols, rows, next_id, current_id))

    prune(args.cache, {to_raw})
    save_state(args.cache, {'image': image, 'raw': to_raw, 'size': [width, height], 'id': next_id, 'brightness': brightness, 'blur': blur})
    print(f'showing {image}')


if __name__ == '__main__':
    main()
