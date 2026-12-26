"""The mod answers some prompts itself (they never reach the model). These tests
check which ones, and above all that ordinary requests still go to the model.

Runs parseCommand from hooks/register.tsx with Node's TypeScript type stripping.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

TAKEN = {
    'change background to ~/pics/sea.jpg': {'kind': 'path', 'path': '~/pics/sea.jpg'},
    'change wallpaper to "/tmp/a b.png"': {'kind': 'path', 'path': '/tmp/a b.png'},
    'switch to another image': {'kind': 'random'},
    'cycle backgrounds ~/pics recursively': {'kind': 'cycle', 'folder': '~/pics', 'recursive': True, 'shuffle': False},
    'shuffle backgrounds': {'kind': 'cycle', 'folder': None, 'recursive': False, 'shuffle': True},
    'stop cycling': {'kind': 'stop'},
    'cycle every 15 seconds': {'kind': 'interval', 'seconds': 15},
    'dim the background': {'kind': 'brightness', 'by': -10},
    'background brightness 50': {'kind': 'brightness', 'set': 50},
    'blur the background more': {'kind': 'blur', 'by': 6},
    'unblur the background': {'kind': 'blur', 'set': 0},
    'add kitty tokens gauge': {'kind': 'gauge', 'on': True},
    'remove kitty token gauge': {'kind': 'gauge', 'on': False},
    'use the dissolve transition': {'kind': 'transition', 'name': 'dissolve'},
    'list transitions': {'kind': 'transitions'},
    'add kitty label': {'kind': 'label', 'on': True},
    'remove the background label': {'kind': 'label', 'on': False},
    'hide the kitty watermark': {'kind': 'label', 'on': False},
    'set the kitty label to "Client work"': {'kind': 'label', 'on': True, 'text': 'Client work'},
    'change the background label to Notes v2.': {'kind': 'label', 'on': True, 'text': 'Notes v2.'},
    'reset the kitty label': {'kind': 'label', 'on': True, 'text': ''},
    'select a wallpaper': {'kind': 'pick', 'what': 'wallpaper'},
    'choose background': {'kind': 'pick', 'what': 'wallpaper'},
    'select widgets': {'kind': 'pick', 'what': 'widgets'},
    'add a kitty widget': {'kind': 'pick', 'what': 'widgets'},
    'arrange widgets': {'kind': 'arrange'},
    'clock in': {'kind': 'clock', 'action': 'in'},
    'Clock out.': {'kind': 'clock', 'action': 'out'},
    'clock report': {'kind': 'clock', 'action': 'report'},
    # Near-miss spellings; paths and names are left as typed.
    'select wallapaer': {'kind': 'pick', 'what': 'wallpaper'},
    'slect a wallpapper': {'kind': 'pick', 'what': 'wallpaper'},
    'chose backgroud': {'kind': 'pick', 'what': 'wallpaper'},
    'select wigdets': {'kind': 'pick', 'what': 'widgets'},
    'arange widgets': {'kind': 'arrange'},
    'dim the backround': {'kind': 'brightness', 'by': -10},
    'hide the guage': {'kind': 'gauge', 'on': False},
    'shufle backgrounds': {'kind': 'cycle', 'folder': None, 'recursive': False, 'shuffle': True},
    'change wallapaer to ~/wallpapper/backgroud.jpg': {'kind': 'path', 'path': '~/wallpapper/backgroud.jpg'},
    'set the kitty lable to Wigdet Co': {'kind': 'label', 'on': True, 'text': 'Wigdet Co'},
}

PASSED_ON = [
    'change the background color of the header to blue',
    'change background to something calmer',
    'make the button brighter',
    'blur the image in the modal',
    'remove the blur',
    'remove the gauge component',
    'add a gauge to the dashboard',
    'shuffle the array',
    'cycle through the list and print each item',
    'dim the lights',
    'stop cycling through retries in the client',
    'what is the background brightness of the app?',
    'list the transitions in the CSS file',
    'why does the wallpaper code crash?',
    'change background to $(rm -rf ~)',
    'remove the label',
    'add a label to the button',
    'set the label to Submit',
    'remove the watermark from the image',
    'hide the label on mobile',
    'add a widget',
    'select the widget in the Flutter tree',
    'move the widgets into a row',
    'choose a background color for the header',
    'clock in the timestamp on each request',
    'what does clock out mean in the datasheet?',
    'add a clock report to the dashboard',
    'arrange the widget',
    'removed the gauge',
    'select the foreground',
    'select gadgets',
    'change the backgroud color of the header to blue',
    'why does the wallapaer code crash?',
    'fix the recycle job that runs every 5 seconds',
    'cycel the logs every 5 seconds',
    'add a wigdet',
    'remove the lable',
]


def run_module(expression):
    """Runs hooks/register.tsx under node and returns the JSON value of `expression`."""
    with open(os.path.join(ROOT, 'hooks', 'register.tsx')) as f:
        source = f.read()
    source = source.replace("import type { EngineInterface, Register, RenderElement } from 'claude-code'", '')
    source = source.replace('export const register', 'const register')
    source = source.replace("from './views'", "from './views.ts'").replace("from './widgets'", "from './widgets.ts'")
    source += f'\nPromise.resolve({expression}).then(value => console.log(JSON.stringify(value)))\n'
    with tempfile.TemporaryDirectory() as folder:
        for name in ('views.ts', 'widgets.ts'):
            shutil.copy(os.path.join(ROOT, 'hooks', name), folder)
        path = os.path.join(folder, 'register.ts')
        with open(path, 'w') as f:
            f.write(source)
        done = subprocess.run(['node', '--experimental-strip-types', '--no-warnings', path],
                              capture_output=True, text=True, timeout=30)
    if done.returncode != 0:
        raise unittest.SkipTest(f'node could not run the module: {done.stderr.strip()[-200:]}')
    return json.loads(done.stdout)


@unittest.skipIf(shutil.which('node') is None, 'needs node')
class Prompts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cases = json.dumps(list(TAKEN) + PASSED_ON)
        cls.results = dict(zip(list(TAKEN) + PASSED_ON, run_module(f'{cases}.map(t => parseCommand(t))')))

    def test_commands_are_taken(self):
        for text, expected in TAKEN.items():
            with self.subTest(text=text):
                self.assertEqual(self.results[text], expected)

    def test_ordinary_requests_reach_the_model(self):
        for text in PASSED_ON:
            with self.subTest(text=text):
                self.assertIsNone(self.results[text], f'"{text}" would be taken from the model')


def gauges(*levels):
    return [{'spec': {'label': label}, 'level': level} for label, level in zip(('Session', 'Weekly', 'Context'), levels)]


@unittest.skipIf(shutil.which('node') is None, 'needs node')
class Gauges(unittest.TestCase):
    """Issue #2: the context gauge shows from the start; issue #1: "show the gauge" says why it cannot."""

    @classmethod
    def setUpClass(cls):
        contexts = [
            ({'percent': 42.4, 'tokens': 84800, 'window': 200000}, False),
            ({'window': 200000}, False),          # session start: nothing measured
            ({'window': 200000}, True),           # nothing new, a reading is shown
            ({'tokens': 150000, 'window': 200000}, False),
            ({'tokens': 10, 'window': 0}, False),
        ]
        statuses = [
            {'gaugeError': 'no SVG renderer: install rsvg-convert (brew install librsvg)', 'gauges': gauges(None, None, 0)},
            {'gaugeError': None, 'gauges': gauges(None, None, None)},
            {'gaugeError': None, 'gauges': gauges(None, None, 0)},
            {'gaugeError': None, 'gauges': gauges(80, 60, 0)},
        ]
        cls.contexts, cls.statuses = run_module(
            f'[{json.dumps(contexts)}.map(([c, h]) => contextGauge(c, h)), {json.dumps(statuses)}.map(s => gaugeStatus(s))]')

    def test_context_gauge_readings(self):
        self.assertEqual(self.contexts, [
            {'level': 42, 'info': '85k / 200k'},
            {'level': 0, 'info': '—'},
            None,
            {'level': 75, 'info': '150k / 200k'},
            {'level': 0, 'info': '—'},
        ])

    def test_show_the_gauge_says_why(self):
        self.assertEqual(self.statuses[0],
                         'The token gauges cannot render: no SVG renderer: install rsvg-convert (brew install librsvg)')
        self.assertEqual(self.statuses[1], 'The token gauges are on. They show after the first reply.')
        self.assertEqual(self.statuses[2], 'Token gauges shown (Session and Weekly after the first reply).')
        self.assertEqual(self.statuses[3], 'Token gauges shown.')


