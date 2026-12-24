"""The hours widget: its log, its totals, and that the log is part of the repo."""

import datetime as dt
import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location('hours', os.path.join(ROOT, 'widgets', 'hours', 'widget.py'))
hours = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hours)


def at(text):
    return dt.datetime.fromisoformat(text).astimezone()


class Hours(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.log = hours.log_path(self.folder)

    def git(self, *args):
        return subprocess.run(['git', '-C', self.folder, *args], capture_output=True, text=True, check=True).stdout

    def test_in_and_out(self):
        self.assertEqual(hours.clock(self.folder, 'out', at('2026-12-02T08:00')), 'Not clocked in. Say "clock in".')
        self.assertEqual(hours.clock(self.folder, 'in', at('2026-12-02T09:00')), 'Clocked in at 09:00.')
        self.assertEqual(hours.clock(self.folder, 'in', at('2026-12-02T09:30')), 'Already clocked in since 09:00.')
        self.assertEqual(hours.clock(self.folder, 'out', at('2026-12-02T10:30')),
                         'Clocked out after 1h 30m; 1h 30m today.')
        self.assertEqual(len(hours.read(self.log)), 1)

    def test_report_totals_week_and_month(self):
        for start, end in (('2026-11-30T09:00', '2026-11-30T10:00'),    # this week, last month
                           ('2026-12-01T23:00', '2026-12-02T01:00'),    # over midnight
                           ('2026-12-10T09:00', '2026-12-10T12:00')):   # this month, next week
            hours.clock(self.folder, 'in', at(start))
            hours.clock(self.folder, 'out', at(end))
        hours.clock(self.folder, 'in', at('2026-12-03T09:00'))  # still running
        week, month = hours.report(self.folder, at('2026-12-03T09:30'))['periods']
        self.assertEqual(week['total'], '3h 30m  (3.50 h)')
        self.assertEqual([day for day, _ in week['days']], ['Mon 30 Nov', 'Tue 01 Dec', 'Wed 02 Dec', 'Thu 03 Dec'])
        self.assertEqual(month['total'], '5h 30m  (5.50 h)')

    def test_icon_says_clocked_in_or_out(self):
        hours.clock(self.folder, 'in', at('2026-12-02T09:00'))
        self.assertIn('🟢', hours.svg(self.folder, at('2026-12-02T09:20')))
        hours.clock(self.folder, 'out', at('2026-12-02T10:00'))
        self.assertIn('⚫', hours.svg(self.folder, at('2026-12-02T10:20')))

    def test_log_is_listed_in_claudeignore_once(self):
        with open(os.path.join(self.folder, '.claudeignore'), 'w') as f:
            f.write('node_modules')
        hours.clock(self.folder, 'in', at('2026-12-02T09:00'))
        hours.clock(self.folder, 'out', at('2026-12-02T10:00'))
        with open(os.path.join(self.folder, '.claudeignore')) as f:
            self.assertEqual(f.read(), 'node_modules\n/.kitty-hours/*.csv\n')

    def test_widget_line(self):
        line = lambda text: hours.line(self.folder, at(text))
        self.assertEqual(line('2026-12-02T08:00'), 'nothing clocked yet')
        hours.clock(self.folder, 'in', at('2026-12-02T09:00'))
        self.assertEqual(line('2026-12-02T09:20'), 'clocking today: 20m')
        hours.clock(self.folder, 'out', at('2026-12-02T10:30'))
        self.assertEqual(line('2026-12-02T18:00'), 'clocked today 1h 30m')
        self.assertEqual(line('2026-12-03T08:00'), 'Clocked last time 1 day ago')
        self.assertEqual(line('2026-12-05T08:00'), 'Clocked last time 3 days ago')

    def test_bad_lines_are_kept_and_reported(self):
        os.makedirs(os.path.dirname(self.log))
        with open(self.log, 'w') as f:
            f.write('start,end\nnot a time,\n')
        hours.clock(self.folder, 'in', at('2026-12-02T09:00'))
        report = hours.report(self.folder, at('2026-12-03T09:00'))
        self.assertIn('not a time,', hours.read(self.log))
        self.assertEqual(len(report['notes']), 2)  # forgotten clock out, unreadable line

    @unittest.skipIf(shutil.which('git') is None, 'needs git')
    def test_log_is_part_of_the_repo_with_a_readme_for_agents(self):
        self.git('init', '-q')
        self.git('config', 'user.name', 'Dana Levi')
        hours.clock(self.folder, 'in', at('2026-12-02T09:00'))
        self.assertEqual(self.git('status', '--porcelain', '--untracked-files=all').split(),
                         ['??', '.claudeignore', '??', '.kitty-hours/README.md', '??', '.kitty-hours/dana-levi.csv'])
        # Another person's clock is their own.
        self.git('config', 'user.name', 'Noa')
        self.assertEqual(hours.clock(self.folder, 'out', at('2026-12-02T10:00')), 'Not clocked in. Say "clock in".')

    @unittest.skipIf(shutil.which('git') is None, 'needs git')
    def test_an_old_log_is_moved_and_no_longer_hidden(self):
        self.git('init', '-q')
        self.git('config', 'user.name', 'Dana')
        exclude = os.path.join(self.folder, '.git', 'info', 'exclude')
        os.makedirs(os.path.dirname(exclude), exist_ok=True)
        for path, text in ((exclude, '*.tmp\n/.kitty-hours.csv\n'),
                           (os.path.join(self.folder, '.claudeignore'), '/.kitty-hours.csv\n'),
                           (os.path.join(self.folder, hours.OLD), 'start,end\n2026-12-02T09:00:00+00:00,\n')):
            with open(path, 'w') as f:
                f.write(text)
        self.assertIn('clocking today', hours.line(self.folder, at('2026-12-02T12:00')))
        self.assertFalse(os.path.exists(os.path.join(self.folder, hours.OLD)))
        with open(exclude) as f:
            self.assertEqual(f.read(), '*.tmp\n')
        with open(os.path.join(self.folder, '.claudeignore')) as f:
            self.assertEqual(f.read(), '/.kitty-hours/*.csv\n')
        self.assertIn('.kitty-hours/dana.csv', self.git('status', '--porcelain', '--untracked-files=all'))

    def test_a_linked_log_is_left_alone(self):
        target = os.path.join(self.folder, 'target')
        os.makedirs(os.path.dirname(self.log))
        os.symlink(target, self.log)
        with self.assertRaises(SystemExit):
            hours.clock(self.folder, 'in', at('2026-12-02T09:00'))
        self.assertFalse(os.path.exists(target))


if __name__ == '__main__':
    unittest.main()
