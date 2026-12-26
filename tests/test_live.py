"""The live wallpaper runner against a pty, with the shipped spirals."""

import os
import pty
import re
import signal
import struct
import fcntl
import termios
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Runner(unittest.TestCase):
    def test_draws_changes_rate_and_takes_down(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner, anim = os.path.join(tmp, 'kitty-live'), os.path.join(tmp, 'anim')
            spirals = os.path.join(ROOT, 'animations', 'spirals')
            subprocess.run(['cc', '-O2', '-o', runner, os.path.join(ROOT, 'live', 'runner.c')], check=True)
            subprocess.run(['cc', '-O2', '-o', anim, os.path.join(spirals, 'main.c'),
                            os.path.join(spirals, 'spiral.c'), '-lm'], check=True)
            master, slave = pty.openpty()
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 30, 100, 1000, 600))
            said = bytearray()

            def drain():
                while True:
                    try:
                        data = os.read(master, 65536)
                    except OSError:
                        return
                    if not data:
                        return
                    said.extend(data)

            reader = threading.Thread(target=drain, daemon=True)
            reader.start()
            control, stats = os.path.join(tmp, 'control'), os.path.join(tmp, 'stats')
            process = subprocess.Popen([runner, '--tty', os.ttyname(slave), '--control', control,
                                        '--stats', stats, '--', anim])
            try:
                time.sleep(2.5)
                with open(stats) as f:
                    self.assertIn('"fps": 25', f.read())
                with open(control, 'w') as f:
                    f.write('fps 10\n')
                process.send_signal(signal.SIGHUP)
                time.sleep(4.2)
                with open(stats) as f:
                    self.assertIn('"fps": 10', f.read())
                process.send_signal(signal.SIGTERM)
                self.assertEqual(process.wait(timeout=5), 0)
                time.sleep(0.2)
            finally:
                if process.poll() is None:
                    process.kill()
            text = said.decode('latin-1')
            sent = set(re.findall(r'a=T,f=24,s=\d+,v=\d+,i=(\d+),', text))
            removed = set(re.findall(r'a=d,d=I,i=(\d+),', text))
            self.assertGreater(len(sent), 10)
            self.assertLessEqual(sent, removed)
            self.assertNotIn('t=d', text)
            os.close(slave)
            os.close(master)

    def test_live_py_starts_once_changes_rate_and_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            master, slave = pty.openpty()
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 30, 100, 1000, 600))

            def drain():
                try:
                    while os.read(master, 65536):
                        pass
                except OSError:
                    pass

            threading.Thread(target=drain, daemon=True).start()

            def live(*args):
                return subprocess.run(
                    [sys.executable, os.path.join(ROOT, 'scripts', 'live.py'), '--cache', tmp,
                     '--pid', str(os.getpid()), '--tty', os.ttyname(slave), *args],
                    capture_output=True, text=True, check=True, timeout=60).stdout.strip()

            try:
                self.assertEqual(live('start', 'spirals'), 'showing spirals')
                self.assertEqual(live('start', 'spirals'), 'already showing spirals')
                self.assertEqual(live('fps', '12'), 'refresh rate 12 fps')
                time.sleep(4.5)
                self.assertRegex(live('status'), r'spirals: 1[12](\.\d)? of 12 fps; refresh .*animation ')
            finally:
                self.assertEqual(live('stop'), 'stopped')
            self.assertEqual(live('status'), 'no live wallpaper is running')
            os.close(slave)
            os.close(master)


if __name__ == '__main__':
    unittest.main()
