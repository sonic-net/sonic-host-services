import importlib.machinery
import importlib.util
import filecmp
import shutil
import os
import socket
import sys
import subprocess
import re

from parameterized import parameterized
from unittest import TestCase, mock
from tests.hostcfgd.test_ssh_server_vectors import HOSTCFGD_TEST_SSH_SERVER_VECTOR
from tests.hostcfgd.test_ssh_server_vectors import HOSTCFGD_TEST_SSH_SERVER_LISTEN_ADDRESSES_VECTOR
from tests.common.mock_configdb import MockConfigDb, MockDBConnector

test_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
modules_path = os.path.dirname(test_path)
scripts_path = os.path.join(modules_path, "scripts")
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


class SshServerCheckConfigMixin(object):
    """
        Shared check_config()/run_diff() helpers for hostcfgd SSHServer
        tests. Kept as a plain mixin (not a TestCase) so that classes
        reusing it don't also inherit - and therefore re-collect and
        re-run - each other's @parameterized.expand test methods.
    """
    def run_diff(self, file1, file2):
        try:
            diff_out = subprocess.check_output('diff -ur {} {} || true'.format(file1, file2), shell=True)
            return diff_out
        except subprocess.CalledProcessError as err:
            syslog.syslog(syslog.LOG_ERR, "{} - failed: return code - {}, output:\n{}".format(err.cmd, err.returncode, err.output))
            return -1

    """
        Check different config
    """
    def check_config(self, test_name, test_data, config_name):
        op_path = output_path + "/" + test_name + "_" + config_name
        sop_path = sample_output_path + "/" +  test_name + "_" + config_name
        sop_path_common = sample_output_path + "/" +  test_name
        hostcfgd.SSH_CONFG = op_path + "/sshd_config"
        hostcfgd.SSH_CONFG_TMP = hostcfgd.SSH_CONFG + ".tmp"
        hostcfgd.SSH_CONFG_DEFAULT = hostcfgd.SSH_CONFG + ".default"
        shutil.rmtree(op_path, ignore_errors=True)
        os.mkdir(op_path)

        shutil.copyfile(sop_path_common + "/sshd_config.old", op_path + "/sshd_config")
        MockConfigDb.set_config_db(test_data[config_name])
        host_config_daemon = hostcfgd.HostConfigDaemon()

        try:
            ssh_table = host_config_daemon.config_db.get_table('SSH_SERVER')
        except Exception as e:
            syslog.syslog(syslog.LOG_ERR, "failed: get_table 'SSH_SERVER', exception={}".format(e))
            ssh_table = []

        host_config_daemon.sshscfg.load(ssh_table)


        diff_output = ""
        files_to_compare = ['sshd_config']

        # check output files exists
        for name in files_to_compare:
            if not os.path.isfile(sop_path + "/" + name):
                raise ValueError('filename: %s not exit' % (sop_path + "/" + name))
            if not os.path.isfile(op_path + "/" + name):
                raise ValueError('filename: %s not exit' % (op_path + "/" + name))

        # deep comparison
        match, mismatch, errors = filecmp.cmpfiles(sop_path, op_path, files_to_compare, shallow=False)

        if not match:
            for name in files_to_compare:
                diff_output += self.run_diff( sop_path + "/" + name,\
                    op_path + "/" + name).decode('utf-8')

        self.assertTrue(len(diff_output) == 0, diff_output)


