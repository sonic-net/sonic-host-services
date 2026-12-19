"""Tests for gnsi_console."""

import importlib.util
import importlib.machinery
import json
import sys
import os
import grp
import stat
import subprocess
import pytest

if sys.version_info >= (3, 3):
    from unittest import mock
else:
    # Expect the 'mock' package for python 2
    # https://pypi.python.org/pypi/mock
    import mock

test_path = os.path.dirname(os.path.abspath(__file__))
sonic_host_service_path = os.path.dirname(test_path)
host_modules_path = os.path.join(sonic_host_service_path, "host_modules")
sys.path.insert(0, sonic_host_service_path)

TEST_EXCEPTION_MESSAGE = "test raise exception message"
TEST_HASHED_PASSWORD = "$6$wNa3DzanMzQ6U.0x$2LAaCYaiAua9muP/Q04sKWMNpHnIOOu2rQ.il.3BOjeKTrxCMqwg2NIamWmhhw3HZgHZGb79RozrKVc.tDnLs1"
TEST_TEXT_PASSWORD = "some_test_password"
TEST_VALID_USER = "root"
TEST_INVALID_USER = "root_test"
TEST_OLD_PASSWORD_FILE_CONTENT = [
    "root:old_hashed_password:12215:0:99999:7:::\n",
    "second_user:second_hashed_password:12215:0:99999:7:::\n"
]
TEST_UPDATED_PASSWORD_FILE_CONTENT = [
    TEST_VALID_USER + ":" + TEST_HASHED_PASSWORD + ":12215:0:99999:7:::\n",
    TEST_OLD_PASSWORD_FILE_CONTENT[1]
]
TEST_VALID_PASSWORD_CHANGE_REQEST = (
    "{ \"ConsolePasswords\": [ { \"name\": \"root\", \"password\" : "
    "\"new_root_text_password\" }, { \"name\": \"second_user\", \"password\" :"
    " \"new_second_text_password\"}]}"
)
TEST_INVALID_PASSWORD_CHANGE_REQEST = (
    "\"ConsolePasswords\": "
    "[ { \"name\": \"root\", \"password\" : \"new_root_text_password\" }, "
    "{ \"name\": \"second_user\", \"password\" : \"new_second_text_password\"}]"
)
TEST_RANDOM_PASSWORD_CHANGE_REQEST = (
    "{ \"Random\": [ { \"name\": \"root\", \"password\" : "
    "\"new_root_text_password\" }, { \"name\": \"second_user\", \"password\" :"
    " \"new_second_text_password\"}]}"
)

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
#load_source("infra_host", host_modules_path + "/infra_host.py")
load_source("gnsi_console", host_modules_path + "/gnsi_console.py")

import gnsi_console
from gnsi_console import *


