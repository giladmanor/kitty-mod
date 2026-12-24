"""Safety and performance tests for scripts/kitty_bg.py.

Each test runs the helper against a pseudo-terminal and reads every byte it
writes, so nothing reaches the real terminal. Run: python3 -m unittest discover tests
"""

import base64
import fcntl
import glob
import json
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import tty
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, 'scripts', 'kitty_bg.py')
TEMPLATES = os.path.join(ROOT, 'overlays')
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
sys.dont_write_bytecode = True
import kitty_bg  # noqa: E402

try:
    import _posixshmem
except ImportError:
    _posixshmem = None

APC = re.compile(rb'\x1b_G([^;\x1b]*)(?:;([^\x1b]*))?\x1b\\')
HAS_FFMPEG = shutil.which('ffmpeg') is not None
HAS_RSVG = shutil.which('rsvg-convert') is not None


class Pty:
    """A pseudo-terminal with a pixel size; collects everything written to it."""

    def __init__(self, cols=120, rows=40, xpixels=960, ypixels=800):
        self.master, self.slave = os.openpty()
        self.name = os.ttyname(self.slave)
        tty.setraw(self.slave)
        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack('HHHH', rows, cols, xpixels, ypixels))
        self.data = bytearray()
        self.lock = threading.Lock()
        self.open = True
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        while self.open:
            try:
                chunk = os.read(self.master, 65536)
            except OSError:
                return
            with self.lock:
                self.data += chunk

    def take(self, settle=0.1):
        time.sleep(settle)
        with self.lock:
            data = bytes(self.data)
            self.data.clear()
        return data

    def close(self):
        self.open = False
        os.close(self.slave)
        os.close(self.master)


def commands(data):
    """[(keys dict, payload bytes)] for every graphics command in `data`."""
    out = []
    for keys, payload in APC.findall(data):
        out.append((dict(kv.split(b'=', 1) for kv in keys.split(b',') if b'=' in kv), payload or b''))
    return out


def leftover(data):
    """What is left of `data` once graphics commands, cursor save/restore and cursor moves are taken out."""
    return re.sub(rb'\x1b_G[^\x1b]*\x1b\\|\x1b7|\x1b8|\x1b\[\d+;\d+H', b'', data)


def shm_names(data):
    return [base64.b64decode(p).decode() for k, p in commands(data) if k.get(b't') == b's']