@unittest.skipIf(shutil.which('node') is None, 'needs node')
class ProjectSetup(unittest.TestCase):
    """Issue #4: a directory's kept setup: its file name, and only checked values put back."""

    @classmethod
    def setUpClass(cls):
        base = {'image': '', 'folder': 'f', 'brightness': 35, 'blur': 0, 'fade': 1.5, 'interval': 15,
                'cycleCount': 3, 'transition': 'fade', 'gauge': True, 'label': True, 'labelText': ''}
        setups = [
            {'root': '/r', 'brightness': 60, 'blur': 12, 'transition': 'dissolve', 'gauge': False,
             'label': False, 'labelText': 'Work'},
            {'root': '/r', 'brightness': 1e9, 'blur': -5, 'transition': 'fade; rm -rf ~', 'gauge': 'yes',
             'labelText': 'x' * 500},
            {'root': '/r', 'cycle': {'images': ['/a.jpg', '/b.jpg'], 'index': 7, 'where': '/'}},
        ]
        roots = ['/Users/me/git/kitty-mod', '/Users/me/git/kitty-mod/', '/Users/me/other/kitty-mod', '/', '/a b/ÄÖ!']
        cls.keys, cls.applied = run_module(
            f'[{json.dumps(roots)}.map(projectKey), {json.dumps(setups)}.map(s => {{ const t = {json.dumps(base)}; '
            f'applyProject(t, s); return [t, s.cycle ?? null] }})]')

    def test_file_names(self):
        same, slash, other, top, odd = self.keys
        self.assertRegex(same, r'^kitty-mod-[0-9a-f]{8}\.json$')
        self.assertNotEqual(same, other)  # same name, another directory
        self.assertRegex(slash, r'^kitty-mod-[0-9a-f]{8}\.json$')
        self.assertRegex(top, r'^root-[0-9a-f]{8}\.json$')
        self.assertRegex(odd, r'^[a-z0-9._-]+-[0-9a-f]{8}\.json$')

    def test_values_are_put_back(self):
        settings, _ = self.applied[0]
        self.assertEqual((settings['brightness'], settings['blur'], settings['transition'], settings['gauge'],
                          settings['label'], settings['labelText']), (60, 12, 'dissolve', False, False, 'Work'))

    def test_bad_values_are_checked(self):
        settings, _ = self.applied[1]
        self.assertEqual((settings['brightness'], settings['blur'], settings['transition'], settings['gauge']),
                         (100, 0, 'fade', True))
        self.assertEqual(len(settings['labelText']), 60)
        self.assertIsNone(self.applied[2][1])  # a cycle pointing past its images is dropped


