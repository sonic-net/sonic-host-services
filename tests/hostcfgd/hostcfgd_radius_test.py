import importlib.machinery
import importlib.util
import copy
import filecmp
import shutil
import os
import sys
from swsscommon import swsscommon

from parameterized import parameterized
from unittest import TestCase, mock
from tests.hostcfgd.test_radius_vectors import HOSTCFGD_TEST_RADIUS_VECTOR
from tests.common.mock_configdb import MockConfigDb, MockDBConnector
from tests.common.mock_restart_waiter import MockRestartWaiter
from sonic_py_common.general import getstatusoutput_noshell


test_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
modules_path = os.path.dirname(test_path)
scripts_path = os.path.join(modules_path, "scripts")
templates_path = os.path.join(modules_path, "data/templates")
output_path = os.path.join(test_path, "hostcfgd/output")
sample_output_path = os.path.join(test_path, "hostcfgd/sample_output")
sys.path.insert(0, modules_path)

# Load the file under test
hostcfgd_path = os.path.join(scripts_path, 'hostcfgd')
loader = importlib.machinery.SourceFileLoader('hostcfgd', hostcfgd_path)
spec = importlib.util.spec_from_loader(loader.name, loader)
hostcfgd = importlib.util.module_from_spec(spec)
loader.exec_module(hostcfgd)
sys.modules['hostcfgd'] = hostcfgd

# Mock swsscommon classes
hostcfgd.ConfigDBConnector = MockConfigDb
hostcfgd.DBConnector = MockDBConnector
hostcfgd.Table = mock.Mock()
hostcfgd.swsscommon.RestartWaiter = MockRestartWaiter


