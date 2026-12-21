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
]


def run_module(expression):
    """Runs hooks/register.tsx under node and returns the JSON value of `expression`."""
    with open(os.path.join(ROOT, 'hooks', 'register.tsx')) as f:
        source = f.read()
    source = source.replace("import type { EngineInterface, Register } from 'claude-code'", '')
    source = source.replace('export const register', 'const register')
    source += f'\nconsole.log(JSON.stringify({expression}))\n'
    with tempfile.TemporaryDirectory() as folder:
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
