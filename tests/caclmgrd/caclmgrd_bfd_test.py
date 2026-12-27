import copy
import os
import sys
from swsscommon import swsscommon

from parameterized import parameterized
from sonic_py_common.general import load_module_from_source
from unittest import TestCase, mock
from pyfakefs.fake_filesystem_unittest import patchfs

from .test_bfd_vectors import CACLMGRD_BFD_TEST_VECTOR
from tests.common.mock_configdb import MockConfigDb
from .iptables_restore_util import expand_restore_calls, assert_calls_in, assert_restore_only
from unittest.mock import MagicMock, patch

DBCONFIG_PATH = '/var/run/redis/sonic-db/database_config.json'

class TestCaclmgrdBfd(TestCase):
    """
        Test caclmgrd bfd
    """
    def setUp(self):
        swsscommon.ConfigDBConnector = MockConfigDb
        test_path = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        modules_path = os.path.dirname(test_path)
        scripts_path = os.path.join(modules_path, "scripts")
        sys.path.insert(0, modules_path)
        caclmgrd_path = os.path.join(scripts_path, 'caclmgrd')
        self.caclmgrd = load_module_from_source('caclmgrd', caclmgrd_path)

    @parameterized.expand(CACLMGRD_BFD_TEST_VECTOR)
    @patchfs
    def test_caclmgrd_bfd(self, test_name, test_data, fs):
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
                caclmgrd_daemon.allow_bfd_protocol('')
                mocked_subprocess.Popen.assert_has_calls(test_data["expected_bfd_subprocess_calls"], any_order=True)
                caclmgrd_daemon.bfdAllowed = True
                mocked_subprocess.Popen.reset_mock()
                popen_mock.returncode = 0  # the rebuild's restore succeeds
                caclmgrd_daemon.num_changes[''] = 1
                caclmgrd_daemon.check_and_update_control_plane_acls('', 1)

                popen_calls = expand_restore_calls(mocked_subprocess.mock_calls)
                assert_restore_only(self, mocked_subprocess.Popen.call_args_list)
                assert_calls_in(self, test_data["expected_bfd_subprocess_calls"], popen_calls)

                #Ensure BFD rules are installed before ip2me rules to avoid traffic loss during update of control plane acl rules
                bfd_ipv4_idx = 0
                bfd_ipv6_idx = 0
                ip2me_ipv4_idx = 0
                ip2me_ipv6_idx = 0
                idx = 0
                for call in popen_calls:
                    if test_data["expected_subprocess_calls"][0] == call:
                        bfd_ipv4_idx = idx
                    elif test_data["expected_subprocess_calls"][1] == call:
                        bfd_ipv6_idx = idx
                    elif test_data["expected_subprocess_calls"][2] == call:
                        ip2me_ipv4_idx = idx
                    elif test_data["expected_subprocess_calls"][3] == call:
                        ip2me_ipv6_idx = idx
                    idx = idx+1
                assert (bfd_ipv4_idx != 0 and bfd_ipv6_idx != 0 and ip2me_ipv4_idx !=0 and ip2me_ipv6_idx != 0)
                assert (bfd_ipv4_idx < ip2me_ipv4_idx and bfd_ipv6_idx < ip2me_ipv6_idx)

    @parameterized.expand([
        ("frrcfgd", {"frr_mgmt_framework_config": "true"}, {}, True),
        ("software_bfd", {}, {"software_bfd": {"status": "enabled"}}, True),
        ("software_bfd_disabled", {}, {"software_bfd": {"status": "disabled"}}, False),
        ("frrcfgd_false", {"frr_mgmt_framework_config": "false"}, {}, False),
        ("default", {}, {}, False),
    ])
    @patchfs
    def test_caclmgrd_bfd_allowed_when_bfdd_enabled(self, test_name, metadata, sys_defaults, expected, fs):
        """
            FRR bfdd sessions are not written to STATE_DB, so BFD is allowed from the start
            when bfdd runs, and the first ACL update installs the BFD rules before ip2me
        """
        if not os.path.exists(DBCONFIG_PATH):
            fs.create_file(DBCONFIG_PATH) # fake database_config.json

        test_data = CACLMGRD_BFD_TEST_VECTOR[0][1]
        config_db = copy.deepcopy(test_data["config_db"])
        config_db["DEVICE_METADATA"]["localhost"].update(metadata)
        if sys_defaults:
            config_db["SYSTEM_DEFAULTS"] = sys_defaults
        MockConfigDb.set_config_db(config_db)

        with mock.patch("caclmgrd.ControlPlaneAclManager.run_commands_pipe", return_value='sonic'):
            with mock.patch("caclmgrd.subprocess") as mocked_subprocess:
                popen_mock = mock.Mock()
                popen_mock.configure_mock(**test_data["popen_attributes"])
                mocked_subprocess.Popen.return_value = popen_mock
                mocked_subprocess.PIPE = -1
                mocked_subprocess.call.return_value = test_data["call_rc"]

                caclmgrd_daemon = self.caclmgrd.ControlPlaneAclManager("caclmgrd")
                self.assertEqual(caclmgrd_daemon.bfdAllowed, expected)

                caclmgrd_daemon.num_changes[''] = 1
                caclmgrd_daemon.check_and_update_control_plane_acls('', 1)

                calls = mocked_subprocess.Popen.call_args_list
                bfd_ipv4, bfd_ipv6, ip2me_ipv4, ip2me_ipv6 = test_data["expected_subprocess_calls"]
                if expected:
                    self.assertLess(calls.index(bfd_ipv4), calls.index(ip2me_ipv4))
                    self.assertLess(calls.index(bfd_ipv6), calls.index(ip2me_ipv6))
                else:
                    self.assertNotIn(bfd_ipv4, calls)
                    self.assertNotIn(bfd_ipv6, calls)

    def run_with_state_db_events(self, bfd_allowed, bfd_pops):
        """
            Run the main loop for one STATE_DB event. bfd_pops maps a STATE_DB table name to the
            entries that its subscriber returns
        """
        subscribers = {}

        def make_subscriber(db, table):
            subscriber = MagicMock()
            subscriber.getTableNameSeparator.return_value = "|"
            subscriber.pop.side_effect = list(bfd_pops.get(table, [])) + [('', None, None)] * 10
            subscribers.setdefault(table, []).append(subscriber)
            return subscriber

        with patch("caclmgrd.swsscommon") as mock_swsscommon, patch("os.geteuid", return_value=0):
            mock_swsscommon.SonicDBConfig.getDbId.side_effect = lambda db_name: 6 if db_name == "STATE_DB" else 4
            mock_swsscommon.Select.OBJECT = 1
            # One STATE_DB event, then StopIteration ends the loop
            mock_swsscommon.Select.return_value.select.side_effect = [(1, MagicMock())]
            mock_swsscommon.SubscriberStateTable.side_effect = make_subscriber
            redis_obj = mock_swsscommon.CastSelectableToRedisSelectObj.return_value
            redis_obj.getDbConnector.return_value.getNamespace.return_value = ""
            redis_obj.getDbConnector.return_value.getDbId.return_value = 6

            manager = self.caclmgrd.ControlPlaneAclManager("caclmgrd")
            manager.DualToR = False
            manager.bfdAllowed = bfd_allowed
            manager.update_control_plane_acls = MagicMock()
            manager.allow_bfd_protocol = MagicMock()
            with self.assertRaises(StopIteration):
                manager.run()
            return manager, subscribers, mock_swsscommon.Select.return_value

    def test_caclmgrd_bfd_software_session(self):
        """
            A software BFD session (BfdOrch writes BFD_SOFTWARE_SESSION_TABLE) allows BFD
        """
        MockConfigDb.set_config_db(CACLMGRD_BFD_TEST_VECTOR[0][1]["config_db"])

        manager, subscribers, sel = self.run_with_state_db_events(
            False, {"BFD_SOFTWARE_SESSION_TABLE": [("default|default|10.0.0.1", "SET", [("type", "async_active")])]})

        manager.allow_bfd_protocol.assert_called_once_with('')
        self.assertTrue(manager.bfdAllowed)
        sel.removeSelectable.assert_any_call(subscribers["BFD_SESSION_TABLE"][0])
        sel.removeSelectable.assert_any_call(subscribers["BFD_SOFTWARE_SESSION_TABLE"][0])

    def test_caclmgrd_bfd_no_session_subscription_when_allowed(self):
        """
            When BFD is allowed at startup, the BFD session tables are not subscribed
        """
        MockConfigDb.set_config_db(CACLMGRD_BFD_TEST_VECTOR[0][1]["config_db"])

        manager, subscribers, sel = self.run_with_state_db_events(True, {})

        manager.allow_bfd_protocol.assert_not_called()
        self.assertNotIn("BFD_SESSION_TABLE", subscribers)
        self.assertNotIn("BFD_SOFTWARE_SESSION_TABLE", subscribers)

