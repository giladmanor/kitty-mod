#!/usr/bin/env python3
"""Live wallpapers: the animations in animations/, built on first use and painted by live/runner.c.

  live.py --cache DIR list
  live.py --cache DIR --pid PID [--tty DEV] start ID | stop | redraw | fps N | status
"""

import argparse
import base64
import hashlib
import json
import os
import re
import signal
import subprocess
import time

import kitty_bg

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANIMATIONS = os.path.join(ROOT, 'animations')
DEFAULT_FPS = 25


def animations():
    """The shipped animations only: never one from a project folder, it is a program."""
    found = {}
    for name in sorted(os.listdir(ANIMATIONS)):
        folder = os.path.join(ANIMATIONS, name)
        manifest = kitty_bg.read_json(os.path.join(folder, 'animation.json'))
        if re.fullmatch(r'[a-z0-9-]{1,40}', name) and isinstance(manifest, dict):
            found[name] = {**manifest, 'folder': folder}
    return found


def badge(picture, cache):
    """The thumbnail with a play mark in its corner: this wallpaper moves."""
    with open(picture, 'rb') as f:
        data = f.read()
    width, height = kitty_bg.THUMB_SIZE
    out = kitty_bg.thumb_path(cache, b'live|' + hashlib.sha1(data).digest())
    if not os.path.exists(out):
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">'
               f'<image href="data:image/png;base64,{base64.b64encode(data).decode()}" width="{width}" '
               f'height="{height}" preserveAspectRatio="xMidYMid slice"/>'
               f'<circle cx="{width - 36}" cy="36" r="24" fill="#000" fill-opacity="0.7" stroke="#fff" stroke-width="3"/>'
               f'<path d="M{width - 43} 24 L{width - 22} 36 L{width - 43} 48 Z" fill="#fff"/></svg>')
        done = subprocess.run(['rsvg-convert', '-o', out], input=svg.encode(), capture_output=True)
        if done.returncode != 0:
            return picture
    return out


def build(cache, name, folder, sources):
    """Compiles C sources into the data folder, once for each content of the folder."""
    paths = [os.path.join(folder, os.path.basename(source)) for source in sources]
    digest = hashlib.sha1()
    for path in sorted({*paths, *(os.path.join(folder, f) for f in os.listdir(folder) if f.endswith('.h'))}):
        with open(path, 'rb') as f:
            digest.update(f.read())
    bin_dir = os.path.join(cache, 'live-bin')
    os.makedirs(bin_dir, exist_ok=True)
    out = os.path.join(bin_dir, f'{name}-{digest.hexdigest()[:12]}')
    if not os.path.exists(out):
        tmp = f'{out}.{os.getpid()}.tmp'
        try:
            done = subprocess.run(['cc', '-O2', '-o', tmp, *paths, '-lm'], capture_output=True, text=True)
        except OSError:
            kitty_bg.fail('a live wallpaper needs a C compiler: xcode-select --install')
        if done.returncode != 0:
            kitty_bg.fail(f'could not build {name}: {done.stderr.strip().splitlines()[-1:]}')
        os.replace(tmp, out)
    return out


def running(screen):
    """This terminal's runner, if it is still our process."""
    state = kitty_bg.read_json(os.path.join(screen, 'live.json'))
    if not isinstance(state, dict) or not isinstance(state.get('pid'), int):
        return None
    command = subprocess.run(['ps', '-o', 'command=', '-p', str(state['pid'])], capture_output=True, text=True).stdout
    return state if '/live-bin/kitty-live-' in command else None


def stop(screen):
    state = running(screen)
    if state is None:
        return False
    os.kill(state['pid'], signal.SIGTERM)
    for _ in range(200):
        time.sleep(0.02)
        if running(screen) is None:
            break
    else:
        os.kill(state['pid'], signal.SIGKILL)
    os.remove(os.path.join(screen, 'live.json'))
    return True


def saved_fps(cache):
    value = (kitty_bg.read_json(os.path.join(cache, 'live-fps.json')) or {}).get('fps')
    return value if isinstance(value, (int, float)) and 1 <= value <= 60 else DEFAULT_FPS