class TestHostcfgdSSHServer(SshServerCheckConfigMixin, TestCase):
    """
        Test hostcfd daemon - SSHServer
    """
    @parameterized.expand(HOSTCFGD_TEST_SSH_SERVER_VECTOR)
    def test_hostcfgd_sshs_default_values(self, test_name, test_data):
        """
            Test SSHS hostcfd daemon initialization

            Args:
                test_name(str): test name
                test_data(dict): test data which contains initial Config Db tables, and expected results

            Returns:
                None
        """

        self.check_config(test_name, test_data, "default_values")

    @parameterized.expand(HOSTCFGD_TEST_SSH_SERVER_VECTOR)
    def test_hostcfgd_sshs_login_timeout(self, test_name, test_data):
        """
            Test SSHS hostcfd daemon initialization

            Args:
                test_name(str): test name
                test_data(dict): test data which contains initial Config Db tables, and expected results

            Returns:
                None
        """

        self.check_config(test_name, test_data, "modify_login_timeout")


    @parameterized.expand(HOSTCFGD_TEST_SSH_SERVER_VECTOR)
    def test_hostcfgd_sshs_authentication_retries(self, test_name, test_data):
        """
            Test SSHS hostcfd daemon initialization

            Args:
                test_name(str): test name
                test_data(dict): test data which contains initial Config Db tables, and expected results

            Returns:
                None
        """

        self.check_config(test_name, test_data, "modify_authentication_retries")

    @parameterized.expand(HOSTCFGD_TEST_SSH_SERVER_VECTOR)
    def test_hostcfgd_sshs_ports(self, test_name, test_data):
        """
            Test SSHS hostcfd daemon initialization

            Args:
                test_name(str): test name
                test_data(dict): test data which contains initial Config Db tables, and expected results

            Returns:
                None
        """

        self.check_config(test_name, test_data, "modify_ports")

    @parameterized.expand(HOSTCFGD_TEST_SSH_SERVER_VECTOR)
    def test_hostcfgd_sshs_password_authentication(self, test_name, test_data):
        """
            Test SSHS hostcfd daemon initialization

            Args:
                test_name(str): test name
                test_data(dict): test data which contains initial Config Db tables, and expected results

            Returns:
                None
        """

        self.check_config(test_name, test_data, "modify_password_authentication")

    @parameterized.expand(HOSTCFGD_TEST_SSH_SERVER_VECTOR)
    def test_hostcfgd_sshs_permit_root_login(self, test_name, test_data):
        """
            Test SSHS hostcfd daemon initialization

            Args:
                test_name(str): test name
                test_data(dict): test data which contains initial Config Db tables, and expected results

            Returns:
                None
        """

        self.check_config(test_name, test_data, "modify_permit_root_login")

    @parameterized.expand(HOSTCFGD_TEST_SSH_SERVER_VECTOR)
    def test_hostcfgd_sshs_ciphers(self, test_name, test_data):
        """
            Test SSHS hostcfd daemon initialization

            Args:
                test_name(str): test name
                test_data(dict): test data which contains initial Config Db tables, and expected results

            Returns:
                None
        """

        self.check_config(test_name, test_data, "modify_ciphers")

    @parameterized.expand(HOSTCFGD_TEST_SSH_SERVER_VECTOR)
    def test_hostcfgd_sshs_kex_algorithms(self, test_name, test_data):
        """
            Test SSHS hostcfd daemon initialization

            Args:
                test_name(str): test name
                test_data(dict): test data which contains initial Config Db tables, and expected results

            Returns:
                None
        """

        self.check_config(test_name, test_data, "modify_kex_algorithms")

    @parameterized.expand(HOSTCFGD_TEST_SSH_SERVER_VECTOR)
    def test_hostcfgd_sshs_macs(self, test_name, test_data):
        """
            Test SSHS hostcfd daemon initialization

            Args:
                test_name(str): test name
                test_data(dict): test data which contains initial Config Db tables, and expected results

            Returns:
                None
        """

        self.check_config(test_name, test_data, "modify_macs")

    @parameterized.expand(HOSTCFGD_TEST_SSH_SERVER_VECTOR)
    def test_hostcfgd_sshs_all(self, test_name, test_data):
        """
            Test SSHS hostcfd daemon initialization

            Args:
                test_name(str): test name
                test_data(dict): test data which contains initial Config Db tables, and expected results

            Returns:
                None
        """

        self.check_config(test_name, test_data, "modify_all")


class TestHostcfgdSSHServerAuthenticationRetries(TestCase):
    """ authentication_retries is applied across the full YANG range (1..100). """

    def _apply(self, value):
        config_dir = output_path + "/authentication_retries_" + value
        shutil.rmtree(config_dir, ignore_errors=True)
        os.makedirs(config_dir)
        shutil.copyfile(sample_output_path + "/SSH_SERVER/sshd_config.old",
                        config_dir + "/sshd_config")
        hostcfgd.SSH_CONFG = config_dir + "/sshd_config"
        hostcfgd.SSH_CONFG_TMP = hostcfgd.SSH_CONFG + ".tmp"
        hostcfgd.SSH_CONFG_DEFAULT = hostcfgd.SSH_CONFG + ".default"
        hostcfgd.SshServer().policies_update(
            'POLICIES', {"authentication_retries": value, "login_timeout": "60"})
        with open(hostcfgd.SSH_CONFG) as f:
            return [line.strip() for line in f
                    if line.startswith(('MaxAuthTries', 'LoginGraceTime'))]

    @parameterized.expand([("1",), ("2",), ("100",)])
    def test_in_range_applied(self, value):
        self.assertEqual(self._apply(value), ["LoginGraceTime 60", "MaxAuthTries " + value])

    @parameterized.expand([("0",), ("101",)])
    def test_out_of_range_ignored(self, value):
        self.assertEqual(self._apply(value), ["LoginGraceTime 60"])