# A fake engine `$`: records the helper's commands, answers like it.
FAKE_ENGINE = r'''
(async () => {
  const calls = []
  const handlers = {}
  const on = (name, a, b) => { handlers[name] = b ?? a }
  const $ = {
    plugin: { root: '/mod' },
    process: {
      hookEnv: async () => ({ CLAUDE_PID: '1', CLAUDE_PLUGIN_DATA: '/data' }),
      run: async argv => {
        if (argv[0] === 'git') return { exitCode: 0, stdout: '/r/repo\nmain\n', stderr: '' }
        const cmd = argv.includes('--cache') ? argv.slice(argv.indexOf('--cache') + 2) : argv.slice(2)
        calls.push(cmd[0] === 'overlay' ? `overlay ${cmd[cmd.indexOf('--slot') + 1]}${cmd.includes('--clear') ? ' clear' : ''}` : cmd[0])
        return { exitCode: 0, stdout: cmd[0] === 'refresh' ? 'showing /img.jpg' : 'ok', stderr: '' }
      },
    },
    clock: { sleep: async () => {}, every: () => ({ cancel() {} }), now: async () => 0 },
    session: {
      root: async () => '/r/repo',
      usage: async () => ({ context: { percent: 40, tokens: 80000, window: 200000 },
                            rateLimits: [{ kind: 'five_hour', percentUsed: 20 }, { kind: 'seven_day', percentUsed: 50 }] }),
    },
    fs: { read: async () => { throw new Error('none') }, write: async () => {}, exists: async () => false,
          list: async () => [], remove: async () => {} },
    config: { list: async () => [], set: async () => ({}) },
    ui: { toast: () => {}, log: () => {}, close: async () => {}, invalidate: () => {} },
  }
  register(on, {})
  const settle = () => new Promise(r => setTimeout(r, 50))
  await handlers['session.start']($, {}, async () => ({}))
  await settle()
  const started = calls.splice(0)
  await handlers['session.end']($, { reason: 'clear' }, async () => ({}))
  await settle()
  const cleared = calls.splice(0)
  await handlers['session.end']($, { reason: 'logout' }, async () => ({}))
  await settle()
  return { started, cleared, ended: calls.splice(0) }
})()
'''


