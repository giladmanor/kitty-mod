#!/usr/bin/env python3
"""kitty-mod's renderer: draws a background image under the terminal's text
with the kitty graphics protocol, and cross-fades between images.

Claude Code owns the terminal, so this helper writes to the terminal device of
the Claude Code process (found from its pid) in single, self-contained writes:
save the cursor, move to the top-left cell, place the image under the cells' backgrounds
(Z_INDEX), restore the cursor.

Usage:
  kitty_bg.py --pid PID --cache DIR show IMAGE [--brightness 35] [--blur 0] [--fade 1.5] [--transition fade] [--fps 15]
  kitty_bg.py --pid PID --cache DIR refresh      # re-send the last image shown (a resize, a reload, a new session)
  kitty_bg.py --pid PID --cache DIR clear
  kitty_bg.py transitions                        # the transition names, one per line
  kitty_bg.py list DIR [--recursive]             # the images in DIR, one absolute path per line

Needs ffmpeg. Prints one line: what it did, or the error (exit status 1).
"""

import argparse
import base64
import fcntl
import glob
import hashlib
import json
import os
import shutil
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
Z_INDEX = -1073741825

IDS = (4242, 4243)  # two image ids, swapped on every frame so a new frame lands before the old one goes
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
    args = parser.parse_args()

    os.makedirs(args.cache, exist_ok=True)
    tty = find_tty(args.pid)
    state = load_state(args.cache)
    current_id = state.get('id')

    if args.command == 'clear':
        write_tty(tty, b''.join(f'\x1b_Ga=d,d=I,i={i},q=2\x1b\\'.encode() for i in IDS))
        # Keep which image it was, so the next session can bring it back.
        save_state(args.cache, {k: state[k] for k in ('image', 'brightness', 'blur') if k in state})
        print('cleared')
        return

    if args.command == 'refresh':
        if not state.get('image') or not os.path.isfile(state['image']):
            print('nothing to refresh')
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
