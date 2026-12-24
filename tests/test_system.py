"""The system widget: reading how much memory is in use."""

import importlib.util
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location('system', os.path.join(ROOT, 'widgets', 'system', 'widget.py'))
system = importlib.util.module_from_spec(spec)
spec.loader.exec_module(system)


class Memory(unittest.TestCase):
    def test_vm_stat(self):
        report = ('Mach Virtual Memory Statistics: (page size of 16384 bytes)\n'
                  'Pages free:                 100.\n'
                  'Pages wired down:            20.\n'
                  'Pages purgeable:              5.\n'
                  'Anonymous pages:             50.\n'
                  'Pages occupied by compressor: 10.\n')
        self.assertEqual(system.vm_stat_used(report), 16384 * 75)
        self.assertIsNone(system.vm_stat_used('nothing'))

    def test_meminfo(self):
        self.assertEqual(system.meminfo_share('MemTotal: 1000 kB\nMemAvailable: 250 kB\n'), 0.75)
        self.assertIsNone(system.meminfo_share(''))


if __name__ == '__main__':
    unittest.main()
