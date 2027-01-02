import unittest
from types import SimpleNamespace
from unittest.mock import patch

from agent import filesystem_usage


class FilesystemTests(unittest.TestCase):
    def setUp(self):
        self.storage = {'key': 'storage', 'label': 'MAIN DATA', 'total_bytes': 1000000}
        self.backup = {'key': 'backup', 'label': 'BACKUP', 'total_bytes': 2000000}
        self.old_root = {'key': 'root', 'label': 'SYSTEM ROOT', 'total_bytes': 1000000}
        self.stats = patch('agent.os.statvfs', return_value=SimpleNamespace(
            f_bavail=200, f_blocks=1000, f_frsize=1024))
        self.stats.start()
        self.addCleanup(self.stats.stop)

    @patch('agent.os.stat', return_value=SimpleNamespace(st_dev=1))
    def test_shared_root_and_data_are_one_volume_without_adding_capacities(self, stat):
        disks, available = filesystem_usage([self.storage, self.backup, self.old_root])
        self.assertEqual(disks, [
            {'key': 'root', 'label': 'SYSTEM / DATA', 'total_bytes': 1024000,
             'used_bytes': 819200, 'percent': 80.0}, self.backup])
        self.assertEqual(available, 204800)
        self.assertEqual(self.storage['label'], 'MAIN DATA')

    @patch('agent.os.stat', side_effect=lambda path: SimpleNamespace(
        st_dev=2 if path == '/srv/storage' else 1))
    def test_separate_data_partition_keeps_its_own_row(self, stat):
        disks, _ = filesystem_usage([self.storage, self.backup, self.old_root])
        self.assertEqual([disk['key'] for disk in disks], ['storage', 'backup', 'root'])
        self.assertEqual(disks[-1]['label'], 'SYSTEM ROOT')
        self.assertIs(disks[0], self.storage)

    @patch('agent.os.stat', side_effect=FileNotFoundError)
    def test_unknown_mount_does_not_hide_the_existing_data_volume(self, stat):
        disks, _ = filesystem_usage([self.storage, self.backup])
        self.assertEqual([disk['key'] for disk in disks], ['storage', 'backup', 'root'])


if __name__ == '__main__':
    unittest.main()
