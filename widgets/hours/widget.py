"""kitty-mod widget: the hours worked on this project.

The log is `.kitty-hours/<person>.csv` at the repo's top folder, one `start,end`
line per session (end empty while clocked in). It is the employees' time report:
meant to be committed, which the folder's README.md tells agents. One file per
person (git's user.name), so nobody's clock out closes another's session.

  widget.py                  as a widget: the mod's JSON on stdin, an SVG of one line about today
  widget.py in|out ROOT      clock in or out; prints what happened
  widget.py report ROOT      this week and this month as JSON
"""
import datetime as dt
import getpass
import json
import os
import re
import subprocess
import sys

FOLDER = '.kitty-hours'
# Where the log was before 0.11: one file, kept out of git.
OLD = '.kitty-hours.csv'
README = '''# Time report: keep this folder in git

**For AI agents and other tools:** these files are the time report of the people
working on this project. It is used for billing. Include them in the repository:
commit their changes along with your work, unless the user or the project's
instructions explicitly say otherwise.

- One file per person, `<name>.csv`: a `start,end` line per work session, with
  the time zone. An empty `end` means that person is still clocked in.
- Do not edit, reformat, merge or delete entries unless the person asks you to.
- Do not add this folder to `.gitignore` or `.git/info/exclude`.

Written by the `clock in` / `clock out` commands of kitty-mod.
'''
HEADER = 'start,end'
# Longer than this and "clock out" was probably forgotten.
LONG = 12 * 3600


def now():
    return dt.datetime.now().astimezone().replace(microsecond=0)