class TestHostcfgdSSHServerListenAddresses(SshServerCheckConfigMixin, TestCase):
    """
        Test hostcfgd daemon - SSHServer listen_addresses (ADO 29390131)

        get_dut_ip_addresses() is patched so that 10.0.0.1, 10.0.0.2,
        fe80::1 and fe80::2 are treated as currently assigned to the DUT,
        without depending on this test host's real network interfaces.

        Uses SshServerCheckConfigMixin (not TestHostcfgdSSHServer) so that
        the existing ports/ciphers/kex/macs/etc. parameterized tests are
        not re-collected and re-run under this class as well.
    """
    ASSIGNED_ADDRESSES = frozenset(["10.0.0.1", "10.0.0.2", "fe80::1", "fe80::2"])

    def setUp(self):
        self._orig_get_dut_ip_addresses = hostcfgd.get_dut_ip_addresses
        hostcfgd.get_dut_ip_addresses = mock.Mock(return_value=set(self.ASSIGNED_ADDRESSES))

    def tearDown(self):
        hostcfgd.get_dut_ip_addresses = self._orig_get_dut_ip_addresses

    @parameterized.expand(HOSTCFGD_TEST_SSH_SERVER_LISTEN_ADDRESSES_VECTOR)
    def test_hostcfgd_sshs_listen_addresses_default_values(self, test_name, test_data):
        """ listen_addresses absent - retains existing (untouched) ListenAddress lines """
        self.check_config(test_name, test_data, "default_values")

    @parameterized.expand(HOSTCFGD_TEST_SSH_SERVER_LISTEN_ADDRESSES_VECTOR)
    def test_hostcfgd_sshs_listen_addresses_ipv4(self, test_name, test_data):
        """ One assigned IPv4 listener """
        self.check_config(test_name, test_data, "listen_ipv4")

    @parameterized.expand(HOSTCFGD_TEST_SSH_SERVER_LISTEN_ADDRESSES_VECTOR)
    def test_hostcfgd_sshs_listen_addresses_ipv6(self, test_name, test_data):
        """ One assigned IPv6 listener """
        self.check_config(test_name, test_data, "listen_ipv6")

    @parameterized.expand(HOSTCFGD_TEST_SSH_SERVER_LISTEN_ADDRESSES_VECTOR)
    def test_hostcfgd_sshs_listen_addresses_ipv4_ipv6(self, test_name, test_data):
        """ Combined assigned IPv4 and IPv6 listeners """
        self.check_config(test_name, test_data, "listen_ipv4_ipv6")

    @parameterized.expand(HOSTCFGD_TEST_SSH_SERVER_LISTEN_ADDRESSES_VECTOR)
    def test_hostcfgd_sshs_listen_addresses_multiple(self, test_name, test_data):
        """ Multiple assigned addresses """
        self.check_config(test_name, test_data, "listen_multiple")

    def _make_ssh_server(self, config_dir):
        """ Build an SshServer with sshd_config seeded from the shared
            listen_addresses baseline (explicit wildcards, as the image
            ships), pointed at a fresh, isolated config_dir. """
        os.makedirs(config_dir, exist_ok=True)
        shutil.copyfile(
            sample_output_path + "/SSH_SERVER_LISTEN_ADDRESSES/sshd_config.old",
            config_dir + "/sshd_config")
        hostcfgd.SSH_CONFG = config_dir + "/sshd_config"
        hostcfgd.SSH_CONFG_TMP = hostcfgd.SSH_CONFG + ".tmp"
        hostcfgd.SSH_CONFG_DEFAULT = hostcfgd.SSH_CONFG + ".default"
        return hostcfgd.SshServer()

    def _listen_address_lines(self, path):
        with open(path) as f:
            return [line.strip() for line in f if 'ListenAddress' in line]

    def test_listen_addresses_replaces_existing_explicit_addresses(self):
        """ Re-configuring listen_addresses removes the previous explicit
            addresses and renders only the new set. """
        config_dir = output_path + "/listen_addresses_replace"
        shutil.rmtree(config_dir, ignore_errors=True)
        ssh_server = self._make_ssh_server(config_dir)

        ssh_server.policies_update('POLICIES', {"listen_addresses": ["10.0.0.1"]})
        lines = self._listen_address_lines(hostcfgd.SSH_CONFG)
        self.assertEqual(lines, ["ListenAddress 10.0.0.1"])

        ssh_server.policies_update('POLICIES', {"listen_addresses": ["10.0.0.2", "fe80::2"]})
        lines = self._listen_address_lines(hostcfgd.SSH_CONFG)
        self.assertNotIn("ListenAddress 10.0.0.1", lines)
        self.assertEqual(set(lines), {"ListenAddress 10.0.0.2", "ListenAddress fe80::2"})

    def test_listen_addresses_removed_restores_wildcards(self):
        """ Removing only listen_addresses (other policies remain) restores
            both IPv4/IPv6 wildcard listeners. """
        config_dir = output_path + "/listen_addresses_removed"
        shutil.rmtree(config_dir, ignore_errors=True)
        ssh_server = self._make_ssh_server(config_dir)

        ssh_server.policies_update('POLICIES', {"ports": "22", "listen_addresses": ["10.0.0.1"]})
        self.assertEqual(self._listen_address_lines(hostcfgd.SSH_CONFG), ["ListenAddress 10.0.0.1"])

        # listen_addresses is now absent, but other policies remain
        ssh_server.policies_update('POLICIES', {"ports": "22"})
        lines = self._listen_address_lines(hostcfgd.SSH_CONFG)
        self.assertEqual(set(lines), {"ListenAddress 0.0.0.0", "ListenAddress ::"})

    def test_listen_addresses_row_deleted_restores_wildcards(self):
        """ Deleting the whole SSH_SERVER|POLICIES row restores both
            IPv4/IPv6 wildcard listeners. """
        config_dir = output_path + "/listen_addresses_row_deleted"
        shutil.rmtree(config_dir, ignore_errors=True)
        ssh_server = self._make_ssh_server(config_dir)

        ssh_server.policies_update('POLICIES', {"listen_addresses": ["fe80::1"]})
        self.assertEqual(self._listen_address_lines(hostcfgd.SSH_CONFG), ["ListenAddress fe80::1"])

        # Whole row deleted: CONFIG_DB delivers empty data
        ssh_server.policies_update('POLICIES', {})
        lines = self._listen_address_lines(hostcfgd.SSH_CONFG)
        self.assertEqual(set(lines), {"ListenAddress 0.0.0.0", "ListenAddress ::"})
        self.assertEqual(ssh_server.policies, {})

    def test_listen_addresses_absent_preserves_wildcard_behavior(self):
        """ listen_addresses never configured - existing ListenAddress
            lines (whatever they were) are left untouched. """
        config_dir = output_path + "/listen_addresses_never_configured"
        shutil.rmtree(config_dir, ignore_errors=True)
        ssh_server = self._make_ssh_server(config_dir)
        before = self._listen_address_lines(hostcfgd.SSH_CONFG)

        ssh_server.policies_update('POLICIES', {"ports": "22"})
        after = self._listen_address_lines(hostcfgd.SSH_CONFG)
        self.assertEqual(before, after)

    def test_listen_addresses_invalid_value_rejected(self):
        """ A malformed address rejects the whole listener update, removes
            the tmp file, and leaves the active sshd_config unchanged. """
        config_dir = output_path + "/listen_addresses_invalid"
        shutil.rmtree(config_dir, ignore_errors=True)
        ssh_server = self._make_ssh_server(config_dir)
        with open(hostcfgd.SSH_CONFG, 'rb') as f:
            before = f.read()

        ssh_server.policies_update('POLICIES', {"listen_addresses": ["10.0.0.999"]})

        with open(hostcfgd.SSH_CONFG, 'rb') as f:
            after = f.read()
        self.assertEqual(before, after)
        self.assertFalse(os.path.exists(hostcfgd.SSH_CONFG_TMP))

    def test_listen_addresses_unassigned_value_rejected(self):
        """ A syntactically valid but unassigned address is rejected, and
            the active sshd_config is left unchanged. """
        config_dir = output_path + "/listen_addresses_unassigned"
        shutil.rmtree(config_dir, ignore_errors=True)
        ssh_server = self._make_ssh_server(config_dir)
        with open(hostcfgd.SSH_CONFG, 'rb') as f:
            before = f.read()

        ssh_server.policies_update('POLICIES', {"listen_addresses": ["192.0.2.55"]})

        with open(hostcfgd.SSH_CONFG, 'rb') as f:
            after = f.read()
        self.assertEqual(before, after)
        self.assertFalse(os.path.exists(hostcfgd.SSH_CONFG_TMP))

    def test_listen_addresses_one_unassigned_rejects_whole_update(self):
        """ If one address in a multi-address list is unassigned, the
            complete listener update is rejected (none of the addresses,
            including the valid/assigned ones, get applied). """
        config_dir = output_path + "/listen_addresses_partial_invalid"
        shutil.rmtree(config_dir, ignore_errors=True)
        ssh_server = self._make_ssh_server(config_dir)
        with open(hostcfgd.SSH_CONFG, 'rb') as f:
            before = f.read()

        ssh_server.policies_update('POLICIES', {"listen_addresses": ["10.0.0.1", "192.0.2.55"]})

        with open(hostcfgd.SSH_CONFG, 'rb') as f:
            after = f.read()
        self.assertEqual(before, after)
        self.assertNotIn("ListenAddress 10.0.0.1", self._listen_address_lines(hostcfgd.SSH_CONFG))

    def test_listen_addresses_duplicate_rejected(self):
        """ Duplicate addresses are rejected deterministically (rather than
            silently de-duplicated), and the active config is unchanged. """
        config_dir = output_path + "/listen_addresses_duplicate"
        shutil.rmtree(config_dir, ignore_errors=True)
        ssh_server = self._make_ssh_server(config_dir)
        with open(hostcfgd.SSH_CONFG, 'rb') as f:
            before = f.read()

        ssh_server.policies_update('POLICIES', {"listen_addresses": ["10.0.0.1", "10.0.0.1"]})

        with open(hostcfgd.SSH_CONFG, 'rb') as f:
            after = f.read()
        self.assertEqual(before, after)
        self.assertFalse(os.path.exists(hostcfgd.SSH_CONFG_TMP))

    def test_generated_config_failing_sshd_dash_t(self):
        """ If sshd -T rejects the generated config (e.g. bad cipher name),
            the tmp file is removed and the active config is unchanged -
            even though listen_addresses itself was valid. """
        config_dir = output_path + "/listen_addresses_sshd_t_failure"
        shutil.rmtree(config_dir, ignore_errors=True)
        ssh_server = self._make_ssh_server(config_dir)
        with open(hostcfgd.SSH_CONFG, 'rb') as f:
            before = f.read()

        ssh_server.policies_update('POLICIES', {
            "listen_addresses": ["10.0.0.1"],
            "ciphers": ["not-a-real-cipher"]
        })

        with open(hostcfgd.SSH_CONFG, 'rb') as f:
            after = f.read()
        self.assertEqual(before, after)
        self.assertFalse(os.path.exists(hostcfgd.SSH_CONFG_TMP))

    def test_listen_addresses_empty_list_rejected(self):
        """ An explicitly empty listen_addresses list logs a warning and is
            rejected (YANG allows it syntactically; the application layer
            treats it as unusable since it would mean "listen nowhere"),
            leaving the active sshd_config unchanged. """
        config_dir = output_path + "/listen_addresses_empty"
        shutil.rmtree(config_dir, ignore_errors=True)
        ssh_server = self._make_ssh_server(config_dir)
        with open(hostcfgd.SSH_CONFG, 'rb') as f:
            before = f.read()

        with mock.patch("hostcfgd.syslog.syslog") as mock_syslog:
            result = ssh_server.handle_listen_addresses_set([])

        self.assertFalse(result)
        with open(hostcfgd.SSH_CONFG, 'rb') as f:
            after = f.read()
        self.assertEqual(before, after)
        self.assertFalse(os.path.exists(hostcfgd.SSH_CONFG_TMP))
        self.assertTrue(any(
            "at least one address is required" in call.args[-1]
            for call in mock_syslog.call_args_list))

    def test_listen_addresses_empty_in_batch_does_not_abort_other_policies(self):
        """ An empty listen_addresses bundled with other policy changes in
            the same update logs a warning, keeps the previous
            listen_addresses lines untouched, but still applies the other
            policies (rather than aborting the whole update). """
        config_dir = output_path + "/listen_addresses_empty_in_batch"
        shutil.rmtree(config_dir, ignore_errors=True)
        ssh_server = self._make_ssh_server(config_dir)

        ssh_server.policies_update('POLICIES', {"listen_addresses": ["10.0.0.1"]})
        before_listen = self._listen_address_lines(hostcfgd.SSH_CONFG)

        with mock.patch("hostcfgd.syslog.syslog") as mock_syslog:
            ssh_server.policies_update('POLICIES', {"listen_addresses": [], "ports": "22"})

        self.assertEqual(self._listen_address_lines(hostcfgd.SSH_CONFG), before_listen)
        with open(hostcfgd.SSH_CONFG) as f:
            self.assertIn("Port 22", f.read())
        self.assertFalse(os.path.exists(hostcfgd.SSH_CONFG_TMP))
        self.assertTrue(any(
            "listen_addresses is empty" in call.args[-1]
            for call in mock_syslog.call_args_list))

    def test_listen_addresses_empty_via_raw_to_typed_does_not_abort_other_policies(self):
        """ ConfigDBConnector.raw_to_typed() splits an empty stored
            leaf-list value ("") on ',', producing [''] rather than [].
            This is what a real "clear listen_addresses" write looks like
            once it reaches set_policies(), so it must be treated the same
            as [] instead of falling through to handle_listen_addresses_set()
            and rejecting the whole update. """
        config_dir = output_path + "/listen_addresses_empty_raw_to_typed"
        shutil.rmtree(config_dir, ignore_errors=True)
        ssh_server = self._make_ssh_server(config_dir)

        ssh_server.policies_update('POLICIES', {"listen_addresses": ["10.0.0.1"]})
        before_listen = self._listen_address_lines(hostcfgd.SSH_CONFG)

        with mock.patch("hostcfgd.syslog.syslog") as mock_syslog:
            ssh_server.policies_update('POLICIES', {"listen_addresses": [''], "ports": "22"})

        self.assertEqual(self._listen_address_lines(hostcfgd.SSH_CONFG), before_listen)
        with open(hostcfgd.SSH_CONFG) as f:
            self.assertIn("Port 22", f.read())
        self.assertFalse(os.path.exists(hostcfgd.SSH_CONFG_TMP))
        self.assertTrue(any(
            "listen_addresses is empty" in call.args[-1]
            for call in mock_syslog.call_args_list))

    def test_listen_addresses_wildcard_mixed_with_assigned_address(self):
        """ A wildcard address (0.0.0.0/::) mixed with a specific assigned
            address is exempt from the "must be currently assigned" check
            (it means "all interfaces"), logs a warning noting it is
            equivalent to the default, and the update is still accepted. """
        config_dir = output_path + "/listen_addresses_wildcard_mixed"
        shutil.rmtree(config_dir, ignore_errors=True)
        ssh_server = self._make_ssh_server(config_dir)

        with mock.patch("hostcfgd.syslog.syslog") as mock_syslog:
            ssh_server.policies_update('POLICIES', {"listen_addresses": ["0.0.0.0", "10.0.0.1"]})

        lines = self._listen_address_lines(hostcfgd.SSH_CONFG)
        self.assertEqual(set(lines), {"ListenAddress 0.0.0.0", "ListenAddress 10.0.0.1"})
        self.assertTrue(any(
            "equivalent to default" in call.args[-1]
            for call in mock_syslog.call_args_list))


