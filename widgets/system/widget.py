"""kitty-mod widget: CPU load, memory and disk space used, as concentric arcs. Reads the mod's JSON on stdin, prints an SVG."""
import json
import math
import os
import re
import shutil
import subprocess
import sys

CENTRE = 240
# The arcs start at the top and run three quarters round at most; the names sit in the quarter left free.
SWEEP = 270
# The colours are 70% transparent, so they do not compete with the text over them.
OPACITY = 0.3


def vm_stat_used(report):
    """Bytes in use by macOS's `vm_stat`, counted as Activity Monitor does (app, wired and compressed), else None."""
    size = re.search(r'page size of (\d+) bytes', report)
    pages = {name: int(count) for name, count in re.findall(r'^"?([^:"\n]+)"?:\s+(\d+)\.', report, re.M)}
    try:
        return int(size.group(1)) * (pages['Anonymous pages'] - pages['Pages purgeable']
                                     + pages['Pages wired down'] + pages['Pages occupied by compressor'])
    except (AttributeError, KeyError):
        return None


def meminfo_share(report):
    """The share of memory in use by Linux's /proc/meminfo, else None."""
    kb = {name: int(value) for name, value in re.findall(r'^(\w+):\s+(\d+)', report, re.M)}
    try:
        return 1 - kb['MemAvailable'] / kb['MemTotal']
    except (KeyError, ZeroDivisionError):
        return None


def memory():
    """The share of memory in use; None where it cannot be told."""
    try:
        if sys.platform == 'darwin':
            done = subprocess.run(['vm_stat'], capture_output=True, text=True, timeout=5)
            used = vm_stat_used(done.stdout)
            return None if used is None else used / (os.sysconf('SC_PHYS_PAGES') * os.sysconf('SC_PAGE_SIZE'))
        with open('/proc/meminfo') as f:
            return meminfo_share(f.read())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def arc(radius, degrees, colour, opacity=1.0):
    """A stroke from 12 o'clock, clockwise."""
    angle = math.radians(degrees)
    x, y = CENTRE + radius * math.sin(angle), CENTRE - radius * math.cos(angle)
    return (f'<path d="M {CENTRE} {CENTRE - radius} A {radius} {radius} 0 {int(degrees > 180)} 1 {x:.1f} {y:.1f}" '
            f'fill="none" stroke="{colour}" stroke-opacity="{opacity}" stroke-width="34" stroke-linecap="round"/>')


def ring(radius, name, share, colour):
    share = None if share is None else max(0.0, min(1.0, share))
    value = '—' if share is None else f'{round(share * 100)}%'
    if share is not None and share >= 0.9:
        colour = '#e8322b'
    return (arc(radius, SWEEP, '#ffffff', 0.08)
            + (arc(radius, max(1.0, SWEEP * share), colour, OPACITY) if share else '')
            + f'<text x="{CENTRE - 30}" y="{CENTRE - radius + 11}" font-size="30" text-anchor="end" '
              f'fill="#ffffff" fill-opacity="0.55">{name} <tspan font-weight="700" fill="{colour}" '
              f'fill-opacity="{OPACITY}">{value}</tspan></text>')


def main():
    request = json.load(sys.stdin)
    load = os.getloadavg()[0] / (os.cpu_count() or 1)
    disk = shutil.disk_usage(request['root'])
    rings = (ring(200, 'CPU', load, '#2f8dff') + ring(154, 'Memory', memory(), '#ff9f1c')
             + ring(108, 'Disk', disk.used / disk.total, '#5ee7ff'))
    print(f'''<svg xmlns="http://www.w3.org/2000/svg" width="480" height="480" viewBox="0 0 480 480">
  <circle cx="240" cy="240" r="236" fill="#000000" fill-opacity="0.4"/>
  <g font-family="Helvetica Neue, Helvetica, Arial, sans-serif">{rings}</g>
</svg>''')


if __name__ == '__main__':
    main()