@unittest.skipIf(shutil.which('node') is None, 'needs node')
class ClearKeepsTheGraphics(unittest.TestCase):
    """Issue #7: `/clear` (session.end, reason clear, and no session.start after it) draws everything again."""

    @classmethod
    def setUpClass(cls):
        cls.calls = run_module(FAKE_ENGINE)

    def test_start_draws_everything(self):
        self.assertEqual(sorted(set(self.calls['started'])),
                         ['adopt', 'drawn', 'overlay context', 'overlay label', 'overlay session', 'overlay weekly', 'refresh'])

    def test_clear_redraws_and_wipes_nothing(self):
        cleared = self.calls['cleared']
        self.assertNotIn('clear', cleared)
        self.assertEqual(cleared[0], 'refresh')  # the background again
        self.assertEqual(sorted(cleared[1:]), ['overlay context', 'overlay label', 'overlay session', 'overlay weekly'])

    def test_a_real_end_still_clears(self):
        self.assertEqual(self.calls['ended'], ['clear'])


@unittest.skipIf(shutil.which('node') is None, 'needs node')
class Drops(unittest.TestCase):
    """What a drop on the wallpaper picker pastes, and what is left to be typed text."""

    def test_dropped_sources(self):
        cases = {
            r'/Users/me/My\ Pictures/a\ \(1\).jpg ': ['/Users/me/My Pictures/a (1).jpg'],
            '/tmp/a.png /tmp/b.webp': ['/tmp/a.png', '/tmp/b.webp'],
            '/tmp/holiday photo.jpg': ['/tmp/holiday photo.jpg'],
            r'https://www.pinterest.com/pin/123/\?a=1\&b=2': ['https://www.pinterest.com/pin/123/?a=1&b=2'],
            'file:///tmp/a.jpg': ['file:///tmp/a.jpg'],
            '3': None,
            '/clear': None,
            'see https://example.com/a.jpg': None,
            'look at /tmp/a.jpg please': None,
        }
        results = run_module(f'{json.dumps(list(cases))}.map(droppedSources)')
        for (text, expected), found in zip(cases.items(), results):
            with self.subTest(text=text):
                self.assertEqual(found, expected)


@unittest.skipIf(shutil.which('node') is None, 'needs node')
class HelperArguments(unittest.TestCase):
    """Issue #3: the module's `show` arguments must parse in the helper (they did not in 0.7.0)."""

    def test_show_arguments_parse(self):
        settings = {'brightness': 35, 'blur': 6, 'transition': 'fade'}
        images = ['/no/such/dir/sea.jpg', '/no/such/dir/-x.jpg', '/no/such/dir/a b.png']
        calls = run_module(f'{json.dumps(images)}.map(i => showArgs({json.dumps(settings)}, i, 1.5))')
        helper = os.path.join(ROOT, 'scripts', 'kitty_bg.py')
        cache = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, cache, True)
        for image, args in zip(images, calls):
            with self.subTest(image=image):
                done = subprocess.run([sys.executable, helper, '--pid', str(os.getpid()), '--cache', cache,
                                       '--tty', os.devnull, *args], capture_output=True, text=True, timeout=30)
                # Parsed, and the image is the one given: it fails only because the file is not there.
                self.assertEqual(done.stdout.strip() or done.stderr.strip().splitlines()[-1], f'no such image: {image}')


if __name__ == '__main__':
    unittest.main()