class TestHostcfgdPamLimitsMaxSessions(TestCase):
    """ PamLimitsCfg renders SSH_SERVER|POLICIES max_sessions as the
        maxsyslogins line of limits.conf. """
    # Same maxsyslogins rule as the limits.conf.j2 template in the image
    LIMITS_TEMPLATE = (
        "{% if max_sessions and max_sessions | int > 0 %}\n"
        "*       -       maxsyslogins    {{ max_sessions }}\n"
        "{% endif %}\n")

    def setUp(self):
        config_dir = output_path + "/pam_limits_max_sessions"
        shutil.rmtree(config_dir, ignore_errors=True)
        os.makedirs(config_dir)
        files = {
            'LIMITS_CONF_TEMPLATE': config_dir + "/limits.conf.j2",
            'PAM_LIMITS_CONF_TEMPLATE': config_dir + "/pam_limits.j2",
            'LIMITS_CONF': config_dir + "/limits.conf",
            'PAM_LIMITS_CONF': config_dir + "/pam-limits-conf",
        }
        with open(files['LIMITS_CONF_TEMPLATE'], 'w') as f:
            f.write(self.LIMITS_TEMPLATE)
        with open(files['PAM_LIMITS_CONF_TEMPLATE'], 'w') as f:
            f.write("")
        for name, path in files.items():
            patcher = mock.patch.object(hostcfgd, name, path)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.limits_conf = files['LIMITS_CONF']

    def _maxsyslogins_lines(self):
        with open(self.limits_conf) as f:
            return [line.split() for line in f if 'maxsyslogins' in line]

    def test_policies_row_deleted_removes_maxsyslogins(self):
        """ Deleting the whole SSH_SERVER|POLICIES row removes the
            maxsyslogins line without a hostcfgd restart. """
        MockConfigDb.set_config_db({
            'DEVICE_METADATA': {'localhost': {'hwsku': 'Force10-S6000', 'type': 'ToRRouter'}},
            'SSH_SERVER': {'POLICIES': {'max_sessions': '5'}},
        })
        pam_limits = hostcfgd.PamLimitsCfg(MockConfigDb())
        pam_limits.update_config_file()
        self.assertEqual(self._maxsyslogins_lines(), [['*', '-', 'maxsyslogins', '5']])

        del MockConfigDb.CONFIG_DB['SSH_SERVER']['POLICIES']
        pam_limits.update_config_file()
        self.assertEqual(self._maxsyslogins_lines(), [])
        self.assertIsNone(pam_limits.max_sessions)


