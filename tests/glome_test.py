import filecmp
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock

test_path = os.path.dirname(os.path.abspath(__file__))
sonic_host_service_path = os.path.dirname(test_path)
host_modules_path = os.path.join(sonic_host_service_path, 'host_modules')
sys.path.append(host_modules_path)

import glome


class TestGlome(unittest.TestCase):

  payload = '[service]\nkey = key\nkey-version = 1\nurl-prefix = url_prefix\n\n'

  @classmethod
  def setUpClass(cls):
    with mock.patch('glome.Glome.__init__', return_value=None):
      cls.glome_module = glome.Glome(glome.MOD_NAME)

  def setUp(self):
    directory = tempfile.TemporaryDirectory()
    self.addCleanup(directory.cleanup)
    self.glome_file = tempfile.NamedTemporaryFile(
        mode='w+', dir=directory.name, delete=False
    )
    self.glome_backup_file = tempfile.NamedTemporaryFile(
        mode='w+', dir=directory.name, delete=False
    )
    glome.Glome._GLOME_PATH = self.glome_file.name
    self.active = Path(self.glome_file.name)
    glome.Glome._GLOME_BACKUP_PATH = self.glome_backup_file.name

  def tearDown(self):
    self.glome_file.close()
    self.glome_backup_file.close()

  def _get_json_payload(self, enabled=True):
    if enabled:
      return (
          '{"enabled": true, "key": "key", "key_version": 1, "url_prefix":'
          ' "url_prefix"}'
      )
    else:
      return '{"enabled": false}'

  def test_push_config_checkpoint_copy(self):
    self.glome_file.write(self.payload)
    self.glome_file.flush()
    result = self.glome_module.push_config(self._get_json_payload())
    self.assertTrue(
        filecmp.cmp(glome.Glome._GLOME_PATH, glome.Glome._GLOME_BACKUP_PATH)
    )
    self.assertEqual(result[0], 0)

  def test_push_config_checkpoint_remove(self):
    os.remove(self.glome_file.name)
    result = self.glome_module.push_config(self._get_json_payload())
    self.assertFalse(os.path.exists(glome.Glome._GLOME_BACKUP_PATH))
    self.assertEqual(result[0], 0)

  def test_push_config_checkpoint_noop(self):
    os.remove(self.glome_file.name)
    os.remove(self.glome_backup_file.name)
    result = self.glome_module.push_config(self._get_json_payload())
    self.assertEqual(result[0], 0)

  def test_push_config_disabled_file_removed(self):
    result = self.glome_module.push_config(self._get_json_payload(False))
    self.assertEqual(result[0], 0)
    self.assertFalse(os.path.exists(glome.Glome._GLOME_PATH))

  def test_push_config_disabled_file_noop(self):
    result = self.glome_module.push_config(self._get_json_payload(False))
    self.assertEqual(result[0], 0)
    self.assertFalse(os.path.exists(glome.Glome._GLOME_PATH))

  def test_push_config_enabled(self):
    result = self.glome_module.push_config(self._get_json_payload())
    self.assertEqual(result[0], 0)
    with open(glome.Glome._GLOME_PATH, 'r') as f:
      self.assertEqual(f.read(), self.payload)
      self.assertEqual(stat.S_IMODE(os.fstat(f.fileno()).st_mode), 0o600)

  def test_failed_write_preserves_active_config(self):
    def fail_after_partial_write(stream):
      stream.write('partial config')
      raise OSError('write failed')

    self.active.write_text('previous config')
    before = set(self.active.parent.iterdir())
    with mock.patch('glome.configparser.ConfigParser.write',
                    side_effect=fail_after_partial_write):
      result = self.glome_module.push_config(self._get_json_payload())
    self.assertNotEqual(result[0], 0)
    self.assertEqual(self.active.read_text(), 'previous config')
    self.assertEqual(set(self.active.parent.iterdir()), before)

  def test_failed_permissions_leave_first_push_unconfigured(self):
    self.active.unlink()
    # Fail either form of chmod, including the original in-place write.
    with mock.patch('glome.os.chmod', side_effect=PermissionError), \
         mock.patch('glome.os.fchmod', side_effect=PermissionError):
      result = self.glome_module.push_config(self._get_json_payload())
    self.assertNotEqual(result[0], 0)
    self.assertEqual(list(self.active.parent.iterdir()), [])

  def test_failed_replace_leaves_first_push_unconfigured(self):
    self.active.unlink()
    with mock.patch('glome.os.replace', side_effect=PermissionError):
      result = self.glome_module.push_config(self._get_json_payload())
    self.assertNotEqual(result[0], 0)
    self.assertEqual(list(self.active.parent.iterdir()), [])

  def test_cleanup_failure_preserves_replace_error(self):
    self.active.write_text('previous config')
    cleanup_error = PermissionError('cleanup denied')
    with mock.patch('glome.os.replace', side_effect=OSError('replace failed')), \
         mock.patch('glome.os.remove', side_effect=cleanup_error) as remove, \
         self.assertLogs('glome', level='WARNING') as logs:
      result = self.glome_module.push_config(self._get_json_payload())
    remove.assert_called_once()
    self.assertEqual(result[0], 2)
    self.assertIn('replace failed', result[1])
    self.assertNotIn('cleanup denied', result[1])
    self.assertTrue(any('cleanup denied' in msg for msg in logs.output))
    self.assertEqual(self.active.read_text(), 'previous config')

  def test_failed_backup_preserves_active_config(self):
    self.active.write_text('previous config')
    with mock.patch('glome.shutil.copy', side_effect=PermissionError):
      result = self.glome_module.push_config(self._get_json_payload())
    self.assertNotEqual(result[0], 0)
    self.assertEqual(self.active.read_text(), 'previous config')

  def test_restore_first_push(self):
    self.active.unlink()
    result = self.glome_module.push_config(self._get_json_payload())
    self.assertEqual(result[0], 0)
    self.assertTrue(self.active.exists())
    self.assertEqual(self.glome_module.restore_checkpoint()[0], 0)
    self.assertFalse(self.active.exists())

  def test_restore_after_disable(self):
    self.active.write_text(self.payload)
    request = self._get_json_payload(enabled=False)
    self.assertEqual(self.glome_module.push_config(request)[0], 0)
    self.assertFalse(self.active.exists())
    self.assertEqual(self.glome_module.restore_checkpoint()[0], 0)
    self.assertEqual(self.active.read_text(), self.payload)

  def test_push_config_error(self):
    result = self.glome_module.push_config('invalid json')
    self.assertNotEqual(result[0], 0)

    with mock.patch('glome.os.path.exists', mock.MagicMock(return_value=True)):
      with mock.patch('glome.shutil') as mock_shutil:
        mock_shutil.copy.side_effect = PermissionError
        result = self.glome_module.push_config(self._get_json_payload())
        self.assertNotEqual(result[0], 0)

    with mock.patch('glome.os.path.exists', mock.MagicMock(return_value=False)):
      with mock.patch('glome.os.remove') as mock_remove:
        mock_remove.side_effect = OSError
        result = self.glome_module.push_config(self._get_json_payload())
        self.assertNotEqual(result[0], 0)

  def test_restore_checkpoint_noop(self):
    os.remove(self.glome_backup_file.name)
    os.remove(self.glome_file.name)
    result = self.glome_module.restore_checkpoint()
    self.assertEqual(result[0], 0)

  def test_restore_checkpoint_copy(self):
    self.glome_backup_file.write(self.payload)
    self.glome_backup_file.flush()
    result = self.glome_module.restore_checkpoint()
    self.assertTrue(
        filecmp.cmp(glome.Glome._GLOME_PATH, glome.Glome._GLOME_BACKUP_PATH)
    )
    self.assertEqual(result[0], 0)

  def test_restore_checkpoint_remove(self):
    os.remove(self.glome_backup_file.name)
    result = self.glome_module.restore_checkpoint()
    self.assertFalse(os.path.exists(glome.Glome._GLOME_PATH))
    self.assertEqual(result[0], 0)

  def test_restore_checkpoint_error(self):
    with mock.patch('glome.os.path.exists', mock.MagicMock(return_value=True)):
      with mock.patch('glome.shutil') as mock_shutil:
        mock_shutil.copy.side_effect = PermissionError
        result = self.glome_module.restore_checkpoint()
        self.assertNotEqual(result[0], 0)

    with mock.patch('glome.os.path.exists', mock.MagicMock(return_value=False)):
      with mock.patch('glome.os.remove') as mock_remove:
        mock_remove.side_effect = OSError
        result = self.glome_module.restore_checkpoint()
        self.assertNotEqual(result[0], 0)
