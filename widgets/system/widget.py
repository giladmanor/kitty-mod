"""kitty-mod widget: CPU load and disk space used. Reads the mod's JSON on stdin, prints an SVG."""
import json
import os
import shutil
import sys

request = json.load(sys.stdin)
load = os.getloadavg()[0] / (os.cpu_count() or 1)
disk = shutil.disk_usage(request['root'])


def bar(y, name, share):
    share = max(0.0, min(1.0, share))
    colour = '#5fb846' if share < 0.7 else '#f7911b' if share < 0.9 else '#e8322b'
    return (f'<text x="28" y="{y}" font-size="34">{name}</text>'
            f'<text x="492" y="{y}" font-size="34" text-anchor="end">{round(share * 100)}%</text>'
            f'<rect x="28" y="{y + 18}" width="464" height="18" rx="9" fill="#ffffff" fill-opacity="0.2"/>'
            f'<rect x="28" y="{y + 18}" width="{max(18, round(464 * share))}" height="18" rx="9" fill="{colour}"/>')


print(f'''<svg xmlns="http://www.w3.org/2000/svg" width="520" height="240" viewBox="0 0 520 240">
  <rect width="520" height="240" rx="24" fill="#000000" fill-opacity="0.35"/>
  <g fill="#ffffff" fill-opacity="0.75" font-family="Helvetica Neue, Helvetica, Arial, sans-serif">
    {bar(64, 'CPU', load)}{bar(164, 'Disk', disk.used / disk.total)}
  </g>
</svg>''')