class TestHostcfgdRADIUS(TestCase):
    """
        Test hostcfd daemon - RADIUS
    """
    def run_diff(self, file1, file2):
        _, output = getstatusoutput_noshell(['diff', '-ur', file1, file2])
        return output

    @parameterized.expand([
        ('global_source', 'handle_radius_source_intf_ip_chg',
         ('Ethernet0', '192.0.2.1/24'), {'src_intf': 'Ethernet0'},
         [{}, {}], True),
        ('server_source', 'handle_radius_source_intf_ip_chg',
         ('Ethernet0', '192.0.2.1/24'), {},
         [{'src_intf': 'Ethernet0'}, {'src_intf': 'Ethernet4'}], True),
        ('unrelated_source', 'handle_radius_source_intf_ip_chg',
         ('Ethernet8', '192.0.2.1/24'), {'src_intf': 'Ethernet0'},
         [{'src_intf': 'Ethernet4'}, {}], False),
        ('no_source', 'handle_radius_source_intf_ip_chg',
         ('Ethernet0', '192.0.2.1/24'), {}, [{}, {}], False),
        ('empty_servers', 'handle_radius_source_intf_ip_chg',
         ('Ethernet0', '192.0.2.1/24'), {}, [], False),
        ('default_nas', 'handle_radius_nas_ip_chg',
         'eth0', {}, [{}, {}], True),
        ('mixed_nas', 'handle_radius_nas_ip_chg',
         'eth0', {}, [{'nas_ip': '192.0.2.10'}, {}], True),
        ('global_nas', 'handle_radius_nas_ip_chg',
         'eth0', {'nas_ip': '192.0.2.10'}, [{}, {}], False),
        ('server_nas', 'handle_radius_nas_ip_chg',
         'eth0', {}, [{'nas_ip': '192.0.2.10'},
                      {'nas_ip': '192.0.2.11'}], False),
        ('empty_nas_servers', 'handle_radius_nas_ip_chg',
         'eth0', {}, [], False),
    ])
    def test_radius_interface_logs_exclude_secrets(
            self, _, handler, key, global_options, server_options, should_update):
        aaa = hostcfgd.AaaCfg(None)
        aaa.radius_global = dict(global_options, passkey='synthetic-global-secret')
        aaa.radius_servers = {
            '192.0.2.{}'.format(index + 20): dict(
                options, passkey='synthetic-server-secret-{}'.format(index))
            for index, options in enumerate(server_options)
        }
        original_global = copy.deepcopy(aaa.radius_global)
        original_servers = copy.deepcopy(aaa.radius_servers)
        secrets = [aaa.radius_global['passkey']] + [
            server['passkey'] for server in aaa.radius_servers.values()
        ]

        with mock.patch.object(aaa, 'modify_conf_file') as modify_conf, \
                mock.patch.object(hostcfgd.syslog, 'syslog') as log:
            getattr(aaa, handler)(key)

        if should_update:
            modify_conf.assert_called_once_with()
            log.assert_called_once()
            self.assertEqual(log.call_args[0][0], hostcfgd.syslog.LOG_INFO)
            self.assertIn(str(key), log.call_args[0][1])
        else:
            modify_conf.assert_not_called()
            log.assert_not_called()
        for entry in log.call_args_list:
            for secret in secrets:
                self.assertNotIn(secret, str(entry))
        self.assertEqual(aaa.radius_global, original_global)
        self.assertEqual(aaa.radius_servers, original_servers)

    @parameterized.expand([
        ('ipv4', {'ip': '192.0.2.1', 'auth_port': '1812'}, True),
        ('ipv6', {'ip': '2001:db8::1', 'auth_port': '1812'}, True),
        ('scoped_ipv6', {'ip': 'fe80::1%Ethernet0', 'auth_port': '1812'}, True),
        ('hostname', {'ip': 'radius.example.com', 'auth_port': '1812'}, True),
        ('hostname_with_numeric_label',
         {'ip': '123.radius.example.com', 'auth_port': '1812'}, True),
        ('noncanonical_ipv4_two_part',
         {'ip': '192.0.513', 'auth_port': '1812'}, False),
        ('noncanonical_ipv4_integer',
         {'ip': '3221225985', 'auth_port': '1812'}, False),
        ('invalid_host', {'ip': 'invalid_host', 'auth_port': '1812'}, False),
        ('invalid_port', {'ip': '192.0.2.1', 'auth_port': 'invalid'}, False),
        ('port_with_newline', {'ip': '192.0.2.1', 'auth_port': '1812\n'}, False),
        ('scope_with_newline', {'ip': 'fe80::1%Ethernet0\n', 'auth_port': '1812'}, False),
        ('port_too_low', {'ip': '192.0.2.1', 'auth_port': '0'}, False),
        ('port_too_high', {'ip': '192.0.2.1', 'auth_port': '65536'}, False),
    ])
    def test_radius_server_entry_valid(self, _, server, expected):
        with mock.patch.object(hostcfgd.syslog, 'syslog'):
            self.assertEqual(hostcfgd.radius_server_entry_valid(server), expected)

    def test_radius_server_port_is_normalized(self):
        server = {'ip': '192.0.2.1', 'auth_port': '01812'}
        self.assertTrue(hostcfgd.radius_server_entry_valid(server))
        self.assertEqual(server['auth_port'], '1812')

    def test_radius_hostname_is_rendered_in_pam_config(self):
        server = {
            'ip': 'radius.example.com',
            'auth_port': '1812',
            'auth_type': 'pap',
            'retransmit': '3',
            'timeout': '5',
            'passkey': 'shared-secret',
            'skip_msg_auth': False,
        }
        self.assertTrue(hostcfgd.radius_server_entry_valid(server))

        env = hostcfgd.jinja2.Environment(loader=hostcfgd.jinja2.FileSystemLoader('/'))
        env.filters['sub'] = hostcfgd.sub
        common_auth = env.get_template(
            os.path.abspath(templates_path + '/common-auth-sonic.j2')
        ).render(
            debug=False,
            trace=False,
            auth={'login': 'radius,local'},
            servers=[server],
        )
        server_config = env.get_template(
            os.path.abspath(templates_path + '/pam_radius_auth.conf.j2')
        ).render(server=server)

        self.assertIn('/radius.example.com_1812.conf', common_auth)
        self.assertIn('[radius.example.com]:1812', server_config)

    @parameterized.expand([
        ('server_deleted', [('192.0.2.2', {})], ['192.0.2.1_1812.conf']),
        ('auth_port_removed', [('192.0.2.2', {'passkey': 'pass2'})],
         ['192.0.2.1_1812.conf', '192.0.2.2_1812.conf']),
        ('all_servers_deleted', [('192.0.2.1', {}), ('192.0.2.2', {})], []),
    ])
    def test_radius_server_removal_deletes_pam_radius_auth_conf(self, test_name, updates, expected):
        op_path = output_path + "/RADIUS_" + test_name
        shutil.rmtree(op_path, ignore_errors=True)
        os.mkdir(op_path)
        os.mkdir(op_path + "/statistics")
        shutil.copyfile(sample_output_path + "/RADIUS/sshd.old", op_path + "/sshd")
        shutil.copyfile(sample_output_path + "/RADIUS/login.old", op_path + "/login")

        with mock.patch.multiple(
                hostcfgd,
                PAM_AUTH_CONF_TEMPLATE=templates_path + "/common-auth-sonic.j2",
                NSS_TACPLUS_CONF_TEMPLATE=templates_path + "/tacplus_nss.conf.j2",
                NSS_RADIUS_CONF_TEMPLATE=templates_path + "/radius_nss.conf.j2",
                PAM_RADIUS_AUTH_CONF_TEMPLATE=templates_path + "/pam_radius_auth.conf.j2",
                PAM_AUTH_CONF=op_path + "/common-auth-sonic",
                PAM_SESSION_CONF=op_path + "/common-session",
                NSS_TACPLUS_CONF=op_path + "/tacplus_nss.conf",
                NSS_RADIUS_CONF=op_path + "/radius_nss.conf",
                NSS_CONF=op_path + "/nsswitch.conf",
                ETC_PAMD_SSHD=op_path + "/sshd",
                ETC_PAMD_LOGIN=op_path + "/login",
                RADIUS_PAM_AUTH_CONF_DIR=op_path + "/"), \
                mock.patch.object(hostcfgd.subprocess, 'check_call'):
            aaa = hostcfgd.AaaCfg(None)
            aaa.load({'authentication': {'login': 'radius,local'}}, {}, {}, {},
                     {'192.0.2.1': {'passkey': 'pass1'},
                      '192.0.2.2': {'auth_port': '1645', 'passkey': 'pass2'}}, {}, {})
            self.assertTrue(os.path.isfile(op_path + "/192.0.2.2_1645.conf"))

            for key, data in updates:
                aaa.radius_server_update(key, data)

        conf_files = sorted(name for name in os.listdir(op_path) if name.startswith('192.0.2.'))
        self.assertEqual(conf_files, expected)
        self.assertTrue(os.path.isdir(op_path + "/statistics"))
        self.assertTrue(os.path.isfile(op_path + "/radius_nss.conf"))
        self.assertTrue(os.path.isfile(op_path + "/tacplus_nss.conf"))


    @parameterized.expand(HOSTCFGD_TEST_RADIUS_VECTOR)
    def test_hostcfgd_radius(self, test_name, test_data):
        """
            Test RADIUS hostcfd daemon initialization
            Args:
                test_name(str): test name
                test_data(dict): test data which contains initial Config Db tables, and expected results
            Returns:
                None
        """

        t_path = templates_path
        op_path = output_path + "/" + test_name
        sop_path = sample_output_path + "/" + test_name

        hostcfgd.PAM_AUTH_CONF_TEMPLATE = t_path + "/common-auth-sonic.j2"
        hostcfgd.NSS_TACPLUS_CONF_TEMPLATE = t_path + "/tacplus_nss.conf.j2"
        hostcfgd.NSS_RADIUS_CONF_TEMPLATE = t_path + "/radius_nss.conf.j2"
        hostcfgd.PAM_RADIUS_AUTH_CONF_TEMPLATE = t_path + "/pam_radius_auth.conf.j2"
        hostcfgd.PAM_AUTH_CONF = op_path + "/common-auth-sonic"
        hostcfgd.NSS_TACPLUS_CONF = op_path + "/tacplus_nss.conf"
        hostcfgd.NSS_RADIUS_CONF = op_path + "/radius_nss.conf"
        hostcfgd.NSS_CONF = op_path + "/nsswitch.conf"
        hostcfgd.ETC_PAMD_SSHD = op_path + "/sshd"
        hostcfgd.ETC_PAMD_LOGIN = op_path + "/login"
        hostcfgd.RADIUS_PAM_AUTH_CONF_DIR = op_path + "/"

        shutil.rmtree( op_path, ignore_errors=True)
        os.mkdir( op_path)

        shutil.copyfile( sop_path + "/sshd.old", op_path + "/sshd")
        shutil.copyfile( sop_path + "/login.old", op_path + "/login")

        MockConfigDb.set_config_db(test_data["config_db"])
        host_config_daemon = hostcfgd.HostConfigDaemon()

        aaa = host_config_daemon.config_db.get_table('AAA')

        try:
            radius_global = host_config_daemon.config_db.get_table('RADIUS')
        except:
            radius_global = []
        try:
            radius_server = \
                host_config_daemon.config_db.get_table('RADIUS_SERVER')
        except:
            radius_server = []

        host_config_daemon.aaacfg.load(aaa,[],[],radius_global,radius_server, {}, {})
        dcmp = filecmp.dircmp(sop_path, op_path)
        diff_output = ""
        for name in dcmp.diff_files:
            diff_output += \
                "Diff: file: {} expected: {} output: {}\n".format(\
                    name, dcmp.left, dcmp.right)
            diff_output += self.run_diff( dcmp.left + "/" + name,\
                dcmp.right + "/" + name)
        self.assertTrue(len(diff_output) == 0, diff_output)
