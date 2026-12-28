"""Tests for debug_info."""

import errno
import importlib.util
import importlib.machinery
import os
import sys
import tempfile

if sys.version_info >= (3, 3):
    from unittest import mock
else:
    import mock

test_path = os.path.dirname(os.path.abspath(__file__))
sonic_host_service_path = os.path.dirname(test_path)
host_modules_path = os.path.join(sonic_host_service_path, "host_modules")
sys.path.insert(0, sonic_host_service_path)

def load_source(modname, filename):
    loader = importlib.machinery.SourceFileLoader(modname, filename)
    spec = importlib.util.spec_from_file_location(modname, filename, loader=loader)
    module = importlib.util.module_from_spec(spec)
    # The module is always executed and not cached in sys.modules.
    # Uncomment the following line to cache the module.
    sys.modules[module.__name__] = module
    loader.exec_module(module)
    return module

load_source("host_service", host_modules_path + "/host_service.py")
load_source("debug_info", host_modules_path + "/debug_info.py")

from debug_info import *

class TestDebugArtifactCollector:
    @classmethod
    def setup_class(cls):
        with mock.patch("debug_info.super"):
            cls.debug_info_module = DebugArtifactCollector(MOD_NAME)

    def setup_method(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.base_path = self.tmpdir.name

    def teardown_method(self):
        self.tmpdir.cleanup()

    def test_init_does_not_read_device_metadata(self):
        metadata_mock_path = (
            "debug_info.DebugArtifactCollector.get_device_metadata")
        with mock.patch(metadata_mock_path) as mock_get_metadata, \
             mock.patch("debug_info.super"):
            debug_info_module = DebugArtifactCollector(MOD_NAME)

        assert debug_info_module._hostname == DEFAULT_HOSTNAME
        assert debug_info_module._board_type == ""
        mock_get_metadata.assert_not_called()

    def test_run_command_success(self):
        with mock.patch("debug_info.subprocess.Popen") as mp:
            proc = mock.Mock()
            proc.communicate.return_value = ("out", "err")
            proc.returncode = 0
            mp.return_value = proc
            rc, out, err = self.debug_info_module._run_command("echo test")
            assert rc == 0
            assert out == "out"
            assert err == "err"

    def test_run_command_timeout(self):
        with mock.patch("debug_info.subprocess.Popen") as mp:
            proc = mock.Mock()
            proc.communicate.side_effect = subprocess.TimeoutExpired(cmd="sleep 5", timeout=1)
            proc.kill = mock.Mock()
            mp.return_value = proc
            rc, out, err = self.debug_info_module._run_command("sleep 5", timeout =1)
            assert rc == 1
            assert "timeout" in out
    
    def test_get_device_metadata_failure(self):
        with mock.patch("debug_info.swsscommon.SonicV2Connector") as mock_conn, \
            mock.patch("debug_info.logger.warning") as mock_warn:
            instance = mock_conn.return_value
            instance.get_all.side_effect = Exception("db error")
            hostname, board_type = self.debug_info_module.get_device_metadata()
            assert hostname == DEFAULT_HOSTNAME
            assert board_type == ""
            mock_warn.assert_called_with("Failed to read hostname/board_type from CONFIG_DB: db error")

    def test_get_device_metadata_success(self):
        with mock.patch("debug_info.swsscommon.SonicV2Connector") as mock_conn:
            instance = mock_conn.return_value
            instance.get_all.return_value = {
                "hostname": "sonic-host",
                "platform": "x86_64-kvm_x86_64-r0"
                }
            hostname, board_type = self.debug_info_module.get_device_metadata()
            assert hostname == "sonic-host"
            assert board_type == "x86_64-kvm_x86_64-r0"

    def test_get_device_metadata_missing_fields(self):
        with mock.patch("debug_info.swsscommon.SonicV2Connector") as mock_conn:
            instance = mock_conn.return_value
            instance.get_all.return_value = {}
            hostname, board_type = self.debug_info_module.get_device_metadata()
            assert hostname == DEFAULT_HOSTNAME
            assert board_type == ""

    def test_collect_invalid_json(self):
        rc, msg = self.debug_info_module.collect("not a json")
        assert rc == 1
        assert "invalid input" in msg

    def test_collect_success(self):
        rc, msg = self.debug_info_module.collect("{}")
        assert rc == 0
        assert msg.startswith(ARTIFACT_DIR)

    def test_collect_artifact_throw_exception(self):
        with mock.patch("debug_info.DebugArtifactCollector.collect_artifacts", side_effect=Exception("bad")):
            rc, msg = self.debug_info_module.collect("[]")
            assert rc == 1
            assert "Artifact collection failed" in msg

    def test_check_always_ready(self):
        rc, msg = self.debug_info_module.check("anything")
        assert rc == 0
        assert "ready" in msg.lower()
    
    def test_ack_failure(self):
        artifact = os.path.join(self.base_path, "fixture.tar.gz")
        with open(artifact, "w") as fixture:
            fixture.write("fixture")
        with mock.patch("debug_info.ARTIFACT_DIR", self.base_path), \
             mock.patch("debug_info.os.unlink", side_effect=OSError("fail")):
            rc, msg = self.debug_info_module.ack(artifact)
            assert rc == 1
            assert "Failed to delete" in msg
    
    def test_register(self):
        cls, modname = register()
        assert cls is DebugArtifactCollector
        assert modname == "debug_info"

    def test_collect_counter_artifacts_with_errors(self, tmp_path):
        fake_dir = tmp_path
        with mock.patch("debug_info.DebugArtifactCollector._run_command", side_effect=[(1, "", "err"), (1, "", "err")]):
            DebugArtifactCollector._collect_counter_artifacts(str(fake_dir), "ut_", "x86_64")

    def test_counter_dump_uses_database_name(self):
        with mock.patch("debug_info.DebugArtifactCollector._run_command",
                        return_value=(0, "", "")) as run:
            DebugArtifactCollector._collect_counter_artifacts(
                self.base_path, "ut_", "x86_64")
        dumps = [call.args[0] for call in run.call_args_list
                 if "sonic-db-dump" in call.args[0]]
        assert len(dumps) == 1
        assert dumps[0].startswith(
            "docker exec -i database sonic-db-dump -t unix_socket -n COUNTERS_DB -y > ")
        assert dumps[0].endswith("/counter_db.json")

    def test_database_dumps_keep_names_and_output_files(self):
        socket_path = "/run/redis/asic db.sock"
        with mock.patch("debug_info.ARTIFACT_DIR", self.base_path), \
             mock.patch("debug_info.swsscommon.SonicDBConfig") as db_config, \
             mock.patch("debug_info.DebugArtifactCollector._collect_host_files"), \
             mock.patch("debug_info.DebugArtifactCollector._collect_teamdctl_data"), \
             mock.patch("debug_info.DebugArtifactCollector._run_command",
                        return_value=(0, "", "")) as run:
            db_config.getDbSock.return_value = socket_path
            db_config.getDbId.return_value = 7
            rc, _ = DebugArtifactCollector.collect_artifacts(
                '{"level": "critical"}', "now", "x86_64", "switch")
        assert rc == 0
        commands = [call.args[0] for call in run.call_args_list
                    if isinstance(call.args[0], str)]
        for database, filename in (("APPL_DB", "appl_db.json"),
                                   ("ASIC_DB", "asic_db.json"),
                                   ("CONFIG_DB", "config_db.json")):
            assert any(command.startswith(
                "docker exec -i database sonic-db-dump -t unix_socket -n {} -y > ".format(database))
                       and command.endswith("/" + filename) for command in commands)
        db_config.getDbSock.assert_called_once_with("ASIC_DB")
        db_config.getDbId.assert_called_once_with("ASIC_DB")
        run.assert_any_call(
            ["docker", "exec", "-i", "database", "redis-cli", "-s", socket_path,
             "-n", "7", "hgetall", "VIDTORID"],
            timeout=60,
            output_file=os.path.join(self.base_path, "switch_now", "host", "db",
                                     "vidtorid.txt"))
        assert not any(" redis-dump " in command for command in commands)

    def test_save_persistent_storage_flag_exists(self):
        fake_flag = os.path.join(self.base_path, "nv.tmp")
        with open(fake_flag, "w") as f:
            f.write("")
        with mock.patch("debug_info.NONVOLATILE_TMP_FLAG", fake_flag):
            DebugArtifactCollector._save_persistent_storage("artifact")
        assert os.path.exists(fake_flag)

    def test_save_persistent_oserror_creating_flag(self):
        bad_flag = os.path.join(self.base_path, "bad", "nv.tmp")
        with mock.patch("debug_info.NONVOLATILE_TMP_FLAG", bad_flag):
            DebugArtifactCollector._save_persistent_storage("artifact")

    def test_save_persistent_path_not_exists(self):
        fake_flag = os.path.join(self.base_path, "nv.tmp")
        with mock.patch("debug_info.NONVOLATILE_TMP_FLAG", fake_flag), \
             mock.patch("debug_info.ARTIFACT_DIR", self.base_path), \
             mock.patch("debug_info.NONVOLATILE_ARTIFACT_DIR",
                        os.path.join(self.base_path, "var_log_dump")), \
             mock.patch("os.path.getsize", side_effect=OSError):
            DebugArtifactCollector._save_persistent_storage("artifact.tar")

    def test_save_persistent_not_enough_space(self):
        fake_flag = os.path.join(self.base_path, "nv.tmp")
        artifact = os.path.join(self.base_path, "artifact.tar")
        with open(artifact, "w") as f:
            f.write("data")

        with mock.patch("debug_info.NONVOLATILE_TMP_FLAG", fake_flag), \
             mock.patch("debug_info.ARTIFACT_DIR", self.base_path), \
             mock.patch("debug_info.NONVOLATILE_ARTIFACT_DIR",
                        os.path.join(self.base_path, "var_log_dump")), \
             mock.patch("os.path.getsize", return_value=100), \
             mock.patch("shutil.disk_usage", return_value=(0, 0, 0)):
            DebugArtifactCollector._save_persistent_storage("artifact.tar")
        assert os.path.exists(fake_flag)

    def test_save_persistent_storage_success(self):
        fake_flag = os.path.join(self.base_path, "nv.tmp")
        artifact = os.path.join(self.base_path, "artifact.tar")
        with open(artifact, "w") as f:
            f.write("data")

        with mock.patch("debug_info.NONVOLATILE_TMP_FLAG", fake_flag), \
             mock.patch("debug_info.ARTIFACT_DIR", self.base_path), \
             mock.patch("debug_info.NONVOLATILE_ARTIFACT_DIR",
                        os.path.join(self.base_path, "var_log_dump")), \
             mock.patch("os.path.getsize", return_value=100), \
             mock.patch("shutil.disk_usage", return_value=(0, 1000, 1000)), \
             mock.patch("debug_info.DebugArtifactCollector._run_command", return_value=(0, "", "")):
            DebugArtifactCollector._save_persistent_storage("artifact.tar")
        assert os.path.exists(fake_flag)

    def _make_persistent_layout(self):
        """Create volatile and persistent artifact dirs, with a previous
        persistent artifact already saved."""
        volatile_dir = os.path.join(self.base_path, "tmp_dump")
        persistent_dir = os.path.join(self.base_path, "var_log_dump")
        os.makedirs(volatile_dir)
        os.makedirs(persistent_dir)
        previous = os.path.join(persistent_dir, "previous.tar.gz")
        with open(previous, "w") as f:
            f.write("previous artifact")
        return volatile_dir, persistent_dir, previous

    @staticmethod
    def _disk_usage_model(free_with_previous, previous):
        """Stand-in for shutil.disk_usage: removing the previous artifact
        frees its size, as it would on a real filesystem."""
        previous_size = os.path.getsize(previous)

        def disk_usage(path):
            free = free_with_previous
            if not os.path.exists(previous):
                free += previous_size
            return (0, 0, free)
        return disk_usage

    def _patch_persistent(self, volatile_dir, persistent_dir):
        return mock.patch.multiple(
            "debug_info",
            NONVOLATILE_TMP_FLAG=os.path.join(self.base_path, "nv.tmp"),
            ARTIFACT_DIR=volatile_dir,
            NONVOLATILE_ARTIFACT_DIR=persistent_dir,
            NONVOLATILE_STORAGE_REQUIRED=10)

    def test_save_persistent_missing_artifact_keeps_previous(self):
        # No guard flag (e.g. aged out of /tmp) and the new artifact is
        # missing: the previous persistent artifact must not be deleted.
        volatile_dir, persistent_dir, previous = self._make_persistent_layout()
        with self._patch_persistent(volatile_dir, persistent_dir), \
             mock.patch("debug_info.shutil.disk_usage",
                        self._disk_usage_model(1000, previous)):
            DebugArtifactCollector._save_persistent_storage("new.tar.gz")
        assert os.path.isfile(previous)

    def test_save_persistent_not_enough_space_keeps_previous(self):
        volatile_dir, persistent_dir, previous = self._make_persistent_layout()
        with open(os.path.join(volatile_dir, "new.tar.gz"), "w") as f:
            f.write("new artifact" * 100)
        # Not enough space for the new artifact even after the previous
        # one is removed, so nothing must change.
        with self._patch_persistent(volatile_dir, persistent_dir), \
             mock.patch("debug_info.shutil.disk_usage",
                        self._disk_usage_model(0, previous)):
            DebugArtifactCollector._save_persistent_storage("new.tar.gz")
        assert os.path.isfile(previous)
        assert not os.path.exists(os.path.join(persistent_dir, "new.tar.gz"))

    def test_save_persistent_replaces_previous(self):
        volatile_dir, persistent_dir, previous = self._make_persistent_layout()
        with open(os.path.join(volatile_dir, "new.tar.gz"), "w") as f:
            f.write("new artifact")
        with self._patch_persistent(volatile_dir, persistent_dir), \
             mock.patch("debug_info.shutil.disk_usage",
                        self._disk_usage_model(1000, previous)):
            DebugArtifactCollector._save_persistent_storage("new.tar.gz")
        assert os.listdir(persistent_dir) == ["new.tar.gz"]
        with open(os.path.join(persistent_dir, "new.tar.gz")) as f:
            assert f.read() == "new artifact"

    def test_save_persistent_copy_failure_keeps_previous(self):
        # There is room for both artifacts, so the previous one stays until
        # the new one is in place. A copy that fails halfway leaves it as it
        # was, and no partial copy behind.
        volatile_dir, persistent_dir, previous = self._make_persistent_layout()
        with open(os.path.join(volatile_dir, "new.tar.gz"), "w") as f:
            f.write("new artifact")

        def failing_copy(src, dst):
            with open(dst, "w") as f:
                f.write("new")
            raise OSError(errno.EIO, "Input/output error")

        with self._patch_persistent(volatile_dir, persistent_dir), \
             mock.patch("debug_info.shutil.disk_usage",
                        self._disk_usage_model(1000, previous)), \
             mock.patch("debug_info.shutil.copy", side_effect=failing_copy):
            DebugArtifactCollector._save_persistent_storage("new.tar.gz")
        assert os.listdir(persistent_dir) == ["previous.tar.gz"]
        with open(previous) as f:
            assert f.read() == "previous artifact"

    def test_save_persistent_removes_other_entries(self):
        # Everything but the new artifact is removed, directories included.
        # An entry that cannot be removed is logged and the save stands.
        volatile_dir, persistent_dir, previous = self._make_persistent_layout()
        os.makedirs(os.path.join(persistent_dir, "older", "nested"))
        with open(os.path.join(volatile_dir, "new.tar.gz"), "w") as f:
            f.write("new artifact")
        real_unlink = os.unlink

        def unlink(path, *args, **kwargs):
            if path == previous:
                raise OSError(errno.EBUSY, "Device or resource busy")
            return real_unlink(path, *args, **kwargs)

        with self._patch_persistent(volatile_dir, persistent_dir), \
             mock.patch("debug_info.shutil.disk_usage",
                        self._disk_usage_model(1000, previous)), \
             mock.patch("debug_info.os.unlink", side_effect=unlink), \
             mock.patch("debug_info.logger.warning") as mock_warn:
            DebugArtifactCollector._save_persistent_storage("new.tar.gz")
        assert sorted(os.listdir(persistent_dir)) == [
            "new.tar.gz", "previous.tar.gz"]
        assert any(previous in call.args[0]
                   for call in mock_warn.call_args_list)

    def test_save_persistent_counts_previous_artifact_as_free(self):
        # The previous artifact is removed to make room for the new one, so
        # its size counts as free space: 5 free + 17 previous >= 10 + 12.
        volatile_dir, persistent_dir, previous = self._make_persistent_layout()
        with open(os.path.join(volatile_dir, "new.tar.gz"), "w") as f:
            f.write("new artifact")
        with self._patch_persistent(volatile_dir, persistent_dir), \
             mock.patch("debug_info.shutil.disk_usage",
                        self._disk_usage_model(5, previous)):
            DebugArtifactCollector._save_persistent_storage("new.tar.gz")
        assert os.listdir(persistent_dir) == ["new.tar.gz"]

    def test_save_persistent_removal_frees_no_space(self):
        # The previous artifact has to go to make room, but removing it frees
        # nothing (for example, the file is still open). Free space stays at
        # 5, below 10 + 12, so the new artifact is not copied.
        volatile_dir, persistent_dir, previous = self._make_persistent_layout()
        with open(os.path.join(volatile_dir, "new.tar.gz"), "w") as f:
            f.write("new artifact")
        with self._patch_persistent(volatile_dir, persistent_dir), \
             mock.patch("debug_info.shutil.disk_usage",
                        return_value=(0, 0, 5)):
            DebugArtifactCollector._save_persistent_storage("new.tar.gz")
        assert not os.path.exists(os.path.join(persistent_dir, "new.tar.gz"))

    def test_save_persistent_removal_failure_keeps_previous(self):
        # rmtree() ignores errors. When the previous artifact cannot be
        # removed, it stays and the new one is not copied.
        volatile_dir, persistent_dir, previous = self._make_persistent_layout()
        with open(os.path.join(volatile_dir, "new.tar.gz"), "w") as f:
            f.write("new artifact")
        with self._patch_persistent(volatile_dir, persistent_dir), \
             mock.patch("debug_info.shutil.disk_usage",
                        self._disk_usage_model(5, previous)), \
             mock.patch("debug_info.shutil.rmtree"):
            DebugArtifactCollector._save_persistent_storage("new.tar.gz")
        assert os.listdir(persistent_dir) == ["previous.tar.gz"]

    def test_collect_teamdctl_get_portchannels_fails(self):
        with mock.patch("debug_info.SonicDbUtils.get_portchannels",
                        side_effect=Exception("DB error")), \
             mock.patch("debug_info.logger.warning") as mock_warn:
            DebugArtifactCollector._collect_teamdctl_data(self.base_path)
        mock_warn.assert_called()

    def test_collect_teamdctl_no_portchannels(self):
        with mock.patch("debug_info.SonicDbUtils.get_portchannels",return_value=[]), \
             mock.patch("debug_info.logger.warning") as mock_warn:
            DebugArtifactCollector._collect_teamdctl_data(self.base_path)
        # No files created
        assert os.listdir(self.base_path) == []
        mock_warn.assert_called_with("teamdctl: No PortChannels found, skipping teamdctl collection")

    def test_teamdctl_valid_portchannel_success(self):
        with mock.patch("debug_info.SonicDbUtils.get_portchannels",return_value=["PortChannel01"]), \
             mock.patch("debug_info.subprocess.run") as mock_run:
            mock_run.return_value = mock.Mock(
                returncode=0,
                stdout="teamdctl output",
                stderr=""
            )
            DebugArtifactCollector._collect_teamdctl_data(self.base_path)
        filepath = os.path.join(self.base_path, "teamdctl_PortChannel01.txt")
        assert os.path.exists(filepath)
        with open(filepath) as f:
            assert "teamdctl output" in f.read()
    
    def test_teamdctl_valid_portchannel_failure(self):
        with mock.patch("debug_info.SonicDbUtils.get_portchannels",return_value=["PortChannel02"]), \
             mock.patch("debug_info.subprocess.run") as mock_run:
            mock_run.return_value = mock.Mock(
                returncode=1,
                stdout="",
                stderr="some error"
            )
            DebugArtifactCollector._collect_teamdctl_data(self.base_path)
        filepath = os.path.join(self.base_path, "teamdctl_PortChannel02.txt")
        assert not os.path.exists(filepath)

    def test_teamdctl_file_write_failure(self):
        with mock.patch("debug_info.SonicDbUtils.get_portchannels",
                        return_value=["PortChannel03"]), \
             mock.patch("debug_info.subprocess.run") as mock_run, \
             mock.patch("builtins.open",side_effect=FileNotFoundError), \
             mock.patch("debug_info.logger.warning") as mock_warn:
            mock_run.return_value = mock.Mock(
                returncode=0,
                stdout="teamdctl data",
                stderr=""
            )
            DebugArtifactCollector._collect_teamdctl_data(self.base_path)
        mock_warn.assert_called()