class TestGnsiConsole(object):
    @classmethod
    def setup_class(cls):
        with mock.patch("gnsi_console.GnsiConsole.__init__", return_value=None):
            cls.gnsi_console_module = GnsiConsole(MOD_NAME)

    def test_create_checkpoint_success(self):
        with mock.patch("gnsi_console.open", mock.mock_open()) as mock_open, \
                mock.patch.object(self.gnsi_console_module, "_write_password_file") as write_file:
            result = self.gnsi_console_module.create_checkpoint([""])
            assert result[0] == 0
            assert result[1] == "Successfully created checkpoint"
            write_file.assert_called_once_with(
                PASSWD_FILE_CHECKPOINT_FILE, mock_open.return_value)

    def test_create_checkpoint_fail(self):
        with mock.patch("gnsi_console.open", side_effect=OSError(TEST_EXCEPTION_MESSAGE)):
            result = self.gnsi_console_module.create_checkpoint([""])
            assert result[0] == 1
            assert result[1] == "Failed to create checkpoint with error: " + TEST_EXCEPTION_MESSAGE

    def test_restore_checkpoint_fail_checkpoint_not_present(self):
        with mock.patch("gnsi_console.os") as mock_os:
            mock_os.path.isfile.return_value = False
            result = self.gnsi_console_module.restore_checkpoint([""])
            assert result[0] == 1
            assert result[1] == "Checkpoint file is not present"
            mock_os.path.isfile.assert_called_once_with(PASSWD_FILE_CHECKPOINT_FILE)

    def test_restore_checkpoint_success(self):
        with mock.patch("gnsi_console.os") as mock_os:
            with mock.patch("gnsi_console.GnsiConsole.update_password_file") as mock_update_password_file:
                mock_os.path.isfile.return_value = True
                mock_update_password_file.return_value = (0, "Successfully updated console passwords")
                result = self.gnsi_console_module.restore_checkpoint([""])
                assert result[0] == 0
                assert result[1] == "restore_checkpoint: Successfully updated console passwords"
                mock_os.path.isfile.assert_called_once_with(PASSWD_FILE_CHECKPOINT_FILE)
                mock_update_password_file.assert_called_once_with(PASSWD_FILE_CHECKPOINT_FILE)

    def raise_exception_os_test(self, src):
        raise OSError(TEST_EXCEPTION_MESSAGE)

    def test_delete_checkpoint_success(self):
        with mock.patch("gnsi_console.os") as mock_os:
            result = self.gnsi_console_module.delete_checkpoint([""])
            assert result[0] == 0
            assert result[1] == "Successfully deleted checkpoint"
            mock_os.remove.assert_called_once_with(PASSWD_FILE_CHECKPOINT_FILE)

    def test_delete_checkpoint_fail(self):
        with mock.patch("gnsi_console.os") as mock_os:
            mock_os.remove = self.raise_exception_os_test
            result = self.gnsi_console_module.delete_checkpoint([""])
            assert result[0] == 1
            assert result[1] == "Failed to delete checkpoint with error: " + TEST_EXCEPTION_MESSAGE

    @pytest.mark.parametrize("password", [
        TEST_TEXT_PASSWORD, " synthetic spaced password ", "synthetic'unmatched",
        'synthetic"quote', r"synthetic\backslash", "-synthetic-option",
        "synthetic-\u00e9", "synthetic-" + "x" * 300,
    ])
    def test_get_hashed_password_success(self, password):
        with mock.patch("gnsi_console.subprocess.run") as run:
            run.return_value.stdout = TEST_HASHED_PASSWORD + "\n"
            assert self.gnsi_console_module.get_hashed_password(password) == TEST_HASHED_PASSWORD
        run.assert_called_once_with(
            ["openssl", "passwd", "-6", "-stdin"], input=password + "\n",
            text=True, encoding="utf-8", stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, check=True)

    @pytest.mark.parametrize("error", [
        OSError("synthetic-secret"),
        subprocess.CalledProcessError(
            1, ["openssl"], output="synthetic-secret", stderr="synthetic-secret"),
        UnicodeError("synthetic-secret"),
    ])
    def test_get_hashed_password_fail(self, error, caplog):
        with mock.patch("gnsi_console.subprocess.run", side_effect=error):
            assert not self.gnsi_console_module.get_hashed_password("synthetic-secret")
        assert "Failed to hash console password" in caplog.text
        assert "synthetic-secret" not in caplog.text

    def test_get_hashed_password_empty_output(self, caplog):
        with mock.patch("gnsi_console.subprocess.run") as run:
            run.return_value.stdout = ""
            assert not self.gnsi_console_module.get_hashed_password("synthetic-secret")
        assert "synthetic-secret" not in caplog.text

    @pytest.mark.parametrize("password", [
        "", None, 123, "synthetic\nsecret", "synthetic\rsecret", "synthetic\x00secret",
    ])
    def test_get_hashed_password_unsupported_input(self, password, caplog):
        with mock.patch("gnsi_console.subprocess.run") as run:
            assert not self.gnsi_console_module.get_hashed_password(password)
        run.assert_not_called()
        assert "synthetic" not in caplog.text

    def test_read_password_file_success(self):
        with mock.patch("gnsi_console.open") as mock_open:
            mock_file_handler = mock_open.return_value.__enter__.return_value
            mock_file_handler.readlines.return_value = TEST_OLD_PASSWORD_FILE_CONTENT.copy()
            result = self.gnsi_console_module.read_password_file()
            assert result[0] == TEST_OLD_PASSWORD_FILE_CONTENT
            assert not result[1]
            mock_file_handler.readlines.assert_called_once_with()

    def raise_ioerror_fh(self):
        raise IOError("IOError in unit test")

    def test_read_password_file_fail(self):
        with mock.patch("gnsi_console.open") as mock_open:
            mock_file_handler = mock_open.return_value.__enter__.return_value
            mock_file_handler.readlines = self.raise_ioerror_fh
            result = self.gnsi_console_module.read_password_file()
            assert not result[0]
            assert result[1] == "Failed to read password file with error: " + "IOError in unit test"

    def test_update_password_if_user_found_success(self):
        test_password_file_content = TEST_OLD_PASSWORD_FILE_CONTENT.copy()
        self.gnsi_console_module.update_password_if_user_found(TEST_VALID_USER,
                                                               TEST_HASHED_PASSWORD,
                                                               test_password_file_content)
        assert test_password_file_content == TEST_UPDATED_PASSWORD_FILE_CONTENT

    def test_update_password_if_user_found_fail(self):
        with mock.patch("gnsi_console.logger.error") as mock_logerror:
            test_password_file_content = TEST_OLD_PASSWORD_FILE_CONTENT.copy()
            self.gnsi_console_module.update_password_if_user_found(TEST_INVALID_USER,
                                                                   TEST_HASHED_PASSWORD,
                                                                   test_password_file_content)
            assert test_password_file_content == TEST_OLD_PASSWORD_FILE_CONTENT
            mock_logerror.assert_called_once_with("gnsi_console: The given user name: %s does "
                                                  "not exist in the password file"
                                                  % TEST_INVALID_USER)

    def test_update_password_rejects_username_prefix(self):
        records = [
            "alice:synthetic-short:100:0:99999:7:::\n",
            "alice_admin:synthetic-long:101:0:99999:7:::\n",
        ]
        original = records.copy()
        with mock.patch("gnsi_console.logger.error") as log_error:
            self.gnsi_console_module.update_password_if_user_found(
                "ali", TEST_HASHED_PASSWORD, records)
        assert records == original
        log_error.assert_called_once_with(
            "gnsi_console: The given user name: ali does not exist in the password file")

    def test_create_temp_passwd_file_success(self):
        with mock.patch.object(self.gnsi_console_module, "_write_password_file") as write_file:
            result = self.gnsi_console_module.create_temp_passwd_file(
                TEST_UPDATED_PASSWORD_FILE_CONTENT.copy())
            assert result[0] == 0
            assert result[1] == ""
            write_file.assert_called_once_with(
                PASSWD_FILE_TEMP, TEST_UPDATED_PASSWORD_FILE_CONTENT)

    @pytest.mark.parametrize("error", [
        OSError(TEST_EXCEPTION_MESSAGE), KeyError("shadow")
    ])
    def test_create_temp_passwd_file_fail(self, error):
        with mock.patch.object(
                self.gnsi_console_module, "_write_password_file", side_effect=error):
            result = self.gnsi_console_module.create_temp_passwd_file(
                TEST_UPDATED_PASSWORD_FILE_CONTENT.copy())
        assert result == (
            1, "Failed to create temporary password file with error: " + str(error))

    def test_set_fail_checkpoint_does_not_exist(self):
        with mock.patch("gnsi_console.os") as mock_os:
            mock_os.path.isfile.return_value = False
            result = self.gnsi_console_module.set([TEST_VALID_PASSWORD_CHANGE_REQEST])
            assert result[0] == 1
            assert result[1] == "Trying to update console password without creating checkpoint"
            mock_os.path.isfile.assert_called_once_with(PASSWD_FILE_CHECKPOINT_FILE)

    def test_set_fail_invalid_json(self):
        with mock.patch("gnsi_console.os") as mock_os:
            mock_os.path.isfile.return_value = True
            result = self.gnsi_console_module.set([TEST_INVALID_PASSWORD_CHANGE_REQEST])
            assert result[0] == 1
            assert result[1] == "Failed to parse json formatted password change request"
            mock_os.path.isfile.assert_called_once_with(PASSWD_FILE_CHECKPOINT_FILE)

    def test_set_fail_key_not_present(self):
        with mock.patch("gnsi_console.os") as mock_os:
            mock_os.path.isfile.return_value = True
            result = self.gnsi_console_module.set([TEST_RANDOM_PASSWORD_CHANGE_REQEST])
            assert result[0] == 1
            assert result[1] == "Received invalid password request"
            mock_os.path.isfile.assert_called_once_with(PASSWD_FILE_CHECKPOINT_FILE)

    def test_set_read_password_failed(self):
        with mock.patch("gnsi_console.os") as mock_os:
            with mock.patch("gnsi_console.GnsiConsole.read_password_file") as mock_read_password_file:
                mock_os.path.isfile.return_value = True
                mock_read_password_file.return_value = ([], "Read password file failed")
                result = self.gnsi_console_module.set([TEST_VALID_PASSWORD_CHANGE_REQEST])
                assert result[0] == 1
                assert result[1] == "Read password file failed"
                mock_os.path.isfile.assert_called_once_with(PASSWD_FILE_CHECKPOINT_FILE)
                mock_read_password_file.assert_called_once_with()

    def test_set_success(self):
        with mock.patch("gnsi_console.os") as mock_os:
            with mock.patch("gnsi_console.GnsiConsole.read_password_file") as mock_read_password_file:
                with mock.patch("gnsi_console.GnsiConsole.get_hashed_password") as mock_get_hashed_password:
                    with mock.patch("gnsi_console.GnsiConsole.update_password_if_user_found") as mock_update_password_if_user_found:
                        with mock.patch("gnsi_console.GnsiConsole.update_password_file") as mock_update_password_file:
                            with mock.patch("gnsi_console.GnsiConsole.create_temp_passwd_file") as mock_create_temp_passwd_file:
                                mock_os.path.isfile.return_value = True
                                mock_read_password_file.return_value = (TEST_OLD_PASSWORD_FILE_CONTENT.copy(), "")
                                mock_get_hashed_password.return_value = TEST_HASHED_PASSWORD
                                mock_create_temp_passwd_file.return_value = (0, "")
                                mock_update_password_file.return_value = (0, "Successfully updated console passwords")
                                result = self.gnsi_console_module.set([TEST_VALID_PASSWORD_CHANGE_REQEST])
                                assert result[0] == 0
                                assert result[1] == "set: Successfully updated console passwords"
                                assert mock_get_hashed_password.call_count == 2
                                assert mock_update_password_if_user_found.call_count == 2
                                mock_os.path.isfile.assert_called_once_with(PASSWD_FILE_CHECKPOINT_FILE)
                                mock_read_password_file.assert_called_once_with()
                                mock_get_hashed_password.assert_has_calls([mock.call("new_root_text_password"),
                                                                           mock.call("new_second_text_password")])
                                mock_update_password_if_user_found.assert_has_calls([mock.call("root", TEST_HASHED_PASSWORD, TEST_OLD_PASSWORD_FILE_CONTENT),
                                                                           mock.call("second_user", TEST_HASHED_PASSWORD, TEST_OLD_PASSWORD_FILE_CONTENT)])
                                mock_update_password_file.assert_called_once_with(PASSWD_FILE_TEMP)
                                mock_create_temp_passwd_file.assert_called_once_with(TEST_OLD_PASSWORD_FILE_CONTENT)

    def test_set_fail_create_temp_password_file_fail(self):
        with mock.patch("gnsi_console.os") as mock_os:
            with mock.patch("gnsi_console.GnsiConsole.read_password_file") as mock_read_password_file:
                with mock.patch("gnsi_console.GnsiConsole.get_hashed_password") as mock_get_hashed_password:
                    with mock.patch("gnsi_console.GnsiConsole.update_password_if_user_found") as mock_update_password_if_user_found:
                        with mock.patch("gnsi_console.GnsiConsole.create_temp_passwd_file") as mock_create_temp_passwd_file:
                            mock_os.path.isfile.return_value = True
                            mock_read_password_file.return_value = (TEST_OLD_PASSWORD_FILE_CONTENT.copy(), "")
                            mock_get_hashed_password.return_value = TEST_HASHED_PASSWORD
                            mock_create_temp_passwd_file.return_value = (1, "Failed to create temporary password file with error: test error message")
                            result = self.gnsi_console_module.set([TEST_VALID_PASSWORD_CHANGE_REQEST])
                            assert result[0] == 1
                            assert result[1] == "Failed to create temporary password file with error: test error message"
                            assert mock_get_hashed_password.call_count == 2
                            assert mock_update_password_if_user_found.call_count == 2
                            mock_os.path.isfile.assert_called_once_with(PASSWD_FILE_CHECKPOINT_FILE)
                            mock_read_password_file.assert_called_once_with()
                            mock_get_hashed_password.assert_has_calls([mock.call("new_root_text_password"),
                                                                       mock.call("new_second_text_password")])
                            mock_update_password_if_user_found.assert_has_calls([mock.call("root", TEST_HASHED_PASSWORD, TEST_OLD_PASSWORD_FILE_CONTENT),
                                                                       mock.call("second_user", TEST_HASHED_PASSWORD, TEST_OLD_PASSWORD_FILE_CONTENT)])
                            mock_create_temp_passwd_file.assert_called_once_with(TEST_OLD_PASSWORD_FILE_CONTENT)

    def test_set_name_and_password_keys_not_present(self):
        with mock.patch("gnsi_console.os") as mock_os:
            with mock.patch("gnsi_console.GnsiConsole.read_password_file") as mock_read_password_file:
                with mock.patch("gnsi_console.GnsiConsole.get_hashed_password") as mock_get_hashed_password:
                    with mock.patch("gnsi_console.GnsiConsole.update_password_if_user_found") as mock_update_password_if_user_found:
                        with mock.patch("gnsi_console.GnsiConsole.update_password_file") as mock_update_password_file:
                            with mock.patch("gnsi_console.GnsiConsole.create_temp_passwd_file") as mock_create_temp_passwd_file:
                                mock_os.path.isfile.return_value = True
                                mock_read_password_file.return_value = (TEST_OLD_PASSWORD_FILE_CONTENT.copy(), "")
                                mock_get_hashed_password.return_value = TEST_HASHED_PASSWORD
                                mock_create_temp_passwd_file.return_value = (0, "")
                                mock_update_password_file.return_value = (0, "Successfully updated console passwords")
                                remove_name_and_password_keys = json.loads(TEST_VALID_PASSWORD_CHANGE_REQEST)
                                remove_name_and_password_keys["ConsolePasswords"][0].pop("name")
                                remove_name_and_password_keys["ConsolePasswords"][1].pop("password")
                                result = self.gnsi_console_module.set([json.dumps(remove_name_and_password_keys)])
                                assert result[0] == 0
                                assert result[1] == "set: Successfully updated console passwords"
                                mock_os.path.isfile.assert_called_once_with(PASSWD_FILE_CHECKPOINT_FILE)
                                mock_read_password_file.assert_called_once_with()
                                mock_update_password_file.assert_called_once_with(PASSWD_FILE_TEMP)
                                mock_get_hashed_password.assert_not_called()
                                mock_update_password_if_user_found.assert_not_called()

    def test_set_name_hashed_password_fail_for_one_request(self):
        with mock.patch("gnsi_console.os") as mock_os:
            with mock.patch("gnsi_console.GnsiConsole.read_password_file") as mock_read_password_file:
                with mock.patch("gnsi_console.GnsiConsole.get_hashed_password") as mock_get_hashed_password:
                    with mock.patch("gnsi_console.GnsiConsole.update_password_if_user_found") as mock_update_password_if_user_found:
                        with mock.patch("gnsi_console.GnsiConsole.update_password_file") as mock_update_password_file:
                            with mock.patch("gnsi_console.GnsiConsole.create_temp_passwd_file") as mock_create_temp_passwd_file:
                                mock_os.path.isfile.return_value = True
                                mock_read_password_file.return_value = (TEST_OLD_PASSWORD_FILE_CONTENT.copy(), "")
                                mock_get_hashed_password.side_effect = [TEST_HASHED_PASSWORD, ""]
                                mock_create_temp_passwd_file.return_value = (0, "")
                                mock_update_password_file.return_value = (0, "Successfully updated console passwords")
                                result = self.gnsi_console_module.set([TEST_VALID_PASSWORD_CHANGE_REQEST])
                                assert result[0] == 0
                                assert result[1] == "set: Successfully updated console passwords"
                                assert mock_get_hashed_password.call_count == 2
                                mock_os.path.isfile.assert_called_once_with(PASSWD_FILE_CHECKPOINT_FILE)
                                mock_read_password_file.assert_called_once_with()
                                mock_get_hashed_password.assert_has_calls([mock.call("new_root_text_password"),
                                                                           mock.call("new_second_text_password")])
                                mock_update_password_if_user_found.assert_called_once_with("root", TEST_HASHED_PASSWORD, TEST_OLD_PASSWORD_FILE_CONTENT)
                                mock_update_password_file.assert_called_once_with(PASSWD_FILE_TEMP)
                                mock_create_temp_passwd_file.assert_called_once_with(TEST_OLD_PASSWORD_FILE_CONTENT)

    def test_register(self):
        result = register()
        assert result[0] == GnsiConsole
        assert result[1] == MOD_NAME

    @classmethod
    def teardown_class(cls):
        print("TEARDOWN")


