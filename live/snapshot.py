#!/usr/bin/env python3
"""Runs an animation as the runner would, without a terminal, and saves one picture.

  python3 live/snapshot.py ID out.png [--after SECONDS] [--width PX] [--height PX] [--fps N]
"""

import argparse
import os
import struct
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'scripts'))
import live  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('id')
    parser.add_argument('out')
    parser.add_argument('--after', type=float, default=60)
    parser.add_argument('--width', type=int, default=1200)
    parser.add_argument('--height', type=int, default=750)
    parser.add_argument('--fps', type=float, default=25)
    args = parser.parse_args()
    animation = live.animations().get(args.id) or sys.exit(f'no such animation: {args.id}')
    program = live.build(os.path.join(tempfile.gettempdir(), 'kitty-live'), args.id,
                         animation['folder'], animation['sources'])
    width, height = args.width, args.height
    picture = bytearray(width * height * 3)
    painted = bytearray(width * height)
    frames = max(1, round(args.after * args.fps))
    changed = 0
    child = subprocess.Popen([program, '--width', str(width), '--height', str(height)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    started = time.monotonic()
    for frame in range(frames):
        child.stdin.write(f'frame {0 if frame == 0 else 1 / args.fps:.4f}\n'.encode())
        child.stdin.flush()
        tiles = set()
        while True:
            head = child.stdout.read(8)
            if len(head) != 8:
                sys.exit(f'the animation stopped at frame {frame}')
            x, y, w, h = struct.unpack('=4H', head)
            if w == 0:
                break
            if h == 0 or x + w > width or y + h > height:
                sys.exit(f'bad rectangle {x},{y} {w}x{h} at frame {frame}')
            pixels = child.stdout.read(w * h * 3)
            for row in range(h):
                at = (y + row) * width + x
                picture[at * 3:(at + w) * 3] = pixels[row * w * 3:(row + 1) * w * 3]
                if frame == 0:
                    painted[at:at + w] = b'\1' * w
            tiles.update((i, j) for i in range(x // 128, (x + w - 1) // 128 + 1)
                         for j in range(y // 128, (y + h - 1) // 128 + 1))
        if frame:
            changed += len(tiles)
        elif 0 in painted:
            print('warning: the first frame does not cover the whole screen')
    child.stdin.close()
    child.wait(timeout=5)
    with tempfile.NamedTemporaryFile(suffix='.ppm') as ppm:
        ppm.write(f'P6\n{width} {height}\n255\n'.encode() + bytes(picture))
        ppm.flush()
        subprocess.run(['ffmpeg', '-nostdin', '-y', '-loglevel', 'error', '-i', ppm.name, args.out], check=True)
    per_second = changed / max(1, frames - 1) * args.fps
    print(f'{args.out}: {per_second:.0f} tiles of 128 px changed a second '
          f'({time.monotonic() - started:.1f}s to simulate {args.after:g}s)')


if __name__ == '__main__':
    main()