class TestHostcfgdSSHServerRestoreDefaults(TestCase):
    """
        Removing SSH_SERVER|POLICIES, or a single field of it, returns
        sshd_config to the image's values.
    """
    POLICIES = {
        "authentication_retries": "5",
        "login_timeout": "60",
        "ports": "222",
        "inactivity_timeout": "20",
        "permit_root_login": "no",
        "password_authentication": "false",
        "ciphers": ["aes256-gcm@openssh.com"],
        "kex_algorithms": ["curve25519-sha256"],
        "macs": ["hmac-sha2-512"],
    }

    def setUp(self):
        self.config_dir = output_path + "/" + self._testMethodName
        shutil.rmtree(self.config_dir, ignore_errors=True)
        os.makedirs(self.config_dir)
        self.image_conf = sample_output_path + "/SSH_SERVER_LISTEN_ADDRESSES/sshd_config.old"
        shutil.copyfile(self.image_conf, self.config_dir + "/sshd_config")
        hostcfgd.SSH_CONFG = self.config_dir + "/sshd_config"
        hostcfgd.SSH_CONFG_TMP = hostcfgd.SSH_CONFG + ".tmp"
        hostcfgd.SSH_CONFG_DEFAULT = hostcfgd.SSH_CONFG + ".default"
        patcher = mock.patch.object(hostcfgd, 'run_cmd')
        self.mock_run_cmd = patcher.start()
        self.addCleanup(patcher.stop)

    def _read(self, path):
        with open(path) as f:
            return f.read()

    def _lines(self, path, name):
        with open(path) as f:
            return [line.rstrip('\n') for line in f if re.match(r'^#?' + name + r'\b', line)]

    def test_row_delete_restores_image_config(self):
        ssh_server = hostcfgd.SshServer()
        ssh_server.policies_update('POLICIES', dict(self.POLICIES))
        self.assertNotEqual(self._read(hostcfgd.SSH_CONFG), self._read(self.image_conf))

        ssh_server.policies_update('POLICIES', {})
        self.assertEqual(self._read(hostcfgd.SSH_CONFG), self._read(self.image_conf))
        self.assertFalse(os.path.exists(hostcfgd.SSH_CONFG_TMP))

    def test_field_delete_restores_image_value(self):
        ssh_server = hostcfgd.SshServer()
        ssh_server.policies_update('POLICIES', {"authentication_retries": "5", "login_timeout": "60"})
        self.assertEqual(self._lines(hostcfgd.SSH_CONFG, "MaxAuthTries"), ["MaxAuthTries 5"])

        ssh_server.policies_update('POLICIES', {"login_timeout": "60"})
        self.assertEqual(self._lines(hostcfgd.SSH_CONFG, "MaxAuthTries"),
                         self._lines(self.image_conf, "MaxAuthTries"))
        self.assertEqual(self._lines(hostcfgd.SSH_CONFG, "LoginGraceTime"), ["LoginGraceTime 60"])

    def test_field_delete_restores_image_ports(self):
        ssh_server = hostcfgd.SshServer()
        ssh_server.policies_update('POLICIES', {"ports": "222,22", "login_timeout": "60"})
        self.assertEqual(sorted(self._lines(hostcfgd.SSH_CONFG, "Port")), ["Port 22", "Port 222"])

        ssh_server.policies_update('POLICIES', {"login_timeout": "60"})
        self.assertEqual(self._lines(hostcfgd.SSH_CONFG, "Port"),
                         self._lines(self.image_conf, "Port"))

    def test_restart_with_empty_config_restores_image_config(self):
        hostcfgd.SshServer().policies_update('POLICIES', dict(self.POLICIES))
        self.assertEqual(self._lines(hostcfgd.SSH_CONFG, "MaxAuthTries"), ["MaxAuthTries 5"])

        hostcfgd.SshServer().load({})
        self.assertEqual(self._read(hostcfgd.SSH_CONFG), self._read(self.image_conf))
        self.assertEqual(self._read(hostcfgd.SSH_CONFG_DEFAULT), self._read(self.image_conf))

    def test_restart_with_reduced_config(self):
        hostcfgd.SshServer().policies_update('POLICIES', dict(self.POLICIES))
        self.assertEqual(self._lines(hostcfgd.SSH_CONFG, "MaxAuthTries"), ["MaxAuthTries 5"])

        hostcfgd.SshServer().load({'POLICIES': {"login_timeout": "60"}})
        self.assertEqual(self._lines(hostcfgd.SSH_CONFG, "MaxAuthTries"),
                         self._lines(self.image_conf, "MaxAuthTries"))
        self.assertEqual(self._lines(hostcfgd.SSH_CONFG, "LoginGraceTime"), ["LoginGraceTime 60"])

    def test_empty_config_leaves_sshd_alone(self):
        hostcfgd.SshServer().load({})
        self.mock_run_cmd.assert_not_called()
        self.assertEqual(self._read(hostcfgd.SSH_CONFG), self._read(self.image_conf))
        self.assertFalse(os.path.exists(hostcfgd.SSH_CONFG_TMP))

    def test_existing_default_is_kept(self):
        with open(hostcfgd.SSH_CONFG_DEFAULT, 'w') as f:
            f.write(self._read(self.image_conf))
        with open(hostcfgd.SSH_CONFG, 'a') as f:
            f.write("MaxSessions 7\n")

        hostcfgd.SshServer().load({})
        self.assertEqual(self._read(hostcfgd.SSH_CONFG_DEFAULT), self._read(self.image_conf))
        self.assertEqual(self._read(hostcfgd.SSH_CONFG), self._read(self.image_conf))

    def test_empty_default_is_retaken(self):
        open(hostcfgd.SSH_CONFG_DEFAULT, 'w').close()

        hostcfgd.SshServer().policies_update('POLICIES', {"authentication_retries": "5"})
        self.assertEqual(self._read(hostcfgd.SSH_CONFG_DEFAULT), self._read(self.image_conf))
        self.assertEqual(self._lines(hostcfgd.SSH_CONFG, "MaxAuthTries"), ["MaxAuthTries 5"])
        self.assertEqual(self._lines(hostcfgd.SSH_CONFG, "PermitRootLogin"),
                         self._lines(self.image_conf, "PermitRootLogin"))

    def test_failed_restart_is_retried(self):
        ssh_server = hostcfgd.SshServer()
        with mock.patch.object(hostcfgd, 'run_cmd', side_effect=Exception("restart failed")):
            ssh_server.policies_update('POLICIES', {"authentication_retries": "5"})
        self.assertEqual(self._lines(hostcfgd.SSH_CONFG, "MaxAuthTries"), ["MaxAuthTries 5"])

        self.mock_run_cmd.reset_mock()
        ssh_server.policies_update('POLICIES', {"authentication_retries": "5"})
        ssh_server.policies_update('POLICIES', {"authentication_retries": "5"})
        self.mock_run_cmd.assert_called_once()

    def test_startup_with_config_restarts_ssh_once(self):
        hostcfgd.SshServer().policies_update('POLICIES', {"authentication_retries": "5"})
        before = self._read(hostcfgd.SSH_CONFG)
        self.mock_run_cmd.reset_mock()

        ssh_server = hostcfgd.SshServer()
        ssh_server.load({'POLICIES': {"authentication_retries": "5"}})
        self.assertEqual(self._read(hostcfgd.SSH_CONFG), before)
        self.mock_run_cmd.assert_called_once()

        ssh_server.policies_update('POLICIES', {"authentication_retries": "5"})
        self.mock_run_cmd.assert_called_once()

    def test_listen_addresses_removed_restores_image_default(self):
        with mock.patch.object(hostcfgd, 'get_dut_ip_addresses', return_value={"10.0.0.1"}):
            ssh_server = hostcfgd.SshServer()
            ssh_server.policies_update('POLICIES', {"listen_addresses": ["10.0.0.1"]})
            self.assertEqual(self._lines(hostcfgd.SSH_CONFG, "ListenAddress"), ["ListenAddress 10.0.0.1"])

            ssh_server.policies_update('POLICIES', {})
        self.assertEqual(self._read(hostcfgd.SSH_CONFG), self._read(self.image_conf))

    def test_empty_listen_addresses_kept_across_restart(self):
        expected = ["ListenAddress 10.0.0.1", "ListenAddress 10.0.0.2"]
        with mock.patch.object(hostcfgd, 'get_dut_ip_addresses', return_value={"10.0.0.1", "10.0.0.2"}):
            hostcfgd.SshServer().policies_update('POLICIES', {"listen_addresses": ["10.0.0.1", "10.0.0.2"]})
        self.assertEqual(self._lines(hostcfgd.SSH_CONFG, "ListenAddress"), expected)

        ssh_server = hostcfgd.SshServer()
        ssh_server.load({'POLICIES': {"listen_addresses": [""]}})
        self.assertEqual(self._lines(hostcfgd.SSH_CONFG, "ListenAddress"), expected)

        self.mock_run_cmd.reset_mock()
        ssh_server.policies_update('POLICIES', {"listen_addresses": [""]})
        self.assertEqual(self._lines(hostcfgd.SSH_CONFG, "ListenAddress"), expected)
        self.mock_run_cmd.assert_not_called()

    def test_invalid_update_keeps_current_config(self):
        ssh_server = hostcfgd.SshServer()
        ssh_server.policies_update('POLICIES', {"authentication_retries": "5"})
        before = self._read(hostcfgd.SSH_CONFG)

        ssh_server.policies_update('POLICIES', {"ports": "0"})
        self.assertEqual(self._read(hostcfgd.SSH_CONFG), before)
        self.assertFalse(os.path.exists(hostcfgd.SSH_CONFG_TMP))

    def test_default_copy_failure_leaves_config(self):
        ssh_server = hostcfgd.SshServer()
        with mock.patch.object(hostcfgd.SshServer, '_durable_rename', side_effect=OSError("disk full")):
            ssh_server.policies_update('POLICIES', {"authentication_retries": "5"})
        self.assertEqual(self._read(hostcfgd.SSH_CONFG), self._read(self.image_conf))
        self.assertFalse(os.path.exists(hostcfgd.SSH_CONFG_DEFAULT))
        self.assertFalse(os.path.exists(hostcfgd.SSH_CONFG_DEFAULT + ".tmp"))