class TestGnsiConsoleFiles:
    @pytest.fixture(autouse=True)
    def password_files(self, tmp_path, monkeypatch):
        self.directory = tmp_path
        self.shadow = tmp_path / "shadow"
        self.checkpoint = tmp_path / "shadow_checkpoint"
        self.staging = tmp_path / "shadow_temp"
        self.original = "".join(TEST_OLD_PASSWORD_FILE_CONTENT)
        self.shadow.write_text(self.original)
        self.shadow.chmod(0o600)
        monkeypatch.setattr(gnsi_console, "PASSWD_FILE", str(self.shadow))
        monkeypatch.setattr(gnsi_console, "PASSWD_FILE_CHECKPOINT_FILE", str(self.checkpoint))
        monkeypatch.setattr(gnsi_console, "PASSWD_FILE_TEMP", str(self.staging))
        with mock.patch.object(GnsiConsole, "__init__", return_value=None):
            self.console = GnsiConsole(MOD_NAME)
        # Verify ownership requests without requiring root to run these tests.
        self.fchown = mock.Mock(wraps=os.fchown if os.geteuid() == 0 else None)
        monkeypatch.setattr(gnsi_console.os, "fchown", self.fchown)

    def assert_private(self, path):
        metadata = path.stat()
        assert stat.S_IMODE(metadata.st_mode) == 0o600
        shadow_gid = grp.getgrnam("shadow").gr_gid
        self.fchown.assert_any_call(mock.ANY, 0, shadow_gid)
        if os.geteuid() == 0:
            assert (metadata.st_uid, metadata.st_gid) == (0, shadow_gid)

    @pytest.mark.parametrize("payload", [
        '{"ConsolePasswords":[{"name":"root","password":"synthetic-secret"}]',
        json.dumps({"Unexpected": "synthetic-secret"}),
        json.dumps({"ConsolePasswords": "synthetic-secret"}),
        json.dumps(["synthetic-secret"]),
        "null",
    ])
    def test_invalid_requests_do_not_disclose_passwords(self, payload, caplog):
        assert self.console.create_checkpoint([""])[0] == 0
        result = self.console.set([payload])
        assert result[0] == 1
        assert "synthetic-secret" not in result[1] + caplog.text
        assert self.shadow.read_text() == self.original
        assert not self.staging.exists()

    def test_missing_fields_do_not_disclose_sibling_passwords(self, caplog):
        assert self.console.create_checkpoint([""])[0] == 0
        request = json.dumps({"ConsolePasswords": [
            {"password": "synthetic-invalid-secret"},
            {"name": "root", "password": "synthetic-valid-secret"},
        ]})
        with mock.patch.object(
                self.console, "get_hashed_password", return_value="synthetic-hash") as hash_password:
            assert self.console.set([request])[0] == 0
        hash_password.assert_called_once_with("synthetic-valid-secret")
        assert "synthetic-invalid-secret" not in caplog.text
        assert "synthetic-valid-secret" not in caplog.text
        assert "index 0" in caplog.text
        assert self.shadow.read_text() == (
            "root:synthetic-hash" + TRAILING_PASSWORD_INFO +
            TEST_OLD_PASSWORD_FILE_CONTENT[1])
        assert self.checkpoint.read_text() == self.original
        self.assert_private(self.shadow)

    @pytest.mark.parametrize("user_name", ["alice", "alice_admin"])
    def test_rotation_updates_only_exact_username(self, user_name):
        records = [
            "alice_admin:synthetic-long:100:1:30:5:2:200:\n",
            "alice:synthetic-short:99:2:40:6:3:300:\n",
            TEST_OLD_PASSWORD_FILE_CONTENT[1],
        ]
        self.shadow.write_text("".join(records))
        assert self.console.create_checkpoint([""])[0] == 0
        request = json.dumps({
            "ConsolePasswords": [{"name": user_name, "password": "synthetic-password"}]
        })
        with mock.patch.object(
                self.console, "get_hashed_password", return_value="synthetic-hash") as hash_password:
            assert self.console.set([request])[0] == 0
        hash_password.assert_called_once_with("synthetic-password")
        expected = [
            user_name + ":synthetic-hash" + TRAILING_PASSWORD_INFO
            if record.split(":", 1)[0] == user_name else record
            for record in records
        ]
        assert self.shadow.read_text() == "".join(expected)
        assert self.checkpoint.read_text() == "".join(records)
        self.assert_private(self.shadow)
        assert self.console.delete_checkpoint([""])[0] == 0

    @pytest.mark.parametrize("umask", [0o022, 0o000, 0o077])
    @pytest.mark.parametrize("initial_mode", [0o600, 0o644])
    @pytest.mark.parametrize("restore", [False, True])
    def test_rotation_and_checkpoint_permissions(self, umask, initial_mode, restore):
        self.shadow.chmod(initial_mode)
        previous_umask = os.umask(umask)
        try:
            assert self.console.create_checkpoint([""])[0] == 0
            assert self.checkpoint.read_text() == self.original
            self.assert_private(self.checkpoint)
            request = json.dumps({
                "ConsolePasswords": [{"name": "root", "password": "synthetic-password"}]
            })
            with mock.patch.object(
                    self.console, "get_hashed_password", return_value="synthetic-hash"):
                assert self.console.set([request])[0] == 0
            assert self.shadow.read_text() == (
                "root:synthetic-hash" + TRAILING_PASSWORD_INFO +
                TEST_OLD_PASSWORD_FILE_CONTENT[1])
            self.assert_private(self.shadow)
            assert not self.staging.exists()
            if restore:
                assert self.console.restore_checkpoint([""])[0] == 0
                assert self.shadow.read_text() == self.original
                self.assert_private(self.shadow)
            else:
                assert self.console.delete_checkpoint([""])[0] == 0
            assert not self.checkpoint.exists()
            assert not list(self.directory.glob(".*"))
        finally:
            os.umask(previous_umask)

    def test_staging_is_private_before_first_write(self):
        def lines():
            staging_files = list(self.directory.glob(".shadow_temp.*"))
            assert len(staging_files) == 1
            self.assert_private(staging_files[0])
            assert staging_files[0].read_text() == ""
            yield from TEST_UPDATED_PASSWORD_FILE_CONTENT

        assert self.console.create_temp_passwd_file(lines()) == (0, "")
        self.assert_private(self.staging)
        assert self.staging.read_text() == "".join(TEST_UPDATED_PASSWORD_FILE_CONTENT)
        assert self.shadow.read_text() == self.original

    @pytest.mark.parametrize("checkpoint", [False, True])
    @pytest.mark.parametrize("symlink", [False, True])
    def test_creation_replaces_stale_files_without_following_symlinks(self, checkpoint, symlink):
        destination = self.checkpoint if checkpoint else self.staging
        unrelated = self.directory / "unrelated"
        if symlink:
            unrelated.write_text("unrelated synthetic data")
            destination.symlink_to(unrelated)
        else:
            destination.write_text("stale synthetic data")
            destination.chmod(0o666)

        if checkpoint:
            result = self.console.create_checkpoint([""])
        else:
            result = self.console.create_temp_passwd_file(TEST_OLD_PASSWORD_FILE_CONTENT)
        assert result[0] == 0
        assert not destination.is_symlink()
        assert destination.read_text() == self.original
        self.assert_private(destination)
        if symlink:
            assert unrelated.read_text() == "unrelated synthetic data"

    def test_repeated_rotations(self):
        for content in [TEST_UPDATED_PASSWORD_FILE_CONTENT, TEST_OLD_PASSWORD_FILE_CONTENT]:
            assert self.console.create_checkpoint([""])[0] == 0
            assert self.console.create_temp_passwd_file(content)[0] == 0
            assert self.console.update_password_file(str(self.staging))[0] == 0
            assert self.console.delete_checkpoint([""])[0] == 0
            assert self.shadow.read_text() == "".join(content)
            self.assert_private(self.shadow)

    @pytest.mark.parametrize("fail_replace", [False, True])
    def test_existing_checkpoint_is_replaced_atomically(self, fail_replace):
        self.checkpoint.write_text("previous synthetic checkpoint")
        self.checkpoint.chmod(0o600)
        original_metadata = self.checkpoint.stat()
        if fail_replace:
            with mock.patch("gnsi_console.os.replace", side_effect=OSError("rename failed")):
                assert self.console.create_checkpoint([""])[0] == 1
            assert self.checkpoint.read_text() == "previous synthetic checkpoint"
            metadata = self.checkpoint.stat()
            for field in ("st_ino", "st_mode", "st_uid", "st_gid"):
                assert getattr(metadata, field) == getattr(original_metadata, field)
        else:
            assert self.console.create_checkpoint([""])[0] == 0
            assert self.checkpoint.read_text() == self.original
            self.assert_private(self.checkpoint)
        assert not list(self.directory.glob(".*"))

    @pytest.mark.parametrize("failure", ["fdopen", "fchmod", "fchown", "fsync", "replace"])
    def test_staging_failure_preserves_shadow_and_cleans_up(self, failure):
        with mock.patch.object(
                gnsi_console.os, failure, side_effect=OSError("injected failure")):
            result = self.console.create_temp_passwd_file(TEST_UPDATED_PASSWORD_FILE_CONTENT)
        assert result[0] == 1
        assert "injected failure" in result[1]
        assert self.shadow.read_text() == self.original
        assert not self.staging.exists()
        assert not list(self.directory.glob(".*"))

    def test_write_failure_cleans_up_partial_staging_file(self):
        def broken_lines():
            yield TEST_UPDATED_PASSWORD_FILE_CONTENT[0]
            raise OSError("write failed")

        assert self.console.create_temp_passwd_file(broken_lines()) == (
            1, "Failed to create temporary password file with error: write failed")
        assert self.shadow.read_text() == self.original
        assert not self.staging.exists()
        assert not list(self.directory.glob(".*"))

    @pytest.mark.parametrize("checkpoint", [False, True])
    @pytest.mark.parametrize("failure", ["fchmod", "fchown", "replace"])
    def test_install_failure_preserves_shadow_and_checkpoint(self, checkpoint, failure):
        source = self.checkpoint if checkpoint else self.staging
        source.write_text("".join(TEST_UPDATED_PASSWORD_FILE_CONTENT))
        source.chmod(0o600)
        with mock.patch.object(
                gnsi_console.os, failure, side_effect=OSError("injected failure")):
            result = self.console.update_password_file(str(source))
        assert result[0] == 1
        assert "injected failure" in result[1]
        assert self.shadow.read_text() == self.original
        assert source.exists() == checkpoint
        if checkpoint:
            assert source.read_text() == "".join(TEST_UPDATED_PASSWORD_FILE_CONTENT)

    def test_restore_repairs_legacy_checkpoint_permissions(self):
        self.checkpoint.write_text(self.original)
        self.checkpoint.chmod(0o644)
        assert self.console.restore_checkpoint([""])[0] == 0
        self.assert_private(self.shadow)
        assert self.shadow.read_text() == self.original

    @pytest.mark.parametrize("source_type", ["symlink", "hardlink", "directory", "fifo"])
    def test_install_rejects_unsafe_source(self, source_type):
        unrelated = self.directory / "unrelated"
        unrelated.write_text("unrelated synthetic data")
        unrelated.chmod(0o644)
        if source_type == "symlink":
            self.staging.symlink_to(unrelated)
        elif source_type == "hardlink":
            os.link(unrelated, self.staging)
        elif source_type == "directory":
            self.staging.mkdir()
        else:
            os.mkfifo(self.staging)

        assert self.console.update_password_file(str(self.staging))[0] == 1
        assert self.shadow.read_text() == self.original
        assert unrelated.read_text() == "unrelated synthetic data"
        assert stat.S_IMODE(unrelated.stat().st_mode) == 0o644

    def test_restore_rejects_symlink_checkpoint(self):
        unrelated = self.directory / "unrelated"
        unrelated.write_text("unrelated synthetic data")
        self.checkpoint.symlink_to(unrelated)
        assert self.console.restore_checkpoint([""])[0] == 1
        assert self.shadow.read_text() == self.original
        assert unrelated.read_text() == "unrelated synthetic data"

    def test_install_missing_source_fails_without_modifying_shadow(self):
        assert self.console.update_password_file(str(self.staging))[0] == 1
        assert self.shadow.read_text() == self.original

    @pytest.mark.parametrize("lines", [
        [], TEST_OLD_PASSWORD_FILE_CONTENT[:1], TEST_UPDATED_PASSWORD_FILE_CONTENT,
    ])
    def test_install_preserves_supplied_records(self, lines):
        assert self.console.create_temp_passwd_file(lines)[0] == 0
        assert self.console.update_password_file(str(self.staging))[0] == 0
        assert self.shadow.read_text() == "".join(lines)
        self.assert_private(self.shadow)

    def test_cleanup_failure_leaves_only_private_staging_data(self):
        with mock.patch("gnsi_console.os.replace", side_effect=OSError("rename failed")), \
                mock.patch("gnsi_console.os.remove", side_effect=OSError("cleanup failed")):
            result = self.console.create_temp_passwd_file(TEST_UPDATED_PASSWORD_FILE_CONTENT)
        assert result[0] == 1
        assert "cleanup failed" in result[1]
        assert self.shadow.read_text() == self.original
        assert not self.staging.exists()
        staging_files = list(self.directory.glob(".shadow_temp.*"))
        assert len(staging_files) == 1
        self.assert_private(staging_files[0])

    def test_install_failure_reports_cleanup_failure(self):
        assert self.console.create_temp_passwd_file(TEST_UPDATED_PASSWORD_FILE_CONTENT)[0] == 0
        with mock.patch("gnsi_console.os.replace", side_effect=OSError("rename failed")), \
                mock.patch("gnsi_console.os.remove", side_effect=OSError("cleanup failed")):
            result = self.console.update_password_file(str(self.staging))
        assert result[0] == 1
        assert "rename failed" in result[1] and "cleanup failed" in result[1]
        assert self.shadow.read_text() == self.original
        self.assert_private(self.staging)
