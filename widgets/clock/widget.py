"""kitty-mod widget: the time and date. Reads the mod's JSON on stdin, prints an SVG."""
import json
import os
import sys
import time

request = json.load(sys.stdin)
saved = os.path.join(request['state_dir'], 'clock.json')
try:
    with open(saved) as f:
        twelve = json.load(f)['twelve']
except (OSError, ValueError, KeyError):
    twelve = False
if request.get('action') == 'hours':
    twelve = not twelve
    os.makedirs(request['state_dir'], exist_ok=True)
    with open(saved, 'w') as f:
        json.dump({'twelve': twelve}, f)

now = time.localtime()
clock = time.strftime('%I:%M %p' if twelve else '%H:%M', now).lstrip('0' if twelve else '')
day = time.strftime('%A %d %B', now)
print(f'''<svg xmlns="http://www.w3.org/2000/svg" width="560" height="220" viewBox="0 0 560 220">
  <g fill="#ffffff" fill-opacity="0.6" font-family="Helvetica Neue, Helvetica, Arial, sans-serif" text-anchor="middle">
    <text x="280" y="128" font-size="{96 if twelve else 120}" font-weight="200">{clock}</text>
    <text x="280" y="190" font-size="34" font-weight="500">{day}</text>
  </g>
</svg>''')
