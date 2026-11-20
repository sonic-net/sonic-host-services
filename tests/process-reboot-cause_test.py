import sys
import os
from unittest import TestCase
from unittest.mock import patch, MagicMock, mock_open
from io import StringIO
from sonic_py_common.general import load_module_from_source

# Mock the connector
from .mock_connector import MockConnector
import swsscommon

# Mock the SonicV2Connector
swsscommon.SonicV2Connector = MockConnector

# Define the path to the script and load it using the helper function
test_path = os.path.dirname(os.path.abspath(__file__))
modules_path = os.path.dirname(test_path)
scripts_path = os.path.join(modules_path, "scripts")
sys.path.insert(0, modules_path)

# Load the process-reboot-cause module using the helper function
process_reboot_cause_path = os.path.join(scripts_path, "process-reboot-cause")
process_reboot_cause = load_module_from_source('process_reboot_cause', process_reboot_cause_path)

# Now proceed with your test class and mocks
class TestProcessRebootCause(TestCase):
    @patch("builtins.open", new_callable=mock_open, read_data='{"cause": "Non-Hardware", "user": "", "comment": "Switch rebooted DPU", "device": "DPU0", "time": "Fri Dec 13 01:12:36 AM UTC 2024", "gen_time": "2024_12_13_01_12_36"}')
    @patch("os.listdir", return_value=["file1.json", "file2.json"])
    @patch("os.path.isfile", return_value=True)
    @patch("os.path.exists", return_value=True)
    @patch("os.path.getmtime", side_effect=lambda path: 1700000000 if "file1.json" in path else 1700001000)
    @patch("os.remove")
    @patch("process_reboot_cause.swsscommon.SonicV2Connector")
    @patch("process_reboot_cause.device_info.is_smartswitch", return_value=False)
    @patch("sys.stdout", new_callable=StringIO)
    @patch("os.geteuid", return_value=0)
    @patch("process_reboot_cause.device_info.get_dpu_list", return_value=["dpu1"])
    def test_process_reboot_cause(self, mock_get_dpu_list, mock_geteuid, mock_stdout, mock_is_smartswitch, mock_connector, mock_remove, mock_getmtime, mock_exists, mock_isfile, mock_listdir, mock_open):
        # Mock DB
        mock_db = MagicMock()
        mock_connector.return_value = mock_db

        # Simulate running the script
        with patch.object(sys, "argv", ["process-reboot-cause"]):
            process_reboot_cause.main()

        # Validate syslog and stdout logging
        output = mock_stdout.getvalue()

        # Verify DB interactions
        mock_db.connect.assert_called()
        written_fields = {call.args[2] for call in mock_db.set.call_args_list}
        self.assertNotIn("boot_id", written_fields)
        self.assertNotIn("device", written_fields)

    @patch("builtins.open", new_callable=mock_open, read_data='{"invalid_json": ')  # Malformed JSON
    @patch("os.listdir", return_value=["file1.json"])
    @patch("os.path.isfile", return_value=True)
    @patch("os.path.exists", return_value=True)
    @patch("os.path.getmtime", side_effect=lambda path: 1700000000 if "file1.json" in path else 1700001000)
    @patch("os.remove")
    @patch("process_reboot_cause.swsscommon.SonicV2Connector")
    @patch("process_reboot_cause.device_info.is_smartswitch", return_value=False)
    @patch("sys.stdout", new_callable=StringIO)
    @patch("os.geteuid", return_value=0)
    @patch("process_reboot_cause.device_info.get_dpu_list", return_value=["dpu1", "dpu2"])
    def test_invalid_json(
        self, mock_get_dpu_list, mock_geteuid, mock_stdout, mock_is_smartswitch, 
        mock_connector, mock_remove, mock_getmtime, mock_exists, mock_isfile, 
        mock_listdir, mock_open
    ):
        # Mock DB
        mock_db = MagicMock()
        mock_connector.return_value = mock_db

        # Simulate running the script
        with patch.object(sys, "argv", ["process-reboot-cause"]):
            try:
                process_reboot_cause.read_reboot_cause_files_and_save_to_db('npu')
            except json.JSONDecodeError:
                pass  # Expected failure due to invalid JSON

        # Check invalid JSON handling
        output = mock_stdout.getvalue()

    # Test read_reboot_cause_files_and_save_to_db - smartswitch
    @patch("builtins.open", new_callable=mock_open, read_data='{"cause": "Non-Hardware", "user": "admin", "name": "2024_12_13_01_12_36", "comment": "Switch rebooted DPU", "device": "DPU0", "time": "Fri Dec 13 01:12:36 AM UTC 2024", "boot_id": "e4252288-be0d-40ec-8338-d1e5ec206771"}')
    @patch("os.listdir", return_value=["file1.json"])
    @patch("os.path.isfile", return_value=True)
    @patch("os.path.exists", return_value=True)
    @patch("os.path.getmtime", side_effect=lambda path: 1700000000 if "file1.json" in path else 1700001000)
    @patch("os.remove")
    @patch("process_reboot_cause.swsscommon.SonicV2Connector")
    @patch("process_reboot_cause.device_info.is_smartswitch", return_value=True)
    @patch("sys.stdout", new_callable=StringIO)
    @patch("os.geteuid", return_value=0)
    @patch("process_reboot_cause.device_info.get_dpu_list", return_value=["dpu1"])
    def test_read_reboot_cause_files_and_save_to_db(
        self, mock_get_dpu_list, mock_geteuid, mock_stdout, mock_is_smartswitch,
        mock_connector, mock_remove, mock_getmtime, mock_exists, mock_isfile,
        mock_listdir, mock_open
    ):
        # Mock DB
        mock_db = MagicMock()
        mock_connector.return_value = mock_db

        # Simulate running the script
        with patch.object(sys, "argv", ["process-reboot-cause"]):
            process_reboot_cause.read_reboot_cause_files_and_save_to_db('dpu0')

        mock_db.set.assert_any_call(
            mock_db.CHASSIS_STATE_DB,
            "REBOOT_CAUSE|DPU0|2024_12_13_01_12_36",
            "boot_id",
            "e4252288-be0d-40ec-8338-d1e5ec206771",
        )

        mock_db.set.assert_any_call(
            mock_db.CHASSIS_STATE_DB,
            "REBOOT_CAUSE|DPU0|2024_12_13_01_12_36",
            "device",
            "DPU0",
        )

    # Test read_reboot_cause_files_and_save_to_db - smartswitch - name not in data
    @patch("builtins.open", new_callable=mock_open, read_data='{"cause": "Non-Hardware", "user": "admin", "comment": "Switch rebooted DPU", "device": "DPU0", "time": "Fri Dec 13 01:12:36 AM UTC 2024"}')
    @patch("os.listdir", return_value=["file1.json"])
    @patch("os.path.isfile", return_value=True)
    @patch("os.path.exists", return_value=True)
    @patch("os.path.getmtime", side_effect=lambda path: 1700000000 if "file1.json" in path else 1700001000)
    @patch("os.remove")
    @patch("process_reboot_cause.swsscommon.SonicV2Connector")
    @patch("process_reboot_cause.device_info.is_smartswitch", return_value=True)
    @patch("sys.stdout", new_callable=StringIO)
    @patch("os.geteuid", return_value=0)
    @patch("process_reboot_cause.device_info.get_dpu_list", return_value=["dpu1"])
    def test_read_reboot_cause_files_name_not_in_data(
        self, mock_get_dpu_list, mock_geteuid, mock_stdout, mock_is_smartswitch,
        mock_connector, mock_remove, mock_getmtime, mock_exists, mock_isfile,
        mock_listdir, mock_open
    ):
        # Mock DB
        mock_db = MagicMock()
        mock_connector.return_value = mock_db

        # Simulate running the script
        with patch.object(sys, "argv", ["process-reboot-cause"]):
            process_reboot_cause.read_reboot_cause_files_and_save_to_db('dpu1')


    # Rows of pruned (or otherwise orphaned) history files must not survive in the db
    @patch("os.listdir", return_value=["file1.json", "file2.json", "file3.json"])
    @patch("os.path.isfile", return_value=True)
    @patch("os.path.exists", return_value=True)
    @patch("os.path.getmtime", side_effect=lambda path: {"file1.json": 1700003000, "file2.json": 1700002000, "file3.json": 1700001000}[os.path.basename(path)])
    @patch("os.remove")
    @patch("process_reboot_cause.swsscommon.SonicV2Connector")
    @patch("process_reboot_cause.MAX_HISTORY_FILES", 2)
    def test_pruned_records_are_removed_from_db(
        self, mock_connector, mock_remove, mock_getmtime, mock_exists, mock_isfile, mock_listdir
    ):
        def open_history(path, *args, **kwargs):
            gen_time = {"file1.json": "2024_12_13_03", "file2.json": "2024_12_13_02",
                        "file3.json": "2024_12_13_01"}[os.path.basename(path)]
            return mock_open(read_data='{"cause": "reboot", "user": "admin", "time": "t", "comment": "", "gen_time": "%s"}' % gen_time)()

        mock_db = MagicMock()
        mock_connector.return_value = mock_db
        # Populated db from an earlier run: the row of the file about to be pruned plus an orphan with no file
        mock_db.keys.return_value = ["REBOOT_CAUSE|2024_12_13_03", "REBOOT_CAUSE|2024_12_13_02",
                                     "REBOOT_CAUSE|2024_12_13_01", "REBOOT_CAUSE|2001_01_01_00",
                                     "REBOOT_CAUSE|DPU0|2024_12_13_01"]  # module-scoped row, not ours

        with patch("builtins.open", side_effect=open_history):
            process_reboot_cause.read_reboot_cause_files_and_save_to_db('npu')

        mock_db.keys.assert_called_once_with(mock_db.STATE_DB, "REBOOT_CAUSE|*")
        deleted = {call.args[1] for call in mock_db.delete.call_args_list}
        self.assertEqual(deleted, {"REBOOT_CAUSE|2024_12_13_01", "REBOOT_CAUSE|2001_01_01_00"})
        for call in mock_db.delete.call_args_list:
            self.assertEqual(call.args[0], mock_db.STATE_DB)
        mock_remove.assert_called_once()
        self.assertTrue(mock_remove.call_args.args[0].endswith("file3.json"))

    # The cleanup of one DPU must be scoped to that DPU's keys in CHASSIS_STATE_DB
    @patch("builtins.open", new_callable=mock_open, read_data='{"cause": "Non-Hardware", "user": "admin", "name": "2024_12_13_01_12_36", "comment": "Switch rebooted DPU", "device": "DPU0", "time": "Fri Dec 13 01:12:36 AM UTC 2024", "boot_id": "e4252288-be0d-40ec-8338-d1e5ec206771"}')
    @patch("os.listdir", return_value=["file1.json"])
    @patch("os.path.isfile", return_value=True)
    @patch("os.path.exists", return_value=True)
    @patch("os.path.getmtime", return_value=1700000000)
    @patch("os.remove")
    @patch("process_reboot_cause.swsscommon.SonicV2Connector")
    def test_dpu_cleanup_is_scoped_to_its_own_keys(
        self, mock_connector, mock_remove, mock_getmtime, mock_exists, mock_isfile, mock_listdir, mock_open
    ):
        mock_db = MagicMock()
        mock_connector.return_value = mock_db
        mock_db.keys.return_value = ["REBOOT_CAUSE|DPU0|2024_12_13_01_12_36", "REBOOT_CAUSE|DPU0|2024_12_12_01_12_36"]

        process_reboot_cause.read_reboot_cause_files_and_save_to_db('dpu0')

        mock_db.keys.assert_called_once_with(mock_db.CHASSIS_STATE_DB, "REBOOT_CAUSE|DPU0|*")
        mock_db.delete.assert_called_once_with(mock_db.CHASSIS_STATE_DB, "REBOOT_CAUSE|DPU0|2024_12_12_01_12_36")
        mock_remove.assert_not_called()

    # An empty db (keys() returning None) and an empty history directory must not fail
    @patch("os.listdir", return_value=[])
    @patch("os.path.exists", return_value=True)
    @patch("os.remove")
    @patch("process_reboot_cause.swsscommon.SonicV2Connector")
    def test_cleanup_with_empty_history_and_empty_db(self, mock_connector, mock_remove, mock_exists, mock_listdir):
        mock_db = MagicMock()
        mock_connector.return_value = mock_db
        mock_db.keys.return_value = None

        process_reboot_cause.read_reboot_cause_files_and_save_to_db('npu')

        mock_db.set.assert_not_called()
        mock_db.delete.assert_not_called()
        mock_remove.assert_not_called()
