import unittest
from unittest.mock import patch, MagicMock, call
import subprocess
import sys
import os
import json

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'scripts')))

import gnoi_shutdown_daemon
from sonic_platform_base.module_base import ModuleBase

# Common fixtures
mock_message = {
    "type": "pmessage",
    "channel": f"__keyspace@{gnoi_shutdown_daemon.CONFIG_DB_INDEX}__:CHASSIS_MODULE|DPU0",
    "data": "hset",
}
mock_config_entry = {
    "admin_status": "down"
}
mock_ip_entry = {"ips": ["10.0.0.1"]}
mock_port_entry = {"gnmi_port": "12345"}


class TestGnoiShutdownDaemon(unittest.TestCase):

    def setUp(self):
        # Ensure a clean state for each test
        gnoi_shutdown_daemon.main = gnoi_shutdown_daemon.__dict__["main"]

    def test_execute_command_success(self):
        """Test successful execution of a gNOI command."""
        with patch("gnoi_shutdown_daemon.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout="success", stderr="")
            rc, stdout, stderr = gnoi_shutdown_daemon.execute_command(["dummy"])
            self.assertEqual(rc, 0)
            self.assertEqual(stdout, "success")
            self.assertEqual(stderr, "")

    def test_execute_command_timeout(self):
        """Test gNOI command timeout."""
        with patch("gnoi_shutdown_daemon.subprocess.run", side_effect=subprocess.TimeoutExpired(cmd=["dummy"], timeout=60)):
            rc, stdout, stderr = gnoi_shutdown_daemon.execute_command(["dummy"])
            self.assertEqual(rc, -1)
            self.assertEqual(stdout, "")
            self.assertIn("Command timed out", stderr)

    def test_execute_command_exception(self):
        """Test gNOI command failure due to an exception."""
        with patch("gnoi_shutdown_daemon.subprocess.run", side_effect=Exception("Test error")):
            rc, stdout, stderr = gnoi_shutdown_daemon.execute_command(["dummy"])
            self.assertEqual(rc, -2)
            self.assertEqual(stdout, "")
            self.assertIn("Command failed: Test error", stderr)

    def test_get_halt_timeout_from_platform_json(self):
        """Test _get_halt_timeout with platform.json containing timeout."""
        from unittest.mock import mock_open

        mock_chassis = MagicMock()
        mock_chassis.get_name.return_value = "test_platform"

        mock_platform_instance = MagicMock()
        mock_platform_instance.get_chassis.return_value = mock_chassis

        mock_platform_class = MagicMock(return_value=mock_platform_instance)
        mock_platform_module = MagicMock()
        mock_platform_module.Platform = mock_platform_class

        platform_json_content = {"dpu_halt_services_timeout": 120}

        with patch.dict('sys.modules', {'sonic_platform': MagicMock(), 'sonic_platform.platform': mock_platform_module}):
            with patch("gnoi_shutdown_daemon.os.path.exists", return_value=True):
                with patch("builtins.open", mock_open(read_data=json.dumps(platform_json_content))):
                    timeout = gnoi_shutdown_daemon._get_halt_timeout()
                    self.assertEqual(timeout, 120)

    def test_get_halt_timeout_default(self):
        """Test _get_halt_timeout returns default when platform.json not found."""
        mock_chassis = MagicMock()
        mock_chassis.get_name.return_value = "test_platform"

        mock_platform_instance = MagicMock()
        mock_platform_instance.get_chassis.return_value = mock_chassis

        mock_platform_class = MagicMock(return_value=mock_platform_instance)
        mock_platform_module = MagicMock()
        mock_platform_module.Platform = mock_platform_class

        with patch.dict('sys.modules', {'sonic_platform': MagicMock(), 'sonic_platform.platform': mock_platform_module}):
            with patch("gnoi_shutdown_daemon.os.path.exists", return_value=False):
                timeout = gnoi_shutdown_daemon._get_halt_timeout()
                self.assertEqual(timeout, gnoi_shutdown_daemon.STATUS_POLL_TIMEOUT_SEC)

    def test_get_halt_timeout_exception(self):
        """Test _get_halt_timeout returns default on exception."""
        # Mock sonic_platform import to succeed, then mock file operation to raise exception
        mock_chassis = MagicMock()
        mock_chassis.get_name.return_value = "test-platform"
        mock_platform_class = MagicMock()
        mock_platform_class.return_value.get_chassis.return_value = mock_chassis

        with patch.dict('sys.modules', {'sonic_platform': MagicMock(), 'sonic_platform.platform': MagicMock(Platform=mock_platform_class)}), \
             patch('gnoi_shutdown_daemon.open', side_effect=OSError("File system error")):
            timeout = gnoi_shutdown_daemon._get_halt_timeout()
            self.assertEqual(timeout, gnoi_shutdown_daemon.STATUS_POLL_TIMEOUT_SEC)

    @patch('gnoi_shutdown_daemon.daemon_base.db_connect')
    @patch('gnoi_shutdown_daemon.GnoiRebootHandler')
    @patch('gnoi_shutdown_daemon.swsscommon.ConfigDBConnector')
    @patch('threading.Thread')
    def test_main_loop_flow(self, mock_thread, mock_config_db_connector_class, mock_gnoi_reboot_handler, mock_db_connect):
        """Test the main loop processing of a shutdown event."""
        # Mock DB connections
        mock_state_db = MagicMock()
        mock_config_db = MagicMock()
        mock_db_connect.side_effect = [mock_state_db, mock_config_db]

        # Mock config_db.hget to return admin_status=down to trigger thread creation
        mock_config_db.hget.return_value = "down"

        # Mock ConfigDBConnector for pubsub
        mock_config_db_connector = MagicMock()
        mock_config_db_connector.db_name = "CONFIG_DB"
        mock_pubsub = MagicMock()
        mock_pubsub.get_message.side_effect = [mock_message, KeyboardInterrupt]
        mock_redis_client = MagicMock()
        mock_redis_client.pubsub.return_value = mock_pubsub
        mock_config_db_connector.get_redis_client.return_value = mock_redis_client
        mock_config_db_connector_class.return_value = mock_config_db_connector

        # Mock chassis
        mock_chassis = MagicMock()
        mock_platform_instance = MagicMock()
        mock_platform_instance.get_chassis.return_value = mock_chassis

        # Create mock for sonic_platform.platform module
        mock_platform_submodule = MagicMock()
        mock_platform_submodule.Platform.return_value = mock_platform_instance

        # Create mock for sonic_platform parent module
        mock_sonic_platform = MagicMock()
        mock_sonic_platform.platform = mock_platform_submodule

        # Mock the reboot handler's _handle_transition to avoid actual execution
        mock_handler_instance = MagicMock()
        mock_gnoi_reboot_handler.return_value = mock_handler_instance

        # Temporarily add mocks to sys.modules for the duration of this test
        with patch.dict('sys.modules', {
            'sonic_platform': mock_sonic_platform,
            'sonic_platform.platform': mock_platform_submodule
        }):
            with self.assertRaises(KeyboardInterrupt):
                gnoi_shutdown_daemon.main()

        # Verify initialization
        mock_config_db_connector_class.assert_called_once_with(use_unix_socket_path=True)
        mock_db_connect.assert_has_calls([call("STATE_DB", use_tcp=False, authenticate=True), call("CONFIG_DB", use_tcp=False)])
        mock_gnoi_reboot_handler.assert_called_with(mock_state_db, mock_config_db, mock_chassis)

        # Verify that a thread was created to handle the transition
        mock_thread.assert_called_once()
        # Verify the thread was started
        mock_thread.return_value.start.assert_called_once()

    @patch('gnoi_shutdown_daemon._get_halt_timeout', return_value=60)
    @patch('gnoi_shutdown_daemon.get_dpu_ip')
    @patch('gnoi_shutdown_daemon.get_dpu_gnmi_ports')
    @patch('gnoi_shutdown_daemon.execute_command')
    @patch('gnoi_shutdown_daemon.time.sleep')
    @patch('gnoi_shutdown_daemon.time.monotonic')
    def test_handle_transition_success(self, mock_monotonic, mock_sleep, mock_execute_command, mock_get_gnmi_port, mock_get_dpu_ip, mock_get_halt_timeout):
        """Test the full successful transition handling."""
        mock_db = MagicMock()
        mock_config_db = MagicMock()
        mock_chassis = MagicMock()

        # Mock return values
        mock_get_dpu_ip.return_value = "10.0.0.1"
        mock_get_gnmi_port.return_value = ["8080", "50052"]

        # Mock table.get() for gnoi_halt_in_progress check
        mock_table = MagicMock()
        mock_table.get.return_value = (True, [("gnoi_halt_in_progress", "True")])

        # Mock time for polling
        mock_monotonic.side_effect = [
            0, 1,  # For _wait_for_gnoi_halt_in_progress
            2, 3   # For _poll_reboot_status
        ]

        # Configured port probe fails, native port probe and operations succeed
        mock_execute_command.side_effect = [
            (-1, "", "unavailable"),
            (0, "time", ""),
            (0, "reboot sent", ""),
            (0, "reboot complete", "")
        ]

        # Mock module for clear operation
        mock_module = MagicMock()
        mock_module.get_oper_status.return_value = ModuleBase.MODULE_STATUS_ONLINE
        mock_chassis.get_module_index.return_value = 0
        mock_chassis.get_module.return_value = mock_module

        with patch('gnoi_shutdown_daemon.swsscommon.Table', return_value=mock_table):
            handler = gnoi_shutdown_daemon.GnoiRebootHandler(mock_db, mock_config_db, mock_chassis)
            result = handler._handle_transition("DPU0")

        self.assertTrue(result)
        mock_module.clear_module_gnoi_halt_in_progress.assert_called_once()
        self.assertEqual(mock_execute_command.call_count, 4)
        commands = [call.args[0] for call in mock_execute_command.call_args_list]
        self.assertIn("-target=10.0.0.1:8080", commands[0])
        self.assertIn("-rpc", commands[0])
        self.assertIn("Time", commands[0])
        self.assertIn("-target=10.0.0.1:50052", commands[1])
        self.assertIn("-target=10.0.0.1:50052", commands[2])
        self.assertIn("Reboot", commands[2])
        self.assertIn("-target=10.0.0.1:50052", commands[3])
        self.assertIn("RebootStatus", commands[3])

    @patch('gnoi_shutdown_daemon._get_halt_timeout', return_value=60)
    @patch('gnoi_shutdown_daemon.get_dpu_ip')
    @patch('gnoi_shutdown_daemon.get_dpu_gnmi_ports')
    @patch('gnoi_shutdown_daemon.time.sleep')
    @patch('gnoi_shutdown_daemon.time.monotonic')
    @patch('gnoi_shutdown_daemon.execute_command')
    def test_handle_transition_gnoi_halt_timeout(self, mock_execute_command, mock_monotonic, mock_sleep, mock_get_gnmi_port, mock_get_dpu_ip, mock_get_halt_timeout):
        """Test transition proceeds despite gnoi_halt_in_progress timeout."""
        mock_db = MagicMock()
        mock_config_db = MagicMock()
        mock_chassis = MagicMock()

        mock_get_dpu_ip.return_value = "10.0.0.1"
        mock_get_gnmi_port.return_value = ["8080", "50052"]

        # Mock table.get() to never return True (simulates timeout in wait)
        mock_table = MagicMock()
        mock_table.get.return_value = (True, [("gnoi_halt_in_progress", "False")])

        # Simulate timeout in _wait_for_gnoi_halt_in_progress, then success in _poll_reboot_status
        mock_monotonic.side_effect = [
            # _wait_for_gnoi_halt_in_progress times out
            0, 1, 2, gnoi_shutdown_daemon.STATUS_POLL_TIMEOUT_SEC + 1,
            # _poll_reboot_status succeeds
            0, 1
        ]

        # Port probe, Reboot command, and status succeed
        mock_execute_command.side_effect = [
            (0, "time", ""),
            (0, "reboot sent", ""),
            (0, "reboot complete", "")
        ]

        # Mock module for clear operation
        mock_module = MagicMock()
        mock_module.get_oper_status.return_value = ModuleBase.MODULE_STATUS_ONLINE
        mock_chassis.get_module_index.return_value = 0
        mock_chassis.get_module.return_value = mock_module

        with patch('gnoi_shutdown_daemon.swsscommon.Table', return_value=mock_table):
            handler = gnoi_shutdown_daemon.GnoiRebootHandler(mock_db, mock_config_db, mock_chassis)
            result = handler._handle_transition("DPU0")

        # Should still succeed - code proceeds anyway after timeout warning
        self.assertTrue(result)
        mock_module.clear_module_gnoi_halt_in_progress.assert_called_once()

    def test_get_dpu_ip_and_port(self):
        """Test DPU IP and gNMI port retrieval."""
        # Test IP retrieval
        mock_config = MagicMock()
        mock_config.hget.return_value = "10.0.0.1"

        ip = gnoi_shutdown_daemon.get_dpu_ip(mock_config, "DPU0")
        self.assertEqual(ip, "10.0.0.1")
        mock_config.hget.assert_called_with("DHCP_SERVER_IPV4_PORT|bridge-midplane|dpu0", "ips@")

        # Test port retrieval
        mock_config = MagicMock()
        mock_config.hget.return_value = "12345"

        ports = gnoi_shutdown_daemon.get_dpu_gnmi_ports(mock_config, "DPU0")
        self.assertEqual(ports, ["12345", "8080", "50052"])

        # Test port fallback
        mock_config = MagicMock()
        mock_config.hget.return_value = None

        ports = gnoi_shutdown_daemon.get_dpu_gnmi_ports(mock_config, "DPU0")
        self.assertEqual(ports, ["8080", "50052"])

    @patch('gnoi_shutdown_daemon._get_halt_timeout', return_value=60)
    @patch('gnoi_shutdown_daemon.get_dpu_ip', return_value=None)
    @patch('gnoi_shutdown_daemon.get_dpu_gnmi_ports', return_value=["8080", "50052"])
    def test_handle_transition_ip_failure(self, mock_get_gnmi_port, mock_get_dpu_ip, mock_get_halt_timeout):
        """Test handle_transition failure on DPU IP retrieval."""
        mock_db = MagicMock()
        mock_config_db = MagicMock()
        mock_chassis = MagicMock()

        # Mock module for clear operation
        mock_module = MagicMock()
        mock_module.get_oper_status.return_value = ModuleBase.MODULE_STATUS_ONLINE
        mock_chassis.get_module_index.return_value = 0
        mock_chassis.get_module.return_value = mock_module

        handler = gnoi_shutdown_daemon.GnoiRebootHandler(mock_db, mock_config_db, mock_chassis)

        # Mock _wait_for_gnoi_halt_in_progress to return immediately to prevent hanging
        handler._wait_for_gnoi_halt_in_progress = MagicMock(return_value=True)

        result = handler._handle_transition("DPU0")

        self.assertFalse(result)
        # Verify that clear_module_gnoi_halt_in_progress was called
        mock_module.clear_module_gnoi_halt_in_progress.assert_called_once()

    @patch('gnoi_shutdown_daemon.get_dpu_ip', return_value="10.0.0.1")
    @patch('gnoi_shutdown_daemon.get_dpu_gnmi_ports', return_value=["8080", "50052"])
    @patch('gnoi_shutdown_daemon.execute_command', return_value=(-1, "", "error"))
    def test_send_reboot_command_failure(self, mock_execute, mock_get_port, mock_get_ip):
        """Test failure of _send_reboot_command."""
        handler = gnoi_shutdown_daemon.GnoiRebootHandler(MagicMock(), MagicMock(), MagicMock())
        result = handler._send_reboot_command("DPU0", "10.0.0.1", "50052")
        self.assertFalse(result)
        self.assertEqual(mock_execute.call_count, 1)

    def test_get_dpu_gnmi_ports_variants(self):
        """Test DPU gNMI port retrieval with name variants."""
        mock_config = MagicMock()
        mock_config.hget.side_effect = [
            None,  # dpu0 fails
            None,  # DPU0 fails
            "12345"  # DPU0 succeeds
        ]

        ports = gnoi_shutdown_daemon.get_dpu_gnmi_ports(mock_config, "DPU0")
        self.assertEqual(ports, ["12345", "8080", "50052"])
        self.assertEqual(mock_config.hget.call_count, 3)

    @patch('gnoi_shutdown_daemon.daemon_base.db_connect')
    @patch('gnoi_shutdown_daemon.swsscommon.ConfigDBConnector')
    def test_main_loop_no_dpu_name(self, mock_config_db_connector_class, mock_db_connect):
        """Test main loop with a malformed key."""
        mock_chassis = MagicMock()
        mock_platform_instance = MagicMock()
        mock_platform_instance.get_chassis.return_value = mock_chassis

        # Create mock for sonic_platform.platform module
        mock_platform_submodule = MagicMock()
        mock_platform_submodule.Platform.return_value = mock_platform_instance

        # Create mock for sonic_platform parent module
        mock_sonic_platform = MagicMock()
        mock_sonic_platform.platform = mock_platform_submodule

        mock_pubsub = MagicMock()
        # Malformed message, then stop
        malformed_message = mock_message.copy()
        malformed_message["channel"] = f"__keyspace@{gnoi_shutdown_daemon.CONFIG_DB_INDEX}__:CHASSIS_MODULE|"
        mock_pubsub.get_message.side_effect = [malformed_message, KeyboardInterrupt]

        # Mock DB connections
        mock_state_db = MagicMock()
        mock_config_db = MagicMock()
        mock_db_connect.side_effect = [mock_state_db, mock_config_db]

        # Mock ConfigDBConnector for pubsub
        mock_config_db_connector = MagicMock()
        mock_config_db_connector.db_name = "CONFIG_DB"
        mock_redis_client = MagicMock()
        mock_redis_client.pubsub.return_value = mock_pubsub
        mock_config_db_connector.get_redis_client.return_value = mock_redis_client
        mock_config_db_connector_class.return_value = mock_config_db_connector

        with patch.dict('sys.modules', {
            'sonic_platform': mock_sonic_platform,
            'sonic_platform.platform': mock_platform_submodule
        }):
            with self.assertRaises(KeyboardInterrupt):
                gnoi_shutdown_daemon.main()

    @patch('gnoi_shutdown_daemon.daemon_base.db_connect')
    @patch('gnoi_shutdown_daemon.swsscommon.ConfigDBConnector')
    def test_main_loop_get_transition_exception(self, mock_config_db_connector_class, mock_db_connect):
        """Test main loop when hget raises an exception."""
        mock_chassis = MagicMock()
        mock_platform_instance = MagicMock()
        mock_platform_instance.get_chassis.return_value = mock_chassis

        # Create mock for sonic_platform.platform module
        mock_platform_submodule = MagicMock()
        mock_platform_submodule.Platform.return_value = mock_platform_instance

        # Create mock for sonic_platform parent module
        mock_sonic_platform = MagicMock()
        mock_sonic_platform.platform = mock_platform_submodule

        mock_pubsub = MagicMock()
        mock_pubsub.get_message.side_effect = [mock_message, KeyboardInterrupt]

        # Mock config_db to raise exception on hget
        mock_config_db = MagicMock()
        mock_state_db = MagicMock()
        mock_db_connect.side_effect = [mock_state_db, mock_config_db]
        mock_config_db.hget.side_effect = AttributeError("DB error")

        # Mock ConfigDBConnector for pubsub
        mock_config_db_connector = MagicMock()
        mock_config_db_connector.db_name = "CONFIG_DB"
        mock_redis_client = MagicMock()
        mock_redis_client.pubsub.return_value = mock_pubsub
        mock_config_db_connector.get_redis_client.return_value = mock_redis_client
        mock_config_db_connector_class.return_value = mock_config_db_connector

        with patch.dict('sys.modules', {
            'sonic_platform': mock_sonic_platform,
            'sonic_platform.platform': mock_platform_submodule
        }):
            with self.assertRaises(KeyboardInterrupt):
                gnoi_shutdown_daemon.main()

    @patch('gnoi_shutdown_daemon._get_halt_timeout', return_value=60)
    @patch('gnoi_shutdown_daemon.execute_command', return_value=(-1, "", "RPC error"))
    def test_poll_reboot_status_failure(self, mock_execute_command, mock_get_halt_timeout):
        """Test _poll_reboot_status with a command failure."""
        handler = gnoi_shutdown_daemon.GnoiRebootHandler(MagicMock(), MagicMock(), MagicMock())
        with patch('gnoi_shutdown_daemon.time.monotonic', side_effect=[0, 1, 61]):
            result = handler._poll_reboot_status("DPU0", "10.0.0.1", "8080")
        self.assertFalse(result)
        status_cmd = mock_execute_command.call_args.args[0]
        self.assertIn("-insecure", status_cmd)
        self.assertNotIn("-notls", status_cmd)

    def test_sonic_platform_import_mock(self):
        """Simple test to verify sonic_platform import mocking works."""
        # Create mock chassis
        mock_chassis = MagicMock()
        mock_chassis.get_name.return_value = "test_chassis"

        # Create mock platform instance that returns our chassis
        mock_platform_instance = MagicMock()
        mock_platform_instance.get_chassis.return_value = mock_chassis

        # Create mock Platform class
        mock_platform_class = MagicMock(return_value=mock_platform_instance)

        # Create mock for sonic_platform.platform module
        mock_platform_submodule = MagicMock()
        mock_platform_submodule.Platform = mock_platform_class

        # Create mock for sonic_platform parent module
        mock_sonic_platform = MagicMock()
        mock_sonic_platform.platform = mock_platform_submodule

        # Test that we can mock the import
        with patch.dict('sys.modules', {
            'sonic_platform': mock_sonic_platform,
            'sonic_platform.platform': mock_platform_submodule
        }):
            # Simulate what the actual code does
            from sonic_platform import platform
            chassis = platform.Platform().get_chassis()

            # Verify it worked
            self.assertEqual(chassis, mock_chassis)
            self.assertEqual(chassis.get_name(), "test_chassis")
            mock_platform_class.assert_called_once()
            mock_platform_instance.get_chassis.assert_called_once()

    def test_get_dpu_ip_with_string_ips(self):
        """Test get_dpu_ip when ips is a string instead of list."""
        mock_config = MagicMock()
        mock_config.hget.return_value = "10.0.0.5"

        ip = gnoi_shutdown_daemon.get_dpu_ip(mock_config, "DPU1")
        self.assertEqual(ip, "10.0.0.5")

    def test_get_dpu_ip_empty_entry(self):
        """Test get_dpu_ip when entry is empty."""
        mock_config = MagicMock()
        mock_config.hget.return_value = None

        ip = gnoi_shutdown_daemon.get_dpu_ip(mock_config, "DPU1")
        self.assertIsNone(ip)

    def test_get_dpu_ip_no_ips_field(self):
        """Test get_dpu_ip when hget returns None (field doesn't exist)."""
        mock_config = MagicMock()
        mock_config.hget.return_value = None

        ip = gnoi_shutdown_daemon.get_dpu_ip(mock_config, "DPU1")
        self.assertIsNone(ip)

    def test_get_dpu_ip_exception(self):
        """Test get_dpu_ip when exception occurs."""
        mock_config = MagicMock()
        mock_config.hget.side_effect = AttributeError("Database error")

        ip = gnoi_shutdown_daemon.get_dpu_ip(mock_config, "DPU1")
        self.assertIsNone(ip)

    def test_get_dpu_gnmi_ports_exception(self):
        """Test get_dpu_gnmi_ports when exception occurs."""
        mock_config = MagicMock()
        mock_config.hget.side_effect = AttributeError("Database error")

        ports = gnoi_shutdown_daemon.get_dpu_gnmi_ports(mock_config, "DPU1")
        self.assertEqual(ports, ["8080", "50052"])

    def test_send_reboot_command_success(self):
        """Test successful _send_reboot_command."""
        with patch('gnoi_shutdown_daemon.execute_command', return_value=(0, "success", "")) as mock_execute_command:
            handler = gnoi_shutdown_daemon.GnoiRebootHandler(MagicMock(), MagicMock(), MagicMock())
            result = handler._send_reboot_command("DPU0", "10.0.0.1", "50052")
            self.assertTrue(result)
            reboot_cmd = mock_execute_command.call_args.args[0]
            self.assertIn("-insecure", reboot_cmd)
            self.assertNotIn("-notls", reboot_cmd)

    def test_find_working_port_falls_back_to_native_port(self):
        """Test that a failed configured port probe falls back to native gNMI."""
        with patch('gnoi_shutdown_daemon.execute_command', side_effect=[
            (-1, "", "unavailable"),
            (0, "success", ""),
        ]) as mock_execute_command:
            handler = gnoi_shutdown_daemon.GnoiRebootHandler(MagicMock(), MagicMock(), MagicMock())
            result = handler._find_working_port("DPU0", "10.0.0.1", ["8080", "50052"])

        self.assertEqual(result, "50052")
        commands = [call.args[0] for call in mock_execute_command.call_args_list]
        self.assertIn("-target=10.0.0.1:8080", commands[0])
        self.assertIn("-target=10.0.0.1:50052", commands[1])
        self.assertTrue(all("Reboot" not in command for command in commands))

    def test_handle_transition_clears_halt_flag_when_all_ports_fail(self):
        """Test cleanup when no configured or common gNMI port responds."""
        handler = gnoi_shutdown_daemon.GnoiRebootHandler(MagicMock(), MagicMock(), MagicMock())
        handler._should_skip_gnoi_shutdown = MagicMock(return_value=False)
        handler._wait_for_gnoi_halt_in_progress = MagicMock(return_value=True)
        handler._find_working_port = MagicMock(return_value=None)
        handler._clear_halt_flag = MagicMock(return_value=True)

        with patch('gnoi_shutdown_daemon.get_dpu_ip', return_value="10.0.0.1"), \
                patch('gnoi_shutdown_daemon.get_dpu_gnmi_ports', return_value=["8080", "50052"]):
            result = handler._handle_transition("DPU0")

        self.assertFalse(result)
        handler._find_working_port.assert_called_once_with(
            "DPU0", "10.0.0.1", ["8080", "50052"])
        handler._clear_halt_flag.assert_called_once_with("DPU0")

    @patch('gnoi_shutdown_daemon._get_halt_timeout', return_value=60)
    @patch('gnoi_shutdown_daemon.get_dpu_ip', return_value="10.0.0.1")
    @patch('gnoi_shutdown_daemon.get_dpu_gnmi_ports', side_effect=Exception("Port lookup failed"))
    def test_handle_transition_config_exception(self, mock_get_port, mock_get_ip, mock_get_halt_timeout):
        """Test handle_transition when configuration lookup raises exception."""
        mock_db = MagicMock()
        mock_config_db = MagicMock()
        mock_chassis = MagicMock()

        # Mock module for clear operation
        mock_module = MagicMock()
        mock_module.get_oper_status.return_value = ModuleBase.MODULE_STATUS_ONLINE
        mock_chassis.get_module_index.return_value = 0
        mock_chassis.get_module.return_value = mock_module

        handler = gnoi_shutdown_daemon.GnoiRebootHandler(mock_db, mock_config_db, mock_chassis)

        # Mock _wait_for_gnoi_halt_in_progress to return immediately to prevent hanging
        handler._wait_for_gnoi_halt_in_progress = MagicMock(return_value=True)

        result = handler._handle_transition("DPU0")

        self.assertFalse(result)
        # Verify that clear_module_gnoi_halt_in_progress was called
        mock_module.clear_module_gnoi_halt_in_progress.assert_called_once()

    def test_should_skip_gnoi_shutdown_offline(self):
        """Test _should_skip_gnoi_shutdown returns True for Offline DPU."""
        mock_chassis = MagicMock()
        mock_module = MagicMock()
        mock_module.get_oper_status.return_value = ModuleBase.MODULE_STATUS_OFFLINE
        mock_chassis.get_module_index.return_value = 0
        mock_chassis.get_module.return_value = mock_module

        handler = gnoi_shutdown_daemon.GnoiRebootHandler(MagicMock(), MagicMock(), mock_chassis)
        self.assertTrue(handler._should_skip_gnoi_shutdown("DPU0"))

    def test_should_skip_gnoi_shutdown_powered_down(self):
        """Test _should_skip_gnoi_shutdown returns True for PoweredDown DPU."""
        mock_chassis = MagicMock()
        mock_module = MagicMock()
        mock_module.get_oper_status.return_value = ModuleBase.MODULE_STATUS_POWERED_DOWN
        mock_chassis.get_module_index.return_value = 0
        mock_chassis.get_module.return_value = mock_module

        handler = gnoi_shutdown_daemon.GnoiRebootHandler(MagicMock(), MagicMock(), mock_chassis)
        self.assertTrue(handler._should_skip_gnoi_shutdown("DPU0"))

    def test_should_skip_gnoi_shutdown_online(self):
        """Test _should_skip_gnoi_shutdown returns False for Online DPU."""
        mock_chassis = MagicMock()
        mock_module = MagicMock()
        mock_module.get_oper_status.return_value = ModuleBase.MODULE_STATUS_ONLINE
        mock_chassis.get_module_index.return_value = 0
        mock_chassis.get_module.return_value = mock_module

        handler = gnoi_shutdown_daemon.GnoiRebootHandler(MagicMock(), MagicMock(), mock_chassis)
        self.assertFalse(handler._should_skip_gnoi_shutdown("DPU0"))

    def test_should_skip_gnoi_shutdown_fault(self):
        """Test _should_skip_gnoi_shutdown returns False for Fault DPU."""
        mock_chassis = MagicMock()
        mock_module = MagicMock()
        mock_module.get_oper_status.return_value = ModuleBase.MODULE_STATUS_FAULT
        mock_chassis.get_module_index.return_value = 0
        mock_chassis.get_module.return_value = mock_module

        handler = gnoi_shutdown_daemon.GnoiRebootHandler(MagicMock(), MagicMock(), mock_chassis)
        self.assertFalse(handler._should_skip_gnoi_shutdown("DPU0"))

    def test_should_skip_gnoi_shutdown_bad_index(self):
        """Test _should_skip_gnoi_shutdown returns None when module index is negative."""
        mock_chassis = MagicMock()
        mock_chassis.get_module_index.return_value = -1

        handler = gnoi_shutdown_daemon.GnoiRebootHandler(MagicMock(), MagicMock(), mock_chassis)
        self.assertIsNone(handler._should_skip_gnoi_shutdown("DPU0"))

    def test_should_skip_gnoi_shutdown_no_module(self):
        """Test _should_skip_gnoi_shutdown returns None when module is None."""
        mock_chassis = MagicMock()
        mock_chassis.get_module_index.return_value = 0
        mock_chassis.get_module.return_value = None

        handler = gnoi_shutdown_daemon.GnoiRebootHandler(MagicMock(), MagicMock(), mock_chassis)
        self.assertIsNone(handler._should_skip_gnoi_shutdown("DPU0"))

    def test_handle_transition_dpu_already_offline(self):
        """Test that gNOI shutdown is skipped when DPU is already offline."""
        mock_db = MagicMock()
        mock_config_db = MagicMock()
        mock_chassis = MagicMock()

        # Mock module with Offline oper_status
        mock_module = MagicMock()
        mock_module.get_oper_status.return_value = ModuleBase.MODULE_STATUS_OFFLINE
        mock_chassis.get_module_index.return_value = 0
        mock_chassis.get_module.return_value = mock_module

        handler = gnoi_shutdown_daemon.GnoiRebootHandler(mock_db, mock_config_db, mock_chassis)
        result = handler._handle_transition("DPU0")

        # Should return True (success) without attempting gNOI reboot
        self.assertTrue(result)
        mock_module.get_oper_status.assert_called_once()
        mock_module.clear_module_gnoi_halt_in_progress.assert_called_once()

    def test_handle_transition_dpu_powered_down(self):
        """Test that gNOI shutdown is skipped when DPU is in PoweredDown state."""
        mock_db = MagicMock()
        mock_config_db = MagicMock()
        mock_chassis = MagicMock()

        # Mock module with PoweredDown oper_status
        mock_module = MagicMock()
        mock_module.get_oper_status.return_value = ModuleBase.MODULE_STATUS_POWERED_DOWN
        mock_chassis.get_module_index.return_value = 0
        mock_chassis.get_module.return_value = mock_module

        handler = gnoi_shutdown_daemon.GnoiRebootHandler(mock_db, mock_config_db, mock_chassis)
        result = handler._handle_transition("DPU0")

        # Should return True (success) without attempting gNOI reboot
        self.assertTrue(result)
        mock_module.get_oper_status.assert_called_once()
        mock_module.clear_module_gnoi_halt_in_progress.assert_called_once()

    def test_handle_transition_dpu_fault_proceeds(self):
        """Test that gNOI shutdown proceeds when DPU is in Fault state."""
        mock_db = MagicMock()
        mock_config_db = MagicMock()
        mock_chassis = MagicMock()

        # Mock module with Fault oper_status — should NOT skip
        mock_module = MagicMock()
        mock_module.get_oper_status.return_value = ModuleBase.MODULE_STATUS_FAULT
        mock_chassis.get_module_index.return_value = 0
        mock_chassis.get_module.return_value = mock_module

        handler = gnoi_shutdown_daemon.GnoiRebootHandler(mock_db, mock_config_db, mock_chassis)

        # Mock remaining methods to prevent actual gNOI calls
        handler._wait_for_gnoi_halt_in_progress = MagicMock(return_value=True)
        handler._find_working_port = MagicMock(return_value="8080")
        handler._send_reboot_command = MagicMock(return_value=True)
        handler._poll_reboot_status = MagicMock(return_value=True)
        handler._clear_halt_flag = MagicMock(return_value=True)

        with patch('gnoi_shutdown_daemon.get_dpu_ip', return_value="10.0.0.1"), \
             patch('gnoi_shutdown_daemon.get_dpu_gnmi_ports', return_value=["8080", "50052"]):
            result = handler._handle_transition("DPU0")

        # Should proceed with shutdown for Fault state
        self.assertTrue(result)
        handler._wait_for_gnoi_halt_in_progress.assert_called_once()
        handler._send_reboot_command.assert_called_once()

    def test_handle_transition_dpu_offline_clear_halt_failure(self):
        """Test that _clear_halt_flag failure is propagated when DPU is offline."""
        mock_db = MagicMock()
        mock_config_db = MagicMock()
        mock_chassis = MagicMock()

        # Mock module with Offline oper_status
        mock_module = MagicMock()
        mock_module.get_oper_status.return_value = ModuleBase.MODULE_STATUS_OFFLINE
        mock_chassis.get_module_index.return_value = 0
        mock_chassis.get_module.return_value = mock_module

        handler = gnoi_shutdown_daemon.GnoiRebootHandler(mock_db, mock_config_db, mock_chassis)
        # Make _clear_halt_flag fail
        handler._clear_halt_flag = MagicMock(return_value=False)

        result = handler._handle_transition("DPU0")

        # Should return False since _clear_halt_flag failed
        self.assertFalse(result)
        handler._clear_halt_flag.assert_called_once_with("DPU0")

    def test_handle_transition_oper_status_check_exception(self):
        """Test that gNOI shutdown proceeds when oper_status check raises exception."""
        mock_db = MagicMock()
        mock_config_db = MagicMock()
        mock_chassis = MagicMock()

        # Mock module to raise exception on get_module_index
        mock_chassis.get_module_index.side_effect = Exception("Platform error")

        handler = gnoi_shutdown_daemon.GnoiRebootHandler(mock_db, mock_config_db, mock_chassis)

        # Mock remaining methods to prevent actual gNOI calls
        handler._wait_for_gnoi_halt_in_progress = MagicMock(return_value=True)
        handler._find_working_port = MagicMock(return_value="8080")
        handler._send_reboot_command = MagicMock(return_value=True)
        handler._poll_reboot_status = MagicMock(return_value=True)
        handler._clear_halt_flag = MagicMock(return_value=True)

        with patch('gnoi_shutdown_daemon.get_dpu_ip', return_value="10.0.0.1"), \
             patch('gnoi_shutdown_daemon.get_dpu_gnmi_ports', return_value=["8080", "50052"]):
            result = handler._handle_transition("DPU0")

        # Should proceed with shutdown despite oper_status check failure
        self.assertTrue(result)
        handler._wait_for_gnoi_halt_in_progress.assert_called_once()
        handler._send_reboot_command.assert_called_once()

    @patch('gnoi_shutdown_daemon.daemon_base.db_connect')
    @patch('gnoi_shutdown_daemon.GnoiRebootHandler')
    @patch('gnoi_shutdown_daemon.swsscommon.ConfigDBConnector')
    @patch('threading.Thread')
    def test_handle_and_cleanup_per_thread_connections(self, mock_thread, mock_config_db_connector_class, mock_gnoi_reboot_handler, mock_db_connect):
        """Test that handle_and_cleanup opens per-thread DB connections and passes them to _handle_transition."""
        mock_state_db = MagicMock()
        mock_config_db = MagicMock()
        mock_thread_config_db = MagicMock()
        mock_thread_state_db = MagicMock()

        # main() calls db_connect("STATE_DB") then ("CONFIG_DB");
        # handle_and_cleanup then calls ("CONFIG_DB") and ("STATE_DB") for its own thread.
        mock_db_connect.side_effect = [mock_state_db, mock_config_db,
                                       mock_thread_config_db, mock_thread_state_db]
        mock_config_db.hget.return_value = "down"

        mock_pubsub = MagicMock()
        mock_pubsub.get_message.side_effect = [mock_message, KeyboardInterrupt]
        mock_redis_client = MagicMock()
        mock_redis_client.pubsub.return_value = mock_pubsub
        mock_config_db_connector = MagicMock()
        mock_config_db_connector.db_name = "CONFIG_DB"
        mock_config_db_connector.get_redis_client.return_value = mock_redis_client
        mock_config_db_connector_class.return_value = mock_config_db_connector

        mock_handler_instance = MagicMock()
        mock_gnoi_reboot_handler.return_value = mock_handler_instance

        mock_platform_submodule = MagicMock()
        mock_sonic_platform = MagicMock()
        mock_sonic_platform.platform = mock_platform_submodule

        with patch.dict('sys.modules', {
            'sonic_platform': mock_sonic_platform,
            'sonic_platform.platform': mock_platform_submodule
        }):
            with self.assertRaises(KeyboardInterrupt):
                gnoi_shutdown_daemon.main()

        # Capture the thread target and run it synchronously to exercise handle_and_cleanup
        thread_call_kwargs = mock_thread.call_args.kwargs
        target_fn = thread_call_kwargs['target']
        target_args = thread_call_kwargs['args']
        target_fn(*target_args)

        # Verify main and worker transports independently, in connection order.
        self.assertEqual(mock_db_connect.call_args_list, [
            call("STATE_DB", use_tcp=False, authenticate=True),
            call("CONFIG_DB", use_tcp=False),
            call("CONFIG_DB", use_tcp=False),
            call("STATE_DB", use_tcp=False, authenticate=True),
        ])

        # Verify _handle_transition received the per-thread connections, not the shared ones
        mock_handler_instance._handle_transition.assert_called_once_with(
            "DPU0",
            config_db=mock_thread_config_db,
            state_db=mock_thread_state_db,
        )


if __name__ == '__main__':
    unittest.main()
