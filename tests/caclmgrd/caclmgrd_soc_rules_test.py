import os
import sys
import swsscommon.swsscommon

from parameterized import parameterized
from sonic_py_common.general import load_module_from_source
from ipaddress import IPv4Address, IPv4Network
from unittest import TestCase, mock
from pyfakefs.fake_filesystem_unittest import patchfs

from .test_soc_rules_vectors import CACLMGRD_SOC_TEST_VECTOR, CACLMGRD_SOC_TEST_VECTOR_EMPTY
from tests.common.mock_configdb import MockConfigDb
from unittest.mock import MagicMock, patch

DBCONFIG_PATH = '/var/run/redis/sonic-db/database_config.json'

class TestCaclmgrdSoc(TestCase):
    """
        Test caclmgrd soc
    """
    def setUp(self):
        swsscommon.swsscommon.ConfigDBConnector = MockConfigDb
        test_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        modules_path = os.path.dirname(test_path)
        scripts_path = os.path.join(modules_path, "scripts")
        sys.path.insert(0, modules_path)
        caclmgrd_path = os.path.join(scripts_path, 'caclmgrd')
        self.caclmgrd = load_module_from_source('caclmgrd', caclmgrd_path)

    def make_soc_daemon(self, existing_rules=''):
        daemon = self.caclmgrd.ControlPlaneAclManager.__new__(self.caclmgrd.ControlPlaneAclManager)
        daemon._syslog = mock.Mock()
        daemon.DualToR = True
        daemon.iptables_cmd_ns_prefix = {'': [], 'asic0': ['ip', 'netns', 'exec', 'asic0']}
        daemon.log_warning = mock.Mock()
        daemon.run_commands_pipe = mock.Mock(return_value=existing_rules)
        return daemon

    @parameterized.expand([
        ('ipv6_only', False, [{'soc_ipv6': '2001:db8:1::3/128'}], ['ip6tables']),
        ('ipv6_soc_dual_stack_interfaces', True, [{'soc_ipv6': '2001:db8:1::3/128'}], ['ip6tables']),
        ('prefer_ipv4', True,
         [{'soc_ipv4': '192.0.2.3/32', 'soc_ipv6': '2001:db8:1::3/128'}], ['iptables']),
        ('mixed_ports', True,
         [{'soc_ipv4': '192.0.2.3/32'}, {'soc_ipv6': '2001:db8:1::3/128'}], ['iptables', 'ip6tables']),
        ('missing_soc', True, [{}], []),
        ('missing_selected_family', False,
         [{'soc_ipv4': '192.0.2.3/32', 'soc_ipv6': '2001:db8:1::3/128'}], []),
        ('invalid_ipv4_does_not_fall_back', True,
         [{'soc_ipv4': 'invalid', 'soc_ipv6': '2001:db8:1::3/128'}], []),
        ('empty_ipv4_does_not_fall_back', True,
         [{'soc_ipv4': '', 'soc_ipv6': '2001:db8:1::3/128'}], []),
        ('incorrect_ipv4_family', True, [{'soc_ipv4': '2001:db8:1::3/128'}], []),
        ('incorrect_ipv6_family', True, [{'soc_ipv6': '192.0.2.3/32'}], []),
        ('invalid_ipv6', True, [{'soc_ipv6': 'invalid'}], []),
        ('outside_vlan', False, [{'soc_ipv6': '2001:db8:2::3/128'}], []),
        ('active_standby', False,
         [{'soc_ipv6': '2001:db8:1::3/128', 'cable_type': 'active-standby'}], []),
    ])
    def test_soc_address_family_selection(self, name, ipv4_interfaces, ports, expected_tools):
        """Generate NAT for each port's selected family without requiring IPv4 for IPv6."""
        tables = {
            'LOOPBACK_INTERFACE': {('Loopback3', '2001:db8:3::1/128'): {}},
            'VLAN_INTERFACE': {('Vlan1000', '2001:db8:1::1/64'): {}},
            'MUX_CABLE': {
                'Ethernet{}'.format(index * 4): dict({'cable_type': 'active-active'}, **port)
                for index, port in enumerate(ports)
            },
        }
        if ipv4_interfaces:
            tables['LOOPBACK_INTERFACE'][('Loopback3', '10.1.0.38/32')] = {}
            tables['VLAN_INTERFACE'][('Vlan1000', '192.0.2.1/24')] = {}
        config_db = mock.Mock()
        config_db.get_table.side_effect = tables.get
        daemon = self.make_soc_daemon()
        for namespace, prefix in daemon.iptables_cmd_ns_prefix.items():
            with self.subTest(namespace=namespace):
                commands = daemon.generate_fwd_traffic_from_host_to_soc(namespace, config_db)
                self.assertTrue(all(command[:len(prefix)] == prefix for command in commands))
                commands = [command[len(prefix):] for command in commands]
                snat_commands = [command for command in commands if 'SNAT' in command]
                self.assertEqual([command[0] for command in snat_commands], expected_tools)
                for command in snat_commands:
                    expected = ('192.0.2.3', '192.0.2.1', '10.1.0.38') if command[0] == 'iptables' else (
                        '2001:db8:1::3', '2001:db8:1::1', '2001:db8:3::1')
                    self.assertEqual(tuple(command[command.index(option) + 1]
                                           for option in ('--destination', '--source', '--to-source')), expected)
                if 'ip6tables' not in expected_tools:
                    self.assertFalse(any(command[0] == 'ip6tables' for command in commands))

    @parameterized.expand([
        ('first_install', False, False, None),
        ('regenerate', True, True, None),
        ('restore_jump', True, False, None),
        ('missing_loopback', True, True, 'LOOPBACK_INTERFACE'),
        ('missing_vlan', True, True, 'VLAN_INTERFACE'),
        ('removed_soc', True, True, 'MUX_CABLE'),
        ('missing_loopback_first_install', False, False, 'LOOPBACK_INTERFACE'),
        ('missing_vlan_first_install', False, False, 'VLAN_INTERFACE'),
    ])
    def test_soc_ipv6_chain_lifecycle(self, name, chain_exists, jump_exists, missing_table):
        """Regenerate only the owned IPv6 chain, including when prerequisites disappear."""
        tables = {
            'LOOPBACK_INTERFACE': {('Loopback3', '2001:db8:3::1/128'): {}},
            'VLAN_INTERFACE': {('Vlan1000', '2001:db8:1::1/64'): {}},
            'MUX_CABLE': {'Ethernet0': {'cable_type': 'active-active', 'soc_ipv6': '2001:db8:1::3/128'}},
        }
        if missing_table:
            tables[missing_table] = {}
        config_db = mock.Mock()
        config_db.get_table.side_effect = tables.get
        existing_rules = '-P POSTROUTING ACCEPT\n-A POSTROUTING -o eth0 -j MASQUERADE\n'
        if chain_exists:
            existing_rules += '-N CACL_SOC\n-A CACL_SOC -d 2001:db8:1::4/128 -j SNAT --to-source 2001:db8:3::1\n'
        if jump_exists:
            existing_rules += '-A POSTROUTING -j CACL_SOC\n'
        daemon = self.make_soc_daemon(existing_rules)
        for namespace, prefix in daemon.iptables_cmd_ns_prefix.items():
            with self.subTest(namespace=namespace):
                commands = daemon.generate_fwd_traffic_from_host_to_soc(namespace, config_db)
                nat_prefix = prefix + ['ip6tables', '-t', 'nat']
                expected = []
                if chain_exists:
                    expected.append(nat_prefix + ['--flush', 'CACL_SOC'])
                if not missing_table:
                    if not chain_exists:
                        expected.append(nat_prefix + ['-N', 'CACL_SOC'])
                    if not jump_exists:
                        expected.append(nat_prefix + ['-A', 'POSTROUTING', '-j', 'CACL_SOC'])
                    expected.append(nat_prefix + [
                        '-A', 'CACL_SOC', '--destination', '2001:db8:1::3', '--source', '2001:db8:1::1',
                        '-j', 'SNAT', '--to-source', '2001:db8:3::1'])
                self.assertEqual(commands, expected)
                daemon.run_commands_pipe.assert_called_with(nat_prefix + ['-S'])

    def test_soc_non_dualtor(self):
        """Do not query or change NAT on non-DualToR systems."""
        daemon = self.make_soc_daemon()
        daemon.DualToR = False
        config_db = mock.Mock()
        self.assertEqual(daemon.generate_fwd_traffic_from_host_to_soc('', config_db), [])
        config_db.get_table.assert_not_called()
        daemon.run_commands_pipe.assert_not_called()

    @parameterized.expand(CACLMGRD_SOC_TEST_VECTOR)
    @patchfs
    @patch('caclmgrd.get_ipv4_networks_from_interface_table', MagicMock(return_value={IPv4Network('10.10.11.18/24', strict=False): IPv4Address('10.10.11.18') , IPv4Network('10.10.10.18/24', strict=False) : IPv4Address('10.10.10.18')  }))
    def test_caclmgrd_soc(self, test_name, test_data, fs):
        if not os.path.exists(DBCONFIG_PATH):
            fs.create_file(DBCONFIG_PATH) # fake database_config.json

        MockConfigDb.set_config_db(test_data["config_db"])

        with mock.patch("caclmgrd.ControlPlaneAclManager.run_commands_pipe", return_value='sonic'):
            with mock.patch("caclmgrd.subprocess") as mocked_subprocess:
                popen_mock = mock.Mock()
                popen_attrs = test_data["popen_attributes"]
                popen_mock.configure_mock(**popen_attrs)
                mocked_subprocess.Popen.return_value = popen_mock
                mocked_subprocess.PIPE = -1

                call_rc = test_data["call_rc"]
                mocked_subprocess.call.return_value = call_rc

                caclmgrd_daemon = self.caclmgrd.ControlPlaneAclManager("caclmgrd")
                caclmgrd_daemon.update_control_plane_nat_acls('', {}, MockConfigDb())
                mocked_subprocess.Popen.assert_has_calls(test_data["expected_subprocess_calls"], any_order=True)


    @parameterized.expand(CACLMGRD_SOC_TEST_VECTOR_EMPTY)
    @patchfs
    @patch('caclmgrd.get_ipv4_networks_from_interface_table', MagicMock(return_value=[]))
    def test_caclmgrd_soc_no_ips(self, test_name, test_data, fs):
        if not os.path.exists(DBCONFIG_PATH):
            fs.create_file(DBCONFIG_PATH) # fake database_config.json

        MockConfigDb.set_config_db(test_data["config_db"])

        with mock.patch("caclmgrd.ControlPlaneAclManager.run_commands_pipe", return_value='sonic'):
            with mock.patch("caclmgrd.subprocess") as mocked_subprocess:
                popen_mock = mock.Mock()
                popen_attrs = test_data["popen_attributes"]
                popen_mock.configure_mock(**popen_attrs)
                mocked_subprocess.Popen.return_value = popen_mock
                mocked_subprocess.PIPE = -1

                call_rc = test_data["call_rc"]
                mocked_subprocess.call.return_value = call_rc

                caclmgrd_daemon = self.caclmgrd.ControlPlaneAclManager("caclmgrd")
                caclmgrd_daemon.update_control_plane_nat_acls('', {}, MockConfigDb())
                mocked_subprocess.Popen.assert_has_calls(test_data["expected_subprocess_calls"], any_order=True)


    @parameterized.expand(CACLMGRD_SOC_TEST_VECTOR_EMPTY)
    @patchfs
    @patch('caclmgrd.get_ipv4_networks_from_interface_table', MagicMock(return_value={'10.10.10.10': '10.10.10.1'}))
    def test_caclmgrd_soc_ip_string(self, test_name, test_data, fs):
        if not os.path.exists(DBCONFIG_PATH):
            fs.create_file(DBCONFIG_PATH) # fake database_config.json

        MockConfigDb.set_config_db(test_data["config_db"])

        with mock.patch("caclmgrd.ControlPlaneAclManager.run_commands_pipe", return_value='sonic'):
            with mock.patch("caclmgrd.subprocess") as mocked_subprocess:
                popen_mock = mock.Mock()
                popen_attrs = test_data["popen_attributes"]
                popen_mock.configure_mock(**popen_attrs)
                mocked_subprocess.Popen.return_value = popen_mock
                mocked_subprocess.PIPE = -1

                call_rc = test_data["call_rc"]
                mocked_subprocess.call.return_value = call_rc

                caclmgrd_daemon = self.caclmgrd.ControlPlaneAclManager("caclmgrd")
                caclmgrd_daemon.update_control_plane_nat_acls('', {}, MockConfigDb())
                mocked_subprocess.Popen.assert_has_calls(test_data["expected_subprocess_calls"], any_order=True)


    @patchfs
    def test_get_ipv4_networks_from_interface_table(self, fs):
        if not os.path.exists(DBCONFIG_PATH):
            fs.create_file(DBCONFIG_PATH) # fake database_config.json

        table = {("Vlan1000","10.10.10.1/32"): "val"}
        ip_addr = self.caclmgrd.get_ipv4_networks_from_interface_table(table, "Vlan")

        assert (ip_addr == {IPv4Network('10.10.10.1/32'): IPv4Address('10.10.10.1')})
