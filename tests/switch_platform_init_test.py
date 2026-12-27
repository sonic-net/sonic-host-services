import builtins
import io
import os
import subprocess
import sys
import unittest
from unittest import mock


test_path = os.path.dirname(os.path.abspath(__file__))
sonic_host_service_path = os.path.dirname(test_path)
scripts_path = os.path.join(sonic_host_service_path, 'scripts')
sys.path.insert(0, scripts_path)

import switch_platform_init as ppi


class TestSwitchPlatformInit(unittest.TestCase):

  def setUp(self):
    patch = mock.patch.object(ppi, 'DBConnector')
    self.connector = patch.start()
    self.addCleanup(patch.stop)
    self.platform_api = mock.MagicMock()
    self.chassis = (
        self.platform_api.platform.Platform.return_value.get_chassis.return_value
    )
    self.chassis.get_all_components.return_value = []
    patch = mock.patch.dict(sys.modules, {'sonic_platform': self.platform_api})
    patch.start()
    self.addCleanup(patch.stop)

  def test_init_uses_three_explicit_native_socket_connections(self):
    ppi.SwitchPlatformInit()
    self.assertEqual(self.connector.call_args_list, [
        mock.call(name, 0, False, "", True)
        for name in ['CONFIG_DB', 'STATE_DB', 'APPL_STATE_DB']
    ])

  def test_native_connection_failure_stops_without_retrying_tcp(self):
    self.connector.side_effect = RuntimeError('selected writer credential is unavailable')
    with self.assertRaises(SystemExit) as result:
      ppi.SwitchPlatformInit()
    self.assertEqual(result.exception.code, 1)
    self.connector.assert_called_once_with('CONFIG_DB', 0, False, "", True)

  def test_primary_version_dict(self):
    platform = ppi.SwitchPlatformInit()
    platform.primary_version_dict = {
        'build_version': 'SONiC-OS-202311.0',
        'debian_version': '11.11',
        'kernel_version': '5.10.0-30-2-amd64',
        'asic_type': 'vs',
        'asic_subtype': 'vs',
        'commit_id': '44c7e0b3',
        'branch': 'HEAD',
        'release': '202311',
        'build_date': 'Sat May 17 00:08:15 UTC 2025',
        'build_number': '1234',
        'built_by': 'builder@sonic-host',
        'libswsscommon': '1.0.0',
        'sonic_utilities': '1.2.0',
        'sonic_os_version': '11',
    }
    self.assertEqual(
        platform.primary_version_dict['build_version'],
        'SONiC-OS-202311.0',
    )

  def test_available_network_stacks_with_same_current_and_next(self):
    platform = ppi.SwitchPlatformInit()
    platform.run_command = mock.MagicMock()
    platform.run_command.return_value = """
    Current: SONiC-OS-202311.0-44c7e0b3
    Next: SONiC-OS-202311.0-44c7e0b3
    Available:
    SONiC-OS-202311.0-44c7e0b3
    SONiC-OS-202311.1-44c7e0b3
    """
    expected_network_stacks = [
        '202311.0-44c7e0b3',
        '202311.1-44c7e0b3',
    ]
    self.assertCountEqual(
        platform.get_network_stacks(ppi.AVAILABLE), expected_network_stacks
    )
    self.assertCountEqual(
        platform.get_network_stacks(ppi.CURRENT),
        ['202311.0-44c7e0b3'],
    )
    self.assertCountEqual(
        platform.get_network_stacks(ppi.NEXT),
        ['202311.0-44c7e0b3'],
    )

  def test_available_network_stacks_with_different_current_and_next(self):
    platform = ppi.SwitchPlatformInit()
    platform.run_command = mock.MagicMock()
    platform.run_command.return_value = """
    Current: SONiC-OS-202311.0-44c7e0b3
    Available:
    SONiC-OS-202311.0-44c7e0b3
    """
    expected_network_stacks = [
        '202311.0-44c7e0b3',
    ]
    self.assertCountEqual(
        platform.get_network_stacks(ppi.AVAILABLE), expected_network_stacks
    )
    self.assertCountEqual(
        platform.get_network_stacks(ppi.CURRENT),
        ['202311.0-44c7e0b3'],
    )

  def test_write_chassis_info_paths(self):
    platform_init = ppi.SwitchPlatformInit()
    platform_init.primary_version_dict = {
        'build_version': 'SONiC-OS-202311.0',
    }
    platform_init.state_db = mock.MagicMock()
    platform_init.write_chassis_info_paths()
    platform_init.state_db.hset.assert_called_once_with(
        ppi.CHASSIS_INFO,
        ppi.FW_VERSION,
        'SONiC-OS-202311.0',
    )

  def test_populate_version_dictionary(self):
    file_name = os.path.join(test_path, 'test_data', 'test_file.txt')
    expected_dictionary = {
        'key1': 'value1',
        'key2': 'value2',
        'key3': 'value3',
    }
    with mock.patch.object(
        builtins, 'open', return_value=mock.MagicMock()
    ) as mock_open:
      mock_open.return_value.__enter__.return_value = [
          'key1: value1',
          'key2: value2',
          'key3: value3',
          'key4  value4',
      ]
      dictionary = ppi.SwitchPlatformInit().populate_version_dictionary(file_name)
      self.assertEqual(dictionary, expected_dictionary)

  def test_populate_version_dictionary_with_separator(self):
    file_name = os.path.join(test_path, 'test_data', 'test_file.txt')
    expected_dictionary = {
        'key1': 'value1',
        'key2': 'value2',
        'key3': 'value3',
    }
    with mock.patch.object(
        builtins, 'open', return_value=mock.MagicMock()
    ) as mock_open:
      mock_open.return_value.__enter__.return_value = [
          'key1=value1',
          'key2=value2',
          'key3=value3',
      ]
      dictionary = ppi.SwitchPlatformInit().populate_version_dictionary(
          file_name, '='
      )
      self.assertEqual(dictionary, expected_dictionary)

  @mock.patch(
      'switch_platform_init.SwitchPlatformInit.populate_version_dictionary',
      side_effect=ValueError,
  )
  def test_populate_version_dictionary_assert_value_error(self, mock_error):
    file_name = os.path.join(test_path, 'test_data', 'test_file.txt')
    with self.assertRaises(ValueError):
      ppi.SwitchPlatformInit().populate_version_dictionary(file_name)
    mock_error.assert_called_once()

  @mock.patch(
      'switch_platform_init.SwitchPlatformInit.populate_version_dictionary',
      side_effect=OSError,
  )
  def test_populate_version_dictionary_assert_os_error(self, mock_error):
    file_name = os.path.join(test_path, 'test_data', 'test_file.txt')
    with self.assertRaises(OSError):
      ppi.SwitchPlatformInit().populate_version_dictionary(file_name)
    mock_error.assert_called_once()

  def test_populate_version_dictionaries(self):
    platform = ppi.SwitchPlatformInit()
    platform.state_db = mock.MagicMock()
    platform.populate_version_dictionary = mock.MagicMock()
    platform.populate_version_dictionary.side_effect = [
        {},
        # {'image1': {'build_version': 'version1'}},
        {'build_version': 'version2'},
        {'build_version': 'version3'},
    ]
    platform.get_network_stacks = mock.MagicMock()
    platform.get_network_stacks.side_effect = [
        'image1',
        ['image1', 'image2', 'image3'],
    ]
    platform.run_command = mock.MagicMock()
    with mock.patch(
        'switch_platform_init.os.path.exists', return_value=True, autospec=True
    ):
      with mock.patch(
          'switch_platform_init.os.makedirs', autospec=True
      ) as mock_makedirs:
        with mock.patch(
            'switch_platform_init.shutil.rmtree', autospec=True
        ) as mock_rmtree:
          platform.populate_version_dictionaries()
          self.assertEqual(mock_makedirs.call_count, 2)
          self.assertEqual(
              platform.alternate_versions_dict,
              {
                  'image2': {'build_version': 'version2'},
                  'image3': {'build_version': 'version3'},
              },
          )
          platform.run_command.assert_has_calls([
              mock.call([
                  'unsquashfs',
                  '-n',
                  '-q',
                  '-f',
                  '-d',
                  ppi.SQUASHFS_EXTRACT_PATH,
                  f'/host/image-image2/fs.squashfs',
                  f'{ppi.VERSION_FILE}',
              ]),
              mock.call([
                  'unsquashfs',
                  '-n',
                  '-q',
                  '-f',
                  '-d',
                  ppi.SQUASHFS_EXTRACT_PATH,
                  f'/host/image-image3/fs.squashfs',
                  f'{ppi.VERSION_FILE}',
              ]),
          ])
          self.assertEqual(mock_rmtree.call_count, 2)

  def _assert_dmi_fallback(self, version):
    platform = ppi.SwitchPlatformInit()
    platform.state_db = mock.MagicMock()
    with mock.patch.object(
        builtins, 'open', mock.mock_open(read_data=f'{version}\n')
    ) as mock_open:
      platform.write_sw_bootloader_paths()
    mock_open.assert_called_once_with(ppi.BIOS_VERSION_FILE, 'r')
    platform.state_db.hset.assert_any_call(
        ppi.SW_COMP_INFO_BOOTLOADER, ppi.SOFTWARE_VERSION, version
    )

  def test_write_sw_bootloader_paths(self):
    self._assert_dmi_fallback('1.1.1')

  def test_write_sw_bootloader_paths_prefers_customized_platform_bios(self):
    onie = mock.Mock()
    onie.get_name.return_value = 'ONIE'
    bios = mock.Mock()
    bios.get_name.return_value = 'BIOS'
    bios.get_firmware_version.return_value = '0ACLH004_02.02.010_9600'
    self.chassis.get_all_components.return_value = [onie, bios]
    platform = ppi.SwitchPlatformInit()

    with mock.patch.object(builtins, 'open') as mock_open:
      platform.write_sw_bootloader_paths()

    platform.state_db.hset.assert_has_calls([
        mock.call(ppi.SW_COMP_INFO_BOOTLOADER, ppi.NAME, ppi.BOOT_LOADER_LC),
        mock.call(ppi.SW_COMP_INFO_BOOTLOADER, ppi.PARENT, ppi.CHASSIS),
        mock.call(
            ppi.SW_COMP_INFO_BOOTLOADER,
            ppi.SOFTWARE_VERSION,
            '0ACLH004_02.02.010_9600',
        ),
        mock.call(ppi.SW_COMP_INFO_BOOTLOADER, ppi.TYPE, ppi.BOOT_LOADER_UC),
    ])
    mock_open.assert_not_called()
    onie.get_firmware_version.assert_not_called()

  def test_write_sw_bootloader_paths_without_platform_api(self):
    with mock.patch.dict(sys.modules, {'sonic_platform': None}):
      self._assert_dmi_fallback('5.11')

  def test_write_sw_bootloader_paths_without_platform_bios_version(self):
    bios = mock.Mock()
    bios.get_name.return_value = 'BIOS'
    self.chassis.get_all_components.return_value = [bios]
    for version in (None, '', 'N/A'):
      with self.subTest(version=version):
        bios.get_firmware_version.return_value = version
        self._assert_dmi_fallback('5.11')

  def test_write_sw_bootloader_paths_platform_bios_error(self):
    bios = mock.Mock()
    bios.get_name.return_value = 'BIOS'
    self.chassis.get_all_components.return_value = [bios]
    for error in (NotImplementedError, RuntimeError, OSError):
      with self.subTest(error=error):
        bios.get_firmware_version.side_effect = error('BIOS unavailable')
        self._assert_dmi_fallback('5.11')

  def test_write_sw_bootloader_paths_without_dmi(self):
    # The kernel does not create the DMI sysfs entries when the firmware does
    # not populate the SMBIOS tables.
    platform = ppi.SwitchPlatformInit()
    platform.state_db = mock.MagicMock()
    with mock.patch.object(
        builtins,
        'open',
        side_effect=FileNotFoundError(2, 'No such file or directory'),
    ):
      platform.write_sw_bootloader_paths()
    platform.state_db.hset.assert_has_calls([
        mock.call(ppi.SW_COMP_INFO_BOOTLOADER, ppi.NAME, ppi.BOOT_LOADER_LC),
        mock.call(ppi.SW_COMP_INFO_BOOTLOADER, ppi.PARENT, ppi.CHASSIS),
        mock.call(
            ppi.SW_COMP_INFO_BOOTLOADER,
            ppi.SOFTWARE_VERSION,
            ppi.NOT_APPLICABLE,
        ),
        mock.call(ppi.SW_COMP_INFO_BOOTLOADER, ppi.TYPE, ppi.BOOT_LOADER_UC),
    ])

  def test_get_bios_version_empty(self):
    platform = ppi.SwitchPlatformInit()
    with mock.patch.object(builtins, 'open', mock.mock_open(read_data='\n')):
      self.assertEqual(platform.get_bios_version(), ppi.NOT_APPLICABLE)

  def test_write_sw_network_stack_paths(self):
    platform = ppi.SwitchPlatformInit()
    platform.primary_version_dict = {
        'build_version': 'switch_primary_version',
    }
    platform.alternate_versions_dict = {
        'image1': {'build_version': 'switch_alternate_version'}
    }
    platform.state_db = mock.MagicMock()
    platform.write_sw_network_stack_paths()
    platform.state_db.hset.assert_any_call(
        ppi.SW_COMP_INFO_STACK0, ppi.OPER_STATUS, ppi.ACTIVE
    )
    platform.state_db.hset.assert_any_call(
        ppi.SW_COMP_INFO_STACK0, ppi.SOFTWARE_VERSION, 'switch_primary_version'
    )
    platform.state_db.hset.assert_any_call(
        'SW_COMP_INFO|network_stack1', ppi.OPER_STATUS, ppi.INACTIVE
    )
    platform.state_db.hset.assert_any_call(
        'SW_COMP_INFO|network_stack1',
        ppi.SOFTWARE_VERSION,
        'switch_alternate_version',
    )

  def test_write_sw_network_stack_paths_no_build_version(self):
    platform = ppi.SwitchPlatformInit()
    platform.primary_version_dict = {
        'not_build_version': 'some_verson',
    }
    platform.alternate_versions_dict = {
        'image1': {'not_build_version': 'some_verson'}
    }
    platform.state_db = mock.MagicMock()
    ppi.logger.error = mock.MagicMock()
    platform.write_sw_network_stack_paths()
    ppi.logger.error.assert_has_calls([
        mock.call(f"Unable to find 'build_version' in {ppi.VERSION_FILE}"),
        mock.call(
            f"Unable to find 'build_version' in image1:{ppi.VERSION_FILE}"
        ),
    ])

  def test_write_sw_os_paths(self):
    platform = ppi.SwitchPlatformInit()
    platform.primary_version_dict = {
        'build_version': 'switch_primary_version',
        'kernel_version': '5.10.0-30-2-amd64',
    }
    platform.alternate_versions_dict = {
        'image1': {
            'build_version': 'switch_alternate_version',
            'kernel_version': '5.09.0-30-2-amd64',
        }
    }
    platform.state_db = mock.MagicMock()
    platform.write_sw_os_paths()
    platform.state_db.hset.assert_any_call(
        ppi.SW_COMP_INFO_OS0, ppi.SOFTWARE_VERSION, '5.10.0-30-2-amd64'
    )
    platform.state_db.hset.assert_any_call(
        ppi.SW_COMP_INFO_OS0, ppi.OPER_STATUS, ppi.ACTIVE
    )
    platform.state_db.hset.assert_any_call(
        'SW_COMP_INFO|os1', ppi.SOFTWARE_VERSION, '5.09.0-30-2-amd64'
    )
    platform.state_db.hset.assert_any_call(
        'SW_COMP_INFO|os1', ppi.OPER_STATUS, ppi.INACTIVE
    )

  def test_write_sw_os_paths_no_kernel_version(self):
    platform = ppi.SwitchPlatformInit()
    platform.primary_version_dict = {
        'no_kernel_version': 'no_version',
    }
    platform.alternate_versions_dict = {
        'image1': {
            'no_kernel_version': 'no_version',
        }
    }
    platform.state_db = mock.MagicMock()
    ppi.logger.error = mock.MagicMock()
    platform.write_sw_os_paths()
    ppi.logger.error.assert_has_calls([
        mock.call(f"Unable to find '{ppi.KERNEL}' in {ppi.VERSION_FILE}"),
        mock.call(
            f"Unable to find image1:{ppi.VERSION_FILE} or '{ppi.KERNEL}' in"
            f' image1:{ppi.VERSION_FILE}'
        ),
    ])

  def test_write_system_paths(self):
    platform = ppi.SwitchPlatformInit()
    platform.state_db = mock.MagicMock()
    with mock.patch.object(
        builtins, 'open', return_value=mock.MagicMock()
    ) as mock_open:
      mock_file = io.StringIO("""
          Syslog config file
          Some string Target="1.2.3.4" Some other string
          Syslog config file
          Some string Target="1.2.3.5" Some other string
      """)
      mock_open.return_value.__enter__.return_value = mock_file
      platform.write_system_paths()
      platform.state_db.hset.assert_has_calls([
          mock.call(f"{ppi.SYSLOG_SERVER}|{'1.2.3.4'}", ppi.HOST, '1.2.3.4'),
          mock.call(f"{ppi.SYSLOG_SERVER}|{'1.2.3.5'}", ppi.HOST, '1.2.3.5'),
      ])

  def test_write_system_paths_no_ip(self):
    platform = ppi.SwitchPlatformInit()
    platform.state_db = mock.MagicMock()
    with mock.patch.object(
        builtins, 'open', return_value=mock.MagicMock()
    ) as mock_open:
      mock_file = io.StringIO("""
          Syslog config file
          No IP address
      """)
      mock_open.return_value.__enter__.return_value = mock_file
      ppi.logger.error = mock.MagicMock()
      platform.write_system_paths()
      ppi.logger.error.assert_called_once_with(
          f'Unable to find IP address in {ppi.SYSLOG_CONF} file. Unable to'
          ' extract IP address from line'
      )

  @mock.patch(
      'switch_platform_init.SwitchPlatformInit.write_system_paths',
      side_effect=OSError,
  )
  def test_write_system_path_assert_os_error(self, mock_error):
    with self.assertRaises(OSError):
      ppi.SwitchPlatformInit().write_system_paths()
    mock_error.assert_called_once()

  def test_get_network_name(self):
    platform = ppi.SwitchPlatformInit()
    platform.run_command = mock.MagicMock()
    expected_network_name = 'switch1.example.com'
    platform.run_command.return_value = 'switch1.example.com'
    self.assertEqual(platform.get_network_name(), expected_network_name)

  def test_write_host_paths(self):
    platform = ppi.SwitchPlatformInit()
    platform.config_db = mock.MagicMock()
    platform.state_db = mock.MagicMock()
    platform.get_network_name = mock.MagicMock()
    platform.get_network_name.return_value = 'switch1.example.com'
    platform.config_db.hget.return_value = 'switch1.example.com'
    platform.write_host_paths()
    self.assertEqual(platform.network_name, 'switch1.example.com')
    platform.state_db.hset.assert_has_calls([
        mock.call(ppi.HOST_STATS, ppi.HOSTNAME, platform.network_name),
        mock.call(
            ppi.CHASSIS_INFO, ppi.FULLY_QUALIFIED_NAME, platform.network_name
        ),
    ])

  def test_write_cpu_path(self):
    platform = ppi.SwitchPlatformInit()
    platform.appl_state_db = mock.MagicMock()
    platform.write_cpu_path_appl_state_db()
    platform.appl_state_db.hset.assert_called_once_with(
        ppi.PORT_TABLE_CPU, 'NULL', 'NULL'
    )

  def test_write_switchinit_done(self):
    platform = ppi.SwitchPlatformInit()
    platform.state_db = mock.MagicMock()
    platform.write_switchinit_done()
    platform.state_db.hset.assert_called_once_with(
        ppi.SWITCH_PLATFORM_INIT_TBL,
        ppi.SWITCH_PLATFORM_READY,
        ppi.SWITCH_PLATFORM_READY,
    )

  def test_main_on_platform_without_dmi(self):
    # Regression: on platforms without DMI the BIOS version could not be read,
    # main() raised and SWITCH_PLATFORM_INIT|ready was never written.
    db = self.connector.return_value
    real_open = builtins.open

    def fake_open(file, *args, **kwargs):
      if file == ppi.BIOS_VERSION_FILE:
        raise FileNotFoundError(2, 'No such file or directory', file)
      return real_open(file, *args, **kwargs)

    def fake_run_command(command):
      if command == ['sonic-installer', 'list']:
        return (
            'Current: SONiC-OS-image1\n'
            'Next: SONiC-OS-image1\n'
            'Available:\n'
            'SONiC-OS-image1\n'
        )
      # Reproduce the original failure if the fallback reverts to cat.
      if command == ['cat', ppi.BIOS_VERSION_FILE]:
        raise subprocess.CalledProcessError(1, command)
      raise AssertionError(f'Unexpected command: {command}')

    with mock.patch.object(
        builtins, 'open', side_effect=fake_open
    ), mock.patch.object(
        ppi.SwitchPlatformInit, 'run_command', side_effect=fake_run_command
    ):
      ppi.main()
    db.hset.assert_any_call(
        ppi.SW_COMP_INFO_BOOTLOADER, ppi.SOFTWARE_VERSION, ppi.NOT_APPLICABLE
    )
    db.hset.assert_any_call(
        ppi.SWITCH_PLATFORM_INIT_TBL,
        ppi.SWITCH_PLATFORM_READY,
        ppi.SWITCH_PLATFORM_READY,
    )


if __name__ == '__main__':
  unittest.main(verbosity=2)