def start(cache, screen, tty, pid, name):
    known = animations()
    if name not in known:
        kitty_bg.fail(f'no such animation: {name}')
    animation = known[name]
    runner = build(cache, 'kitty-live', os.path.join(ROOT, 'live'), ['runner.c'])
    program = build(cache, name, animation['folder'], animation['sources'])
    state = running(screen)
    if state is not None and state.get('command') == [runner, program]:
        print(f'already showing {name}')  # a reload of the mod: the picture carries on
        return
    stop(screen)
    control = os.path.join(screen, 'live-control')
    with open(control, 'w') as f:
        f.write(f'fps {saved_fps(cache)}\n')
    with open(os.path.join(screen, 'live.log'), 'w') as log:
        process = subprocess.Popen(
            [runner, '--tty', tty, '--watch', str(pid), '--control', control,
             '--stats', os.path.join(screen, 'live-stats.json'), '--', program],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log, start_new_session=True)
    kitty_bg.write_json(os.path.join(screen, 'live.json'),
                        {'pid': process.pid, 'name': name, 'command': [runner, program]})
    time.sleep(0.3)
    if process.poll() is not None:
        with open(os.path.join(screen, 'live.log')) as log:
            kitty_bg.fail(log.read().strip().splitlines()[-1] if os.path.getsize(log.name) else 'the animation did not start')
    # Take the still picture away: it would hide or fight the moving one.
    term = kitty_bg.Terminal(tty)
    term.write(''.join(kitty_bg.delete(i) for i in kitty_bg.IDS))
    term.close()
    shown = kitty_bg.load_state(cache, screen)
    kitty_bg.save_state(cache, screen, {k: shown[k] for k in kitty_bg.LAST_KEYS if k in shown})
    print(f'showing {name}')


def status(cache, screen):
    state = running(screen)
    if state is None:
        print('no live wallpaper is running')
        return
    stats = kitty_bg.read_json(os.path.join(screen, 'live-stats.json')) or {}
    pids = [state['pid'], stats.get('child')]
    table = subprocess.run(['ps', '-o', 'pid=,%cpu=,rss=', '-p', ','.join(str(p) for p in pids if p)],
                           capture_output=True, text=True).stdout.split('\n')
    load = {int(f[0]): (float(f[1]), int(f[2]) / 1024) for f in (line.split() for line in table) if len(f) == 3}
    said = [f"{state['name']}: {stats.get('achieved', '?')} of {saved_fps(cache):g} fps"]
    for label, pid in zip(('refresh', 'animation'), pids):
        if pid in load:
            said.append(f'{label} {load[pid][0]:.1f}% CPU, {load[pid][1]:.0f} MB')
    if 'tiles' in stats:
        said.append(f"{stats['tiles']:.0f} tiles and {stats['megabytes']:.1f} MB a second to the terminal")
    print('; '.join(said))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cache', required=True)
    parser.add_argument('--pid', type=int)
    parser.add_argument('--tty')
    parser.add_argument('command', choices=('list', 'start', 'stop', 'redraw', 'fps', 'status'))
    parser.add_argument('value', nargs='?')
    args = parser.parse_args()
    os.makedirs(args.cache, exist_ok=True)
    if args.command == 'list':
        items = []
        for name, animation in animations().items():
            picture = os.path.join(animation['folder'], 'thumbnail.png')
            items.append({'id': name, 'title': str(animation.get('title', name)),
                          'description': str(animation.get('description', '')),
                          'thumb': badge(picture, args.cache) if os.path.isfile(picture) else None})
        print(json.dumps(items))
        return
    if args.pid is None:
        kitty_bg.fail('--pid is needed')
    tty = args.tty or kitty_bg.find_tty(args.pid)
    screen = kitty_bg.screen_dir(args.cache, tty)
    os.makedirs(screen, exist_ok=True)
    if args.command == 'start':
        start(args.cache, screen, tty, args.pid, args.value)
    elif args.command == 'stop':
        print('stopped' if stop(screen) else 'no live wallpaper is running')
    elif args.command == 'status':
        status(args.cache, screen)
    elif args.command == 'redraw':
        state = running(screen)
        if state is not None:
            os.kill(state['pid'], signal.SIGUSR1)
        print('redrawn' if state else 'no live wallpaper is running')
    else:
        try:
            fps = float(args.value)
        except (TypeError, ValueError):
            fps = 0
        if not 1 <= fps <= 60:
            kitty_bg.fail('the refresh rate is 1 to 60 fps')
        kitty_bg.write_json(os.path.join(args.cache, 'live-fps.json'), {'fps': fps})
        state = running(screen)
        if state is not None:
            with open(os.path.join(screen, 'live-control'), 'w') as f:
                f.write(f'fps {fps:g}\n')
            os.kill(state['pid'], signal.SIGHUP)
        print(f'refresh rate {fps:g} fps')


if __name__ == '__main__':
    main()
