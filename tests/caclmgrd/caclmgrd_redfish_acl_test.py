import os
import sys

from swsscommon import swsscommon
from parameterized import parameterized
from sonic_py_common.general import load_module_from_source
from unittest import TestCase, mock
from pyfakefs.fake_filesystem_unittest import patchfs

from .test_redfish_acl_vectors import REDFISH_ACL_TEST_VECTOR, REDFISH_ACL_DISABLED_FEATURE_VECTORS, \
    REDFISH_ACL_PORT_VECTORS
from tests.common.mock_configdb import MockConfigDb


DBCONFIG_PATH = '/var/run/redis/sonic-db/database_config.json'


class TestCaclmgrdRedfishAcl(TestCase):
    """
        Verifies that an ACL_TABLE referencing the REDFISH service produces
        iptables rules on the REDFISH|config port, tcp/443 by default. Guards
        against the ACL_SERVICES["REDFISH"] entry being removed or renamed.
    """
    def setUp(self):
        swsscommon.ConfigDBConnector = MockConfigDb
        test_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        modules_path = os.path.dirname(test_path)
        scripts_path = os.path.join(modules_path, "scripts")
        sys.path.insert(0, modules_path)
        caclmgrd_path = os.path.join(scripts_path, 'caclmgrd')
        self.caclmgrd = load_module_from_source('caclmgrd', caclmgrd_path)

    @parameterized.expand(REDFISH_ACL_TEST_VECTOR)
    @patchfs
    def test_caclmgrd_redfish_acl(self, test_name, test_data, fs):
        if not os.path.exists(DBCONFIG_PATH):
            fs.create_file(DBCONFIG_PATH)

        MockConfigDb.set_config_db(test_data["config_db"])
        self.caclmgrd.ControlPlaneAclManager.get_namespace_mgmt_ip = mock.MagicMock()
        self.caclmgrd.ControlPlaneAclManager.get_namespace_mgmt_ipv6 = mock.MagicMock()
        self.caclmgrd.ControlPlaneAclManager.generate_block_ip2me_traffic_iptables_commands = mock.MagicMock(return_value=[])
        self.caclmgrd.ControlPlaneAclManager.get_chain_list = mock.MagicMock(return_value=["INPUT", "FORWARD", "OUTPUT"])
        self.caclmgrd.ControlPlaneAclManager.get_chassis_midplane_interface_ip = mock.MagicMock(return_value='')
        caclmgrd_daemon = self.caclmgrd.ControlPlaneAclManager("caclmgrd")

        self.assertTrue(caclmgrd_daemon.RedfishAllowed,
                        "Seed at __init__ should set RedfishAllowed=True for these vectors")

        self.assertIn("REDFISH", caclmgrd_daemon.ACL_SERVICES,
                      "ACL_SERVICES is missing the 'REDFISH' entry — see scripts/caclmgrd")
        self.assertEqual(caclmgrd_daemon.ACL_SERVICES["REDFISH"]["dst_ports"], ["443"])
        self.assertEqual(caclmgrd_daemon.ACL_SERVICES["REDFISH"]["ip_protocols"], ["tcp"])

        iptables_rules_ret, _ = caclmgrd_daemon.get_acl_rules_and_translate_to_iptables_commands('', MockConfigDb())
        test_data['return'] = [tuple(i) for i in test_data['return']]
        iptables_rules_ret = [tuple(i) for i in iptables_rules_ret]
        self.assertEqual(set(test_data["return"]).issubset(set(iptables_rules_ret)), True,
                         "Expected iptables rules not produced. Got: {}".format(iptables_rules_ret))

    @parameterized.expand(REDFISH_ACL_DISABLED_FEATURE_VECTORS)
    @patchfs
    def test_caclmgrd_redfish_acl_skipped_when_feature_disabled(self, test_name, test_data, fs):
        """
            REDFISH only ships on BMC-equipped platforms. When the redfish FEATURE
            is "disabled", RedfishAllowed stays False and an operator template
            referencing the REDFISH service must not program any tcp/443 iptables
            rules -- otherwise it would silently govern whatever else (if anything)
            listens on 443. Parametrized over IPv4 and IPv6 to confirm the gate
            skips REDFISH regardless of IP family.
        """
        if not os.path.exists(DBCONFIG_PATH):
            fs.create_file(DBCONFIG_PATH)

        MockConfigDb.set_config_db(test_data["config_db"])
        self.caclmgrd.ControlPlaneAclManager.get_namespace_mgmt_ip = mock.MagicMock()
        self.caclmgrd.ControlPlaneAclManager.get_namespace_mgmt_ipv6 = mock.MagicMock()
        self.caclmgrd.ControlPlaneAclManager.generate_block_ip2me_traffic_iptables_commands = mock.MagicMock(return_value=[])
        self.caclmgrd.ControlPlaneAclManager.get_chain_list = mock.MagicMock(return_value=["INPUT", "FORWARD", "OUTPUT"])
        self.caclmgrd.ControlPlaneAclManager.get_chassis_midplane_interface_ip = mock.MagicMock(return_value='')
        caclmgrd_daemon = self.caclmgrd.ControlPlaneAclManager("caclmgrd")

        self.assertFalse(caclmgrd_daemon.RedfishAllowed,
                         "Seed at __init__ should set RedfishAllowed=False when FEATURE.redfish.state=disabled")

        iptables_rules_ret, _ = caclmgrd_daemon.get_acl_rules_and_translate_to_iptables_commands('', MockConfigDb())

        port_443_rules = [r for r in iptables_rules_ret if "--dport" in r and "443" in r]
        self.assertEqual(port_443_rules, test_data["return"],
                         "REDFISH ACL should be skipped when RedfishAllowed=False, "
                         "but found tcp/443 rules: {}".format(port_443_rules))

    @patchfs
    def test_handle_redfish_feature_events(self, fs):
        """
            Drive handle_feature_state_events (the FEATURE-table subscription
            handler) directly, covering every branch: enable transition, disable
            transition, non-redfish event ignored, and same-state no-op.
        """
        if not os.path.exists(DBCONFIG_PATH):
            fs.create_file(DBCONFIG_PATH)

        MockConfigDb.set_config_db({
            "DEVICE_METADATA": {"localhost": {}},
            "FEATURE": {"redfish": {"state": "disabled"}},
        })
        self.caclmgrd.ControlPlaneAclManager.get_namespace_mgmt_ip = mock.MagicMock()
        self.caclmgrd.ControlPlaneAclManager.get_namespace_mgmt_ipv6 = mock.MagicMock()
        self.caclmgrd.ControlPlaneAclManager.generate_block_ip2me_traffic_iptables_commands = mock.MagicMock(return_value=[])
        self.caclmgrd.ControlPlaneAclManager.get_chain_list = mock.MagicMock(return_value=["INPUT", "FORWARD", "OUTPUT"])
        self.caclmgrd.ControlPlaneAclManager.get_chassis_midplane_interface_ip = mock.MagicMock(return_value='')
        caclmgrd_daemon = self.caclmgrd.ControlPlaneAclManager("caclmgrd")
        self.assertFalse(caclmgrd_daemon.RedfishAllowed)

        def sub_with(events):
            sub = mock.MagicMock()
            sub.pop.side_effect = events + [("", None, None)]
            return sub

        # enable: flag flips True and namespace queued for re-walk
        notif = set()
        caclmgrd_daemon.handle_feature_state_events(
            sub_with([("redfish", "SET", (("state", "enabled"),))]), "", notif)
        self.assertTrue(caclmgrd_daemon.RedfishAllowed)
        self.assertIn("", notif)

        # disable: flag flips False and namespace queued
        notif = set()
        caclmgrd_daemon.handle_feature_state_events(
            sub_with([("redfish", "SET", (("state", "disabled"),))]), "", notif)
        self.assertFalse(caclmgrd_daemon.RedfishAllowed)
        self.assertIn("", notif)

        # non-redfish FEATURE event: ignored, nothing queued
        notif = set()
        caclmgrd_daemon.handle_feature_state_events(
            sub_with([("snmp", "SET", (("state", "enabled"),))]), "", notif)
        self.assertFalse(caclmgrd_daemon.RedfishAllowed)
        self.assertEqual(notif, set())

        # same-state event (already disabled): no-op, nothing queued
        notif = set()
        caclmgrd_daemon.handle_feature_state_events(
            sub_with([("redfish", "SET", (("state", "disabled"),))]), "", notif)
        self.assertFalse(caclmgrd_daemon.RedfishAllowed)
        self.assertEqual(notif, set())

    def _make_daemon(self, config_db):
        MockConfigDb.set_config_db(config_db)
        self.caclmgrd.ControlPlaneAclManager.get_namespace_mgmt_ip = mock.MagicMock()
        self.caclmgrd.ControlPlaneAclManager.get_namespace_mgmt_ipv6 = mock.MagicMock()
        self.caclmgrd.ControlPlaneAclManager.generate_block_ip2me_traffic_iptables_commands = mock.MagicMock(return_value=[])
        self.caclmgrd.ControlPlaneAclManager.get_chain_list = mock.MagicMock(return_value=["INPUT", "FORWARD", "OUTPUT"])
        self.caclmgrd.ControlPlaneAclManager.get_chassis_midplane_interface_ip = mock.MagicMock(return_value='')
        return self.caclmgrd.ControlPlaneAclManager("caclmgrd")

    @parameterized.expand(REDFISH_ACL_PORT_VECTORS)
    @patchfs
    def test_caclmgrd_redfish_acl_port(self, test_name, test_data, fs):
        """
            The REDFISH ACL is programmed on the REDFISH|config port bmcweb
            listens on, and on no other port. An unset or invalid port falls
            back to 443.
        """
        if not os.path.exists(DBCONFIG_PATH):
            fs.create_file(DBCONFIG_PATH)

        caclmgrd_daemon = self._make_daemon(test_data["config_db"])
        self.assertEqual(caclmgrd_daemon.RedfishPort, test_data["port"])

        iptables_rules_ret, _ = caclmgrd_daemon.get_acl_rules_and_translate_to_iptables_commands('', MockConfigDb())
        iptables_rules_ret = [tuple(i) for i in iptables_rules_ret]
        expected = [tuple(i) for i in test_data["return"]]
        self.assertTrue(set(expected).issubset(set(iptables_rules_ret)),
                        "Expected iptables rules not produced. Got: {}".format(iptables_rules_ret))

        # The REDFISH rules (and only those) carry the ACL source prefixes
        redfish_srcs = {r[r.index('-s') + 1] for r in expected}
        redfish_rules = [r for r in iptables_rules_ret if '-s' in r and r[r.index('-s') + 1] in redfish_srcs]
        self.assertEqual(sorted(redfish_rules), sorted(expected),
                         "REDFISH ACL rules on an unexpected port: {}".format(redfish_rules))

    @patchfs
    def test_handle_redfish_config_events(self, fs):
        """
            Drive handle_redfish_config_events (the REDFISH-table subscription
            handler) directly: a port change re-walks the ACLs, an unchanged
            port, another key or an invalid value that maps to the current port
            does not, a DEL falls back to 443, and with the redfish feature
            disabled the port is tracked without a re-walk.
        """
        if not os.path.exists(DBCONFIG_PATH):
            fs.create_file(DBCONFIG_PATH)

        config_db = REDFISH_ACL_TEST_VECTOR[0][1]["config_db"].copy()
        config_db["REDFISH"] = {"config": {"port": "8443"}}
        caclmgrd_daemon = self._make_daemon(config_db)
        self.assertTrue(caclmgrd_daemon.RedfishAllowed)
        self.assertEqual(caclmgrd_daemon.RedfishPort, "8443")

        def run_events(events):
            sub = mock.MagicMock()
            sub.pop.side_effect = events + [("", None, None)]
            notif = set()
            caclmgrd_daemon.handle_redfish_config_events(sub, "", notif)
            return notif

        # initial dump of the current entry: same port, nothing queued
        self.assertEqual(run_events([("config", "SET", (("port", "8443"),))]), set())
        self.assertEqual(caclmgrd_daemon.RedfishPort, "8443")

        def redfish_dports():
            rules, _ = caclmgrd_daemon.get_acl_rules_and_translate_to_iptables_commands('', MockConfigDb())
            return {r[r.index('--dport') + 1] for r in rules if '-s' in r and r[r.index('-s') + 1] == '10.20.0.0/16'}

        self.assertEqual(redfish_dports(), {"8443"})

        # port change: tracked, namespace queued, and the next walk uses it
        self.assertEqual(run_events([("config", "SET", (("port", "9443"),))]), {""})
        self.assertEqual(caclmgrd_daemon.RedfishPort, "9443")
        self.assertEqual(redfish_dports(), {"9443"})

        # another REDFISH key (certs): ignored
        self.assertEqual(run_events([("certs", "SET", (("ca_crt", "/etc/sonic/ca.crt"),))]), set())
        self.assertEqual(caclmgrd_daemon.RedfishPort, "9443")

        # port field removed: default port, queued
        self.assertEqual(run_events([("config", "SET", (("NULL", "NULL"),))]), {""})
        self.assertEqual(caclmgrd_daemon.RedfishPort, "443")

        # invalid port while on the default: still 443, nothing queued
        self.assertEqual(run_events([("config", "SET", (("port", "70000"),))]), set())
        self.assertEqual(caclmgrd_daemon.RedfishPort, "443")

        # back to a custom port, then the entry is deleted: default port, queued
        self.assertEqual(run_events([("config", "SET", (("port", "8443"),))]), {""})
        self.assertEqual(run_events([("config", "DEL", ())]), {""})
        self.assertEqual(caclmgrd_daemon.RedfishPort, "443")

        # several events in one drain: the last one wins
        self.assertEqual(run_events([("config", "SET", (("port", "1000"),)),
                                     ("config", "SET", (("port", "2000"),))]), {""})
        self.assertEqual(caclmgrd_daemon.RedfishPort, "2000")

        # feature disabled: port tracked, no re-walk and no REDFISH rules
        caclmgrd_daemon.block_redfish()
        self.assertEqual(run_events([("config", "SET", (("port", "8443"),))]), set())
        self.assertEqual(caclmgrd_daemon.RedfishPort, "8443")
        self.assertEqual(redfish_dports(), set())

        # enabling the feature later programs the tracked port
        caclmgrd_daemon.allow_redfish()
        self.assertEqual(redfish_dports(), {"8443"})
