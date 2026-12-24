"""kitty-mod widget: the repo's changes and last commits. Reads the mod's JSON on stdin, prints an SVG."""
import json
import subprocess
import sys
from xml.sax.saxutils import escape

request = json.load(sys.stdin)


def git(*args):
    done = subprocess.run(['git', '--no-optional-locks', '-C', request['root'], *args],
                          capture_output=True, text=True, errors='replace', timeout=10)
    return done.stdout.splitlines() if done.returncode == 0 else None


def clean(text, length):
    text = ''.join(c for c in text if c.isprintable())
    return escape(text if len(text) <= length else text[:length - 1] + '…')


status = git('status', '--porcelain')
if status is None:
    lines = ['not a git repository']
else:
    untracked = sum(line.startswith('??') for line in status)
    changed = len(status) - untracked
    lines = [f'{changed} changed, {untracked} new' if status else 'clean',
             *(git('log', '-3', '--format=%s') or [])]
rows = ''.join(
    f'<text x="28" y="{66 + i * 62}" font-size="{44 if i == 0 else 30}" font-weight="{700 if i == 0 else 400}">'
    f'{clean(line, 30 if i == 0 else 42)}</text>'
    for i, line in enumerate(lines))
print(f'''<svg xmlns="http://www.w3.org/2000/svg" width="720" height="320" viewBox="0 0 720 320">
  <rect width="720" height="320" rx="24" fill="#000000" fill-opacity="0.35"/>
  <g fill="#ffffff" fill-opacity="0.75" font-family="Helvetica Neue, Helvetica, Arial, sans-serif">{rows}</g>
</svg>''')