def process_alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    state = subprocess.run(['ps', '-o', 'stat=', '-p', str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith('Z')


class HelperTest(unittest.TestCase):
    def setUp(self):
        self.pty = Pty()
        self.cache = tempfile.mkdtemp(prefix='kitty-mod-test-')
        # What is on this terminal; the helper keeps one such folder per tty.
        self.screen = os.path.join(self.cache, 'screens', re.sub(r'[^A-Za-z0-9]+', '-', self.pty.name).strip('-'))
        os.makedirs(self.screen)
        self.env = {**os.environ, 'KITTY_MOD_SHM_WAIT': '0.2'}

    def tearDown(self):
        self.helper('clear', check=False)
        self.pty.close()
        shutil.rmtree(self.cache, ignore_errors=True)

    def helper(self, *args, check=True, pid=None, env=None, cwd=None):
        done = subprocess.run(
            [sys.executable, SCRIPT, '--pid', str(pid or os.getpid()), '--cache', self.cache, '--tty', self.pty.name,
             *args], capture_output=True, text=True, env=env or self.env, cwd=cwd, timeout=60)
        if check:
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done

    def helper_on(self, tty_args, *args):
        done = subprocess.run(
            [sys.executable, SCRIPT, '--pid', str(os.getpid()), '--cache', self.cache, *tty_args, *args],
            capture_output=True, text=True, env=self.env, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done

    def gauge(self, *extra, slot='t', level=40, seconds=0):
        return self.helper('overlay', os.path.join(TEMPLATES, 'context.svg'), '--slot', slot,
                           '--set', 'label=Context', '--set', f'level={level}', '--set', 'info=80k / 200k',
                           '--set', 'breath=0', '--from', 'level=0', '--seconds', str(seconds), *extra)

    def loop_pid(self, slot='t'):
        with open(os.path.join(self.screen, f'loop-{slot}.pid')) as f:
            return int(f.read())

    def files(self):
        return sorted(os.path.relpath(p, self.cache) for p in glob.glob(os.path.join(self.cache, '**'), recursive=True)
                      if p != self.cache + os.sep and os.path.isfile(p))


def make_image(folder, name, source):
    path = os.path.join(folder, name)
    subprocess.run(['ffmpeg', '-nostdin', '-loglevel', 'error', '-f', 'lavfi', '-i', source, '-frames:v', '1', path],
                   check=True)
    return path


# ---------------------------------------------------------------------------

class TemplateSafety(unittest.TestCase):
    """Template expressions are a closed little language: no way out to Python."""

    def fill(self, expression, **values):
        return kitty_bg.fill_template('{{' + expression + '}}', values)

    def test_allowed_expressions(self):
        self.assertEqual(self.fill(' -65 + 1.3*level ', level=50.0), '0')
        self.assertEqual(self.fill(" 1 if level <= 20 else 0 ", level=12.0), '1')
        self.assertEqual(self.fill(" ('reset ' + reset) if reset else '' ", reset='2h'), 'reset 2h')
        self.assertEqual(self.fill(" mix('#000000', '#ffffff', 0.5) "), '#808080')
        self.assertEqual(self.fill(' 150 + 104*sin(rad(90)) '), '254')

    def test_ways_out_are_refused(self):
        for expression in ['().__class__', '"".join', 'label.upper()', '__import__("os")', 'open("/etc/passwd")',
                           'eval("1")', 'exec("1")', 'getattr(1, "real")', '(lambda: 1)()', '[x for x in "ab"]',
                           'label[0]', '{1: 2}', '9**9**9', '"a" * 10**8', 'f"{label}"', 'globals()', 'x := 1',
                           'mix.__globals__', 'str.__subclasses__()']:
            with self.subTest(expression=expression):
                with self.assertRaises(kitty_bg.TemplateError):
                    self.fill(expression, label='abc')

    def test_values_are_data_not_code(self):
        # A value is put in once and never read as a template again, and it is escaped for XML.
        self.assertEqual(self.fill(' label ', label='{{ 1+1 }}'), '{{ 1+1 }}')
        self.assertEqual(self.fill(' label ', label='<script>"&'), '&lt;script&gt;&quot;&amp;')
        self.assertEqual(self.fill(' label ', label='</text><image href="file:///etc/passwd"/>'),
                         '&lt;/text&gt;&lt;image href=&quot;file:///etc/passwd&quot;/&gt;')

    def test_value_cannot_stand_in_for_a_function(self):
        with self.assertRaises(kitty_bg.TemplateError):
            self.fill(' mix("#000000", "#ffffff", 1) ', mix='x')

    def test_text_size_is_capped(self):
        with self.assertRaises(kitty_bg.TemplateError):
            self.fill(' a + a + a ', a='x' * 600)
        with self.assertRaises(kitty_bg.TemplateError):
            self.fill(' str(a) + str(a) ', a='x' * 600)

    def test_mix_checks_its_colours(self):
        with self.assertRaises(kitty_bg.TemplateError):
            self.fill(' mix("red", "#ffffff", 1) ')

    def test_emoji_tint(self):
        self.assertEqual(self.fill(' label ', label='Session 🟠'), 'Session <tspan fill="#f7911b">🟠</tspan>')


@unittest.skipUnless(HAS_FFMPEG and HAS_RSVG, 'needs ffmpeg and rsvg-convert')
class TerminalSafety(HelperTest):
    """What reaches the terminal: graphics commands only, silent, wrapped, through memory."""

    def assert_clean(self, data):
        self.assertTrue(data, 'nothing was written')
        self.assertEqual(leftover(data), b'', 'bytes outside graphics commands would show up as text')
        for keys, _ in commands(data):
            self.assertEqual(keys.get(b'q'), b'2', f'a command that could answer into Claude Code\'s input: {keys}')
            self.assertNotEqual(keys.get(b't'), b'f', 'a file path was sent')
        self.assertEqual(data.count(b'\x1b7'), data.count(b'\x1b8'), 'cursor save/restore out of balance')

    def test_overlay_stream(self):
        self.gauge(seconds=0.4)
        data = self.pty.take()
        self.assert_clean(data)
        placed = [k for k, _ in commands(data) if k.get(b'a') == b'T']
        self.assertGreaterEqual(len(placed), 2, 'the needle should animate')
        for keys in placed:
            self.assertEqual(keys[b'z'], str(kitty_bg.OVERLAY_Z).encode())
            self.assertEqual(keys[b't'], b's')
            self.assertEqual(keys[b'f'], b'100')
        self.assertLess(kitty_bg.Z_INDEX, kitty_bg.OVERLAY_Z)
        self.assertLess(kitty_bg.OVERLAY_Z, -1073741824, 'overlays must stay under the cells\' backgrounds')

    @unittest.skipIf(_posixshmem is None, 'no POSIX shared memory')
    def test_shared_memory_is_cleaned_up(self):
        self.gauge(seconds=0.3)
        names = shm_names(self.pty.take())
        self.assertTrue(names)
        for name in names:
            self.assertTrue(re.fullmatch(r'/kmod-[0-9a-f]{16}', name), name)
            with self.assertRaises(FileNotFoundError, msg=f'{name} left behind'):
                os.close(_posixshmem.shm_open(name, os.O_RDONLY, 0))

    def test_direct_transport(self):
        self.helper('overlay', os.path.join(TEMPLATES, 'tokens.svg'), '--slot', 't', '--set', 'label=Session',
                    '--set', 'level=50', '--set', 'reset=1h', env={**self.env, 'KITTY_MOD_TRANSPORT': 'direct'})
        data = self.pty.take()
        self.assert_clean(data)
        found = commands(data)
        self.assertEqual(found[0][0][b't'], b'd')
        png = b''
        for keys, payload in found:
            if keys.get(b'a') == b'd':
                continue
            self.assertLessEqual(len(payload), 4096)
            png += payload
            if keys.get(b'm') == b'0':
                break
        self.assertTrue(base64.b64decode(png).startswith(b'\x89PNG'))

    def test_no_files_are_written(self):
        folder = tempfile.mkdtemp(prefix='kitty-mod-img-')
        try:
            a = make_image(folder, 'a.png', 'testsrc=size=320x240')
            b = make_image(folder, 'b.png', 'color=c=blue:size=320x240')
            before_tmp = set(glob.glob(os.path.join(tempfile.gettempdir(), 'kitty-mod-*')))
            self.helper('show', '--', a)
            self.helper('show', '--fade', '0.5', '--', b)
            self.gauge(seconds=0.3)
            self.gauge('--breathe', 'breath', level=90, slot='u')
            for name in self.files():
                self.assertRegex(name, r'^(screens/[A-Za-z0-9-]+/)?(img-[0-9a-f]{16}\.rgb|state\.json|slots\.json|overlay-[a-z0-9-]+\.json|'
                                       r'loop-[a-z0-9-]+\.pid)$', 'only the stills cache and small state may be on disk')
            self.assertEqual(set(glob.glob(os.path.join(tempfile.gettempdir(), 'kitty-mod-*'))), before_tmp)
        finally:
            shutil.rmtree(folder)

    def test_fade_is_streamed(self):
        folder = tempfile.mkdtemp(prefix='kitty-mod-img-')
        try:
            a = make_image(folder, 'a.png', 'testsrc=size=320x240')
            b = make_image(folder, 'b.png', 'color=c=red:size=320x240')
            self.helper('show', '--', a)
            self.pty.take()
            start = time.monotonic()
            self.helper('show', '--fade', '0.6', '--fps', '10', '--', b)
            elapsed = time.monotonic() - start
            data = self.pty.take()
            self.assert_clean(data)
            frames = [k for k, _ in commands(data) if k.get(b'a') == b'T']
            self.assertEqual(len(frames), 6 + 1, 'six fade frames and the final image')
            for keys in frames:
                self.assertEqual(keys[b'S'], str(960 * 800 * 3).encode())
                self.assertEqual(keys[b'z'], str(kitty_bg.Z_INDEX).encode())
            self.assertLess(elapsed, 3.0)
        finally:
            shutil.rmtree(folder)

    def test_breathing_loop_sends_no_pixels(self):
        self.gauge('--breathe', 'breath', '--period', '1', '--loop-fps', '8', level=90)
        setup = self.pty.take()
        loop_frames = [k for k, _ in commands(setup) if k.get(b'a') == b't']
        self.assertEqual(len(loop_frames), 8, 'one breath sent once')
        pid = self.loop_pid()
        self.assertTrue(process_alive(pid))
        data = self.pty.take(settle=1.5)
        self.assert_clean(data)
        found = commands(data)
        self.assertTrue(all(k.get(b'a') in (b'p', b'd') for k, _ in found), 'the loop only re-places')
        self.assertFalse(any(k.get(b'd') == b'I' for k, _ in found), 'the loop keeps its frames')
        placements = sum(1 for k, _ in found if k.get(b'a') == b'p')
        self.assertTrue(8 <= placements <= 16, f'{placements} placements in 1.5 s at 8 fps')
        self.assertLess(len(data) / 1.5, 4000, 'bytes per second while breathing')

        # Redrawing below the threshold stops the loop and frees its frames.
        self.gauge(level=50)
        time.sleep(0.2)
        self.assertFalse(process_alive(pid))
        freed = {k[b'i'] for k, _ in commands(self.pty.take()) if k.get(b'd') == b'I'}
        self.assertTrue({str(i).encode() for i in range(4302, 4310)} <= freed, freed)

    def test_loop_ends_with_claude_code(self):
        stand_in = subprocess.Popen(['sleep', '30'])
        try:
            done = subprocess.run(
                [sys.executable, SCRIPT, '--pid', str(stand_in.pid), '--cache', self.cache, '--tty', self.pty.name,
                 'overlay', os.path.join(TEMPLATES, 'context.svg'), '--slot', 'v', '--set', 'label=C',
                 '--set', 'level=90', '--set', 'info=', '--set', 'breath=0', '--breathe', 'breath', '--period', '1'],
                capture_output=True, text=True, env=self.env, timeout=30)
            self.assertEqual(done.returncode, 0, done.stdout)
            pid = self.loop_pid('v')
            self.assertTrue(process_alive(pid))
        finally:
            stand_in.kill()
            stand_in.wait()
        deadline = time.monotonic() + 3
        while process_alive(pid) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse(process_alive(pid), 'the loop outlived Claude Code')

    def test_clear_stops_everything(self):
        self.gauge('--breathe', 'breath', level=90, slot='a')
        self.gauge(slot='b')
        pid = self.loop_pid('a')
        self.pty.take()
        self.helper('clear')
        time.sleep(0.2)
        self.assertFalse(process_alive(pid))
        data = self.pty.take()
        self.assertEqual(leftover(data), b'')
        freed = {int(k[b'i']) for k, _ in commands(data) if k.get(b'd') == b'I'}
        self.assertTrue({4242, 4243, 4300, 4301, 4364, 4365} <= freed, freed)
        self.assertFalse(glob.glob(os.path.join(self.screen, 'overlay-*.json')))
        self.assertFalse(glob.glob(os.path.join(self.screen, 'loop-*.pid')))

    def test_stale_pid_file_kills_nothing_else(self):
        bystander = subprocess.Popen(['sleep', '30'])
        try:
            with open(os.path.join(self.screen, 'loop-t.pid'), 'w') as f:
                f.write(str(bystander.pid))
            self.gauge()
            time.sleep(0.2)
            self.assertTrue(process_alive(bystander.pid), 'a reused pid was killed')
        finally:
            bystander.kill()
            bystander.wait()

    def test_refresh_replaces_without_pixels(self):
        self.gauge()
        self.pty.take()
        fcntl.ioctl(self.pty.master, termios.TIOCSWINSZ, struct.pack('HHHH', 30, 100, 800, 600))
        self.helper('refresh')
        data = self.pty.take()
        self.assert_clean(data)
        self.assertEqual([k.get(b'a') for k, _ in commands(data)], [b'p'])

    def test_wide_label(self):
        # Issue #5: a 360 x 80 overlay, bottom-right; the text is data (escaped), whatever it holds.
        self.helper('overlay', os.path.join(TEMPLATES, 'label.svg'), '--slot', 'label',
                    '--set', 'name=<b>&"x"</b>', '--set', 'branch=main', '--size', '360', '--height', '80',
                    '--margin', '110', '--margin-x', '40', '--corner', 'br')
        data = self.pty.take()
        self.assert_clean(data)
        self.assertEqual([k.get(b'a') for k, _ in commands(data)], [b'T'])
        # 960 x 800 px in 120 x 40 cells of 8 x 20: x = 960 - 40 - 360 = 560 (col 70), y = 800 - 110 - 80 = 610.
        self.assertIn(b'\x1b[31;71H', data)
        self.assertEqual(commands(data)[0][0].get(b'Y'), b'10')
        with open(os.path.join(self.screen, 'overlay-label.json')) as f:
            self.assertEqual(json.load(f)['height'], 80)

    def test_refresh_overlays_only(self):
        # Issue #4: a directory's own image comes next, so the last one is not sent first.
        folder = tempfile.mkdtemp(prefix='kitty-mod-img-')
        self.addCleanup(shutil.rmtree, folder)
        make_image(folder, 'a.png', 'color=c=blue:size=64x64')
        self.helper('show', '--', os.path.join(folder, 'a.png'))
        self.gauge()
        self.pty.take()
        self.helper('refresh', '--overlays-only')
        self.assertEqual([k.get(b'a') for k, _ in commands(self.pty.take())], [b'p'])
        self.helper('refresh')
        self.assertIn(b'T', [k.get(b'a') for k, _ in commands(self.pty.take())])


class Screens(HelperTest):
    """Two sessions share the data folder; each terminal keeps to what it drew itself."""

    def test_another_terminal_is_left_alone(self):
        other = Pty()
        folder = tempfile.mkdtemp(prefix='kitty-mod-img-')
        try:
            a = make_image(folder, 'a.png', 'testsrc=size=320x240')
            b = make_image(folder, 'b.png', 'color=c=blue:size=320x240')
            self.helper('show', '--', a)
            self.gauge(slot='mine')
            there = ['--tty', other.name]  # the later --tty wins
            self.helper_on(there, 'show', '--', b)
            self.helper_on(there, 'overlay', os.path.join(TEMPLATES, 'label.svg'), '--slot', 'theirs',
                           '--set', 'name=x', '--set', 'branch=y')
            self.assertEqual(self.helper('drawn').stdout.split(), ['mine'])
            self.assertEqual(self.helper('refresh').stdout.strip(), f'showing {a}')
            self.pty.take()
            self.helper('clear')
            self.assertEqual(self.helper_on(there, 'drawn').stdout.split(), ['theirs'])
        finally:
            other.close()
            shutil.rmtree(folder)


class AdoptImages(unittest.TestCase):
    """Issue #6: images added to an earlier version's folder are copied to the data folder, and nothing else."""

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix='kitty-mod-adopt-')
        self.addCleanup(shutil.rmtree, self.base)

    def version(self, name, files, plugin='kitty-mod'):
        root = os.path.join(self.base, 'cache', name)
        os.makedirs(os.path.join(root, 'background-images'))
        os.makedirs(os.path.join(root, '.claude-plugin'))
        with open(os.path.join(root, '.claude-plugin', 'plugin.json'), 'w') as f:
            json.dump({'name': plugin}, f)
        for file, data in files.items():
            with open(os.path.join(root, file), 'w') as f:
                f.write(data)
        return root

    def adopt(self, root, dest):
        done = subprocess.run([sys.executable, SCRIPT, 'adopt', root, dest], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return [line for line in done.stdout.splitlines() if line]

    def test_only_added_images_are_copied(self):
        old = self.version('0.7.0', {'background-images/sample.jpg': 'old sample', 'background-images/mine.jpg': 'mine',
                                     'background-images/notes.txt': 'x', 'mine-too.png': 'root image'})
        os.symlink('/etc/hosts', os.path.join(old, 'background-images', 'link.jpg'))
        self.version('0.1.0', {'background-images/stranger.jpg': 'x'}, plugin='another-mod')
        new = self.version('0.8.0', {'background-images/sample.jpg': 'new sample'})
        dest = os.path.join(self.base, 'data', 'background-images')
        copied = self.adopt(new, dest)
        self.assertEqual(sorted(map(os.path.basename, copied)), ['mine-too.png', 'mine.jpg'])
        self.assertEqual(sorted(os.listdir(dest)), ['mine-too.png', 'mine.jpg'])
        with open(os.path.join(dest, 'mine.jpg')) as f:
            self.assertEqual(f.read(), 'mine')
        # Again: nothing new; and an image already there is never overwritten.
        with open(os.path.join(dest, 'mine.jpg'), 'w') as f:
            f.write('edited')
        self.assertEqual(self.adopt(new, dest), [])
        with open(os.path.join(dest, 'mine.jpg')) as f:
            self.assertEqual(f.read(), 'edited')
        self.assertTrue(os.path.exists(os.path.join(old, 'background-images', 'mine.jpg')))  # moved nothing

    def test_a_clone_copies_nothing(self):
        # Run from a clone (--plugin-dir), the siblings are other projects: none says it is this mod.
        new = self.version('kitty-mod', {})
        other = os.path.join(self.base, 'cache', 'website')
        os.makedirs(os.path.join(other, 'background-images'))
        with open(os.path.join(other, 'background-images', 'hero.jpg'), 'w') as f:
            f.write('x')
        self.assertEqual(self.adopt(new, os.path.join(self.base, 'dest')), [])


@unittest.skipUnless(HAS_FFMPEG and HAS_RSVG, 'needs ffmpeg and rsvg-convert')
class InputSafety(HelperTest):
    """Bad input fails cleanly, writes nothing to the terminal, and runs nothing it should not."""

    def test_path_starting_with_a_dash(self):
        folder = tempfile.mkdtemp(prefix='kitty-mod-img-')
        try:
            make_image(folder, '-dash.png', 'color=c=green:size=64x64')
            done = self.helper('show', '--', '-dash.png', cwd=folder)
            self.assertIn('-dash.png', done.stdout)
        finally:
            shutil.rmtree(folder)

    def test_missing_image(self):
        done = self.helper('show', '--', '/nonexistent/x.png', check=False)
        self.assertEqual(done.returncode, 1)
        self.assertIn('no such image', done.stdout)
        self.assertEqual(self.pty.take(), b'')

    def test_template_error_writes_nothing(self):
        folder = tempfile.mkdtemp(prefix='kitty-mod-tpl-')
        try:
            bad = os.path.join(folder, 'bad.svg')
            with open(bad, 'w') as f:
                f.write('<svg xmlns="http://www.w3.org/2000/svg">{{ ().__class__ }}</svg>')
            done = self.helper('overlay', bad, '--slot', 't', check=False)
            self.assertEqual(done.returncode, 1)
            self.assertIn('not allowed', done.stdout)
            self.assertEqual(self.pty.take(), b'')
        finally:
            shutil.rmtree(folder)

    def test_bad_names_and_numbers(self):
        for args in (['--slot', '../x'], ['--slot', 'A B'], ['--set', 'a b=1'], ['--size', '100000'], ['--height', '5'],
                     ['--fps', '0'], ['--breathe', 'b', '--period', '-1']):
            with self.subTest(args=args):
                done = self.helper('overlay', os.path.join(TEMPLATES, 'context.svg'), *args, check=False)
                self.assertNotEqual(done.returncode, 0)
        self.assertEqual(self.pty.take(), b'')

    def test_unknown_transition(self):
        done = self.helper('show', '--transition', "fade:expr='1'", '--', '/x.png', check=False)
        self.assertEqual(done.returncode, 1)
        self.assertIn('unknown transition', done.stdout)


@unittest.skipUnless(HAS_FFMPEG and HAS_RSVG, 'needs ffmpeg and rsvg-convert')
class Widgets(HelperTest):
    """Arranging and choosing widgets: places in cells, over the text, previews and thumbnails."""

    def places(self, data):
        return [k for k, _ in commands(data) if k.get(b'a') in (b'p', b'T')]

    def test_front_then_back_by_cells(self):
        before = self.pty.take()
        self.gauge('--units', 'cells', '--corner', 'tl', '--margin', '3', '--margin-x', '5', '--front')
        data = self.pty.take()
        self.assertIn(b'\x1b[4;6H', data)  # row 3, column 5
        self.assertEqual(self.places(data)[-1][b'z'], b'1')
        # Moved while arranging: a placement only, no pixels.
        self.helper('place', json.dumps({'t': {'corner': 'tl', 'x': 9, 'y': 2}}), '--front')
        data = self.pty.take()
        self.assertIn(b'\x1b[3;10H', data)
        self.assertEqual([k[b'a'] for k, _ in commands(data)], [b'p'])
        self.assertEqual(shm_names(data), [])
        # Back under the text, from the far corner: 120 columns, the gauge 19 cells wide.
        self.helper('place', json.dumps({'t': {'corner': 'tr', 'x': 0, 'y': 0}}))
        data = self.pty.take()
        self.assertIn(b'\x1b[1;102H', data)
        self.assertEqual(self.places(data)[-1][b'z'], str(kitty_bg.OVERLAY_Z).encode())

    def test_a_raw_svg_is_not_a_template(self):
        path = os.path.join(self.cache, 'w.svg')
        with open(path, 'w') as f:
            f.write('<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"><!-- {{ nonsense() }} --></svg>')
        self.pty.take()
        self.helper('overlay', path, '--raw', '--slot', 'w-t', '--size', '20')
        self.assertTrue(self.places(self.pty.take()))

    def test_geometry_previews_and_thumbnails_write_nothing_to_the_terminal(self):
        self.pty.take()
        geometry = json.loads(self.helper('geometry').stdout)
        self.assertEqual(geometry, {'cols': 120, 'rows': 40, 'xpixels': 960, 'ypixels': 800})
        image = make_image(self.cache, '-a b.png', 'testsrc=size=640x480')
        thumbs = json.loads(self.helper('thumbs', image, '/no/such.jpg').stdout)
        self.assertTrue(os.path.isfile(thumbs[0]))
        self.assertIsNone(thumbs[1])
        preview = self.helper('render', os.path.join(TEMPLATES, 'label.svg'), '--set', 'name=x', '--set', 'branch=',
                              '--size', '360', '--height', '80').stdout.strip()
        with open(preview, 'rb') as f:
            self.assertEqual(f.read(4), b'\x89PNG')
        self.assertEqual(self.pty.take(), b'')


class Performance(HelperTest):
    def test_gauge_redraw_is_quick(self):
        start = time.monotonic()
        self.gauge()
        self.assertLess(time.monotonic() - start, 1.0)

    def test_breathing_costs_little_cpu(self):
        self.gauge('--breathe', 'breath', level=90)
        pid = self.loop_pid()
        time.sleep(0.5)

        def cpu_seconds():
            text = subprocess.run(['ps', '-o', 'time=', '-p', str(pid)], capture_output=True, text=True).stdout.strip()
            minutes, seconds = text.split(':')
            return int(minutes) * 60 + float(seconds)
        before = cpu_seconds()
        time.sleep(3)
        used = cpu_seconds() - before
        self.assertLess(used / 3, 0.05, f'the loop used {used / 3:.1%} of a core')


if __name__ == '__main__':
    unittest.main()