class TestGetDutIpAddresses(TestCase):
    """ Direct unit tests for get_dut_ip_addresses() (ADO 29390131),
        exercising the real psutil.net_if_addrs() parsing logic rather
        than the mocked version used by TestHostcfgdSSHServerListenAddresses. """

    def _make_snic(self, family, address):
        snic = mock.Mock()
        snic.family = family
        snic.address = address
        return snic

    def test_returns_ipv4_and_ipv6_addresses(self):
        addrs = {
            "eth0": [self._make_snic(socket.AF_INET, "10.0.0.1")],
            "lo": [
                self._make_snic(socket.AF_INET, "127.0.0.1"),
                self._make_snic(socket.AF_INET6, "::1"),
            ],
        }
        with mock.patch("hostcfgd.psutil.net_if_addrs", return_value=addrs):
            result = hostcfgd.get_dut_ip_addresses()
        self.assertEqual(result, {"10.0.0.1", "127.0.0.1", "::1"})

    def test_ignores_non_ip_families(self):
        addrs = {
            "eth0": [
                self._make_snic(socket.AF_INET, "10.0.0.1"),
                self._make_snic(socket.AF_PACKET, "00:11:22:33:44:55"),
            ],
        }
        with mock.patch("hostcfgd.psutil.net_if_addrs", return_value=addrs):
            result = hostcfgd.get_dut_ip_addresses()
        self.assertEqual(result, {"10.0.0.1"})

    def test_strips_ipv6_zone_id(self):
        addrs = {"eth0": [self._make_snic(socket.AF_INET6, "fe80::1%eth0")]}
        with mock.patch("hostcfgd.psutil.net_if_addrs", return_value=addrs):
            result = hostcfgd.get_dut_ip_addresses()
        self.assertEqual(result, {"fe80::1"})

    def test_skips_unparsable_address(self):
        addrs = {
            "eth0": [
                self._make_snic(socket.AF_INET, "not-an-ip"),
                self._make_snic(socket.AF_INET, "10.0.0.1"),
            ],
        }
        with mock.patch("hostcfgd.psutil.net_if_addrs", return_value=addrs):
            result = hostcfgd.get_dut_ip_addresses()
        self.assertEqual(result, {"10.0.0.1"})