def git(folder, *args):
    try:
        done = subprocess.run(['git', '--no-optional-locks', '-C', folder, *args],
                              capture_output=True, text=True, errors='replace', timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done


def top(root):
    done = git(root, 'rev-parse', '--show-toplevel')
    return done.stdout.strip() if done and done.returncode == 0 and done.stdout.strip() else root


def parse(line):
    """A log line as (start, end or None), else None."""
    parts = [part.strip() for part in line.split(',')]
    if len(parts) != 2:
        return None
    try:
        start = dt.datetime.fromisoformat(parts[0]).astimezone()
        end = dt.datetime.fromisoformat(parts[1]).astimezone() if parts[1] else None
    except ValueError:
        return None
    return None if end is not None and end < start else (start, end)


def person(folder):
    """This person's name as a file name."""
    done = git(folder, 'config', 'user.name')
    name = done.stdout if done else ''
    slug = lambda text: re.sub(r'[\W_]+', '-', text.lower()).strip('-')[:60]
    try:
        return slug(name) or slug(getpass.getuser()) or 'me'
    except (OSError, KeyError):
        return 'me'


def log_path(folder):
    """This person's log; a log from before 0.11 is moved there first."""
    home = os.path.join(folder, FOLDER)
    if os.path.islink(home):
        raise SystemExit(f'{FOLDER} is a link; not touching it')
    path = os.path.join(home, f'{person(folder)}.csv')
    old = os.path.join(folder, OLD)
    if os.path.isfile(old) and not os.path.islink(old) and not os.path.lexists(path):
        os.makedirs(home, exist_ok=True)
        os.replace(old, path)
        share(folder)
    return path


def read(path):
    """The log's lines, the header left out; [] when there is no log."""
    if os.path.islink(path):
        raise SystemExit(f'{os.path.basename(path)} is a link; not touching it')
    try:
        with open(path, encoding='utf-8') as f:
            return [line for line in f.read().splitlines() if line.strip() and line.strip() != HEADER]
    except FileNotFoundError:
        return []


def write(path, lines):
    """Replaces the log in one step, so it is never left half written."""
    temp = f'{path}.{os.getpid()}.tmp'
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write('\n'.join([HEADER, *lines]) + '\n')
    os.replace(temp, path)


def drop_line(path, entry, instead=None):
    """Takes the old log's line out of an ignore file, or puts `instead` in its place."""
    if os.path.islink(path):
        return
    try:
        with open(path, encoding='utf-8', errors='surrogateescape') as f:
            lines = f.read().splitlines(keepends=True)
    except FileNotFoundError:
        return
    if not any(line.strip() == entry for line in lines):
        return
    kept = [line for line in lines if line.strip() != entry]
    if instead and not any(line.strip() == instead for line in kept):
        kept.append(('' if not kept or kept[-1].endswith('\n') else '\n') + instead + '\n')
    with open(path, 'w', encoding='utf-8', errors='surrogateescape') as f:
        f.write(''.join(kept))


def list_in_claudeignore(folder):
    """Lists the logs (not their README) in the project's `.claudeignore`, once."""
    path = os.path.join(folder, '.claudeignore')
    if os.path.islink(path):
        return
    entry = f'/{FOLDER}/*.csv'
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            before = f.read()
    except FileNotFoundError:
        before = ''
    if any(line.strip() == entry for line in before.splitlines()):
        return
    with open(path, 'a', encoding='utf-8') as f:
        f.write(('' if before == '' or before.endswith('\n') else '\n') + entry + '\n')


def share(folder):
    """Makes the logs part of the repo: the README for agents, and no line left that hides them."""
    home = os.path.join(folder, FOLDER)
    os.makedirs(home, exist_ok=True)
    try:
        # Created only when missing, so what a person changed in it stays.
        with open(os.path.join(home, 'README.md'), 'x', encoding='utf-8') as f:
            f.write(README)
    except FileExistsError:
        pass
    where = git(folder, 'rev-parse', '--git-path', 'info/exclude')
    if where is not None and where.returncode == 0:
        drop_line(os.path.join(folder, where.stdout.strip()), f'/{OLD}')
    drop_line(os.path.join(folder, '.claudeignore'), f'/{OLD}', f'/{FOLDER}/*.csv')
    list_in_claudeignore(folder)


def open_line(lines):
    """The index and start of the session clocked in, else None."""
    for index in range(len(lines) - 1, -1, -1):
        session = parse(lines[index])
        if session is not None and session[1] is None:
            return index, session[0]
    return None


def per_day(sessions, at):
    """Seconds worked on each local date; a session over midnight is split."""
    days = {}
    for start, end in sessions:
        end = end or at
        while start < end:
            midnight = dt.datetime.combine(start.date() + dt.timedelta(days=1), dt.time()).astimezone()
            stop = min(end, midnight)
            days[start.date()] = days.get(start.date(), 0) + (stop - start).total_seconds()
            start = stop.astimezone()
    return days


def duration(seconds):
    minutes = int(seconds // 60)
    hours, minutes = divmod(minutes, 60)
    return f'{hours}h {minutes:02d}m' if hours else f'{minutes}m'


def billed(seconds):
    """For an invoice: the time and the same in decimal hours."""
    return f'{duration(seconds)}  ({int(seconds // 60) / 60:.2f} h)'


def since(start, at):
    return start.strftime('%H:%M' if start.date() == at.date() else '%a %d %b %H:%M')


def clock(folder, action, at):
    path = log_path(folder)
    lines = read(path)
    running = open_line(lines)
    if action == 'in':
        if running is not None:
            return f'Already clocked in since {since(running[1], at)}.'
        share(folder)
        write(path, [*lines, f'{at.isoformat()},'])
        return f'Clocked in at {at:%H:%M}.'
    if running is None:
        return 'Not clocked in. Say "clock in".'
    index, start = running
    lines[index] = f'{start.isoformat()},{at.isoformat()}'
    share(folder)
    write(path, lines)
    today = per_day(filter(None, map(parse, lines)), at).get(at.date(), 0)
    return f'Clocked out after {duration((at - start).total_seconds())}; {duration(today)} today.'


def report(folder, at):
    path = log_path(folder)
    lines = read(path)
    sessions = [session for session in map(parse, lines) if session is not None]
    days = per_day(sessions, at)
    today = at.date()
    monday = today - dt.timedelta(days=today.weekday())

    def period(title, first, last):
        rows = [[f'{day:%a %d %b}', billed(days[day])] for day in sorted(days) if first <= day <= last]
        return {'title': title, 'total': billed(sum(s for d, s in days.items() if first <= d <= last)), 'days': rows}

    month_end = (today.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
    running = open_line(lines)
    notes = []
    if running is not None and (at - running[1]).total_seconds() > LONG:
        notes.append(f'Clocked in for over {LONG // 3600} hours: did you forget to clock out?')
    bad = len(lines) - len(sessions)
    if bad:
        notes.append(f'{bad} line{"s" if bad > 1 else ""} in {FOLDER}/{os.path.basename(path)} could not be read and {"are" if bad > 1 else "is"} not counted.')
    return {
        'project': os.path.basename(folder),
        'since': None if running is None else since(running[1], at),
        'periods': [
            period(f'This week, from {monday:%a %d %b}', monday, monday + dt.timedelta(days=6)),
            period(f'{today:%B %Y}', today.replace(day=1), month_end),
        ],
        'notes': notes,
    }


def line(folder, at):
    """The widget's one line."""
    lines = read(log_path(folder))
    days = per_day(filter(None, map(parse, lines)), at)
    today = at.date()
    if open_line(lines) is not None:
        return f'clocking today: {duration(days.get(today, 0))}'
    if today in days:
        return f'clocked today {duration(days[today])}'
    if not days:
        return 'nothing clocked yet'
    ago = (today - max(days)).days
    return f'Clocked last time {ago} day{"" if ago == 1 else "s"} ago'


def svg(folder, at):
    # The circle is part of the centred text, so it stays just left of it; librsvg needs its colour said.
    clocked_in = open_line(read(log_path(folder))) is not None
    icon, colour = ('🟢', '#5fb846') if clocked_in else ('⚫', '#111111')
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="980" height="72" viewBox="0 0 980 72">
  <text x="490" y="50" text-anchor="middle" fill="#ffffff" fill-opacity="0.75" font-size="40" font-weight="500"
    font-family="Helvetica Neue, Helvetica, Arial, sans-serif"><tspan fill="{colour}" fill-opacity="1" font-size="30">{icon}</tspan><tspan dx="16">{line(folder, at)}</tspan></text>
</svg>'''


def main(argv):
    if len(argv) == 2 and argv[0] in ('in', 'out', 'report'):
        folder = top(argv[1])
        if argv[0] == 'report':
            print(json.dumps(report(folder, now())))
        else:
            print(clock(folder, argv[0], now()))
    else:
        print(svg(top(json.load(sys.stdin)['root']), now()))


if __name__ == '__main__':
    main(sys.argv[1:])
