"""gNSI console module used to manage console credentials"""

import grp
import json
import os
import logging
import stat
import subprocess
import tempfile

from host_modules import host_service

MOD_NAME = 'gnsi_console'

# File path which consists of console password
PASSWD_FILE = "/etc/shadow"
PASSWD_FILE_CHECKPOINT_FILE = PASSWD_FILE + "_checkpoint"
PASSWD_FILE_TEMP = PASSWD_FILE + "_temp"

# Openssl command to generate hashed password using SHA512-based algorithm
OPENSSL_COMMAND = ["openssl", "passwd", "-6", "-stdin"]

# Constant trailing info regarding each password in the password file
TRAILING_PASSWORD_INFO = ":12215:0:99999:7:::\n"

logger = logging.getLogger(__name__)

class GnsiConsole(host_service.HostModule):
    """DBus endpoint used to update console credentials for an existing user
    """

    @host_service.method(host_service.bus_name(MOD_NAME), in_signature='as', out_signature='is')
    def create_checkpoint(self, options):
        """Creates checkpoint for console password file so that the current
           state can be restored later using restore_checkpoint(). create_checkpoint() will be
           invoked when gNSI client starts the password change process."""
        try:
            with open(PASSWD_FILE, 'r') as password_file:
                self._write_password_file(PASSWD_FILE_CHECKPOINT_FILE, password_file)
        except Exception as error:
            return 1, "Failed to create checkpoint with error: " + str(error)
        return 0, "Successfully created checkpoint"

    @host_service.method(host_service.bus_name(MOD_NAME), in_signature='as', out_signature='is')
    def restore_checkpoint(self, options):
        """Restore the state of the console password file to the state when
           create_checkpoint() is called, i.e., to the state when the password change process has started.
           Here, a move operation is performed as move is an atomic operation."""
        if not os.path.isfile(PASSWD_FILE_CHECKPOINT_FILE):
            return 1, "Checkpoint file is not present"

        # Update the /etc/shadow with the checkpoint file
        result = self.update_password_file(PASSWD_FILE_CHECKPOINT_FILE)
        return result[0], "restore_checkpoint: " + result[1]

    @host_service.method(host_service.bus_name(MOD_NAME), in_signature='as', out_signature='is')
    def delete_checkpoint(self, options):
        """Deletes the checkpoint file created in create_checkpoint().
           delete_checkpoint() is invoked at the end of the successful password
           change process."""
        try:
            os.remove(PASSWD_FILE_CHECKPOINT_FILE)
        except Exception as error:
            return 1, "Failed to delete checkpoint with error: " + str(error)
        return 0, "Successfully deleted checkpoint"

    def get_hashed_password(self, text_password):
        """Generates and returns hashed password for given text password using
           SHA-512-based password algorithm. Returns empty string on failure."""
        if (not isinstance(text_password, str) or not text_password or
                any(character in text_password for character in "\x00\r\n")):
            logger.error("%s: Unsupported console password value", MOD_NAME)
            return ""
        try:
            result = subprocess.run(
                OPENSSL_COMMAND, input=text_password + "\n",
                text=True, encoding="utf-8", stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, check=True)
            hashed_password = result.stdout.strip()
        except (OSError, subprocess.SubprocessError, UnicodeError):
            hashed_password = ""
        if not hashed_password:
            logger.error("%s: Failed to hash console password", MOD_NAME)
        return hashed_password

    def read_password_file(self):
        """Read contents of /etc/shadow password file and return its contents
           in the form of a list where each line is an element in the list"""
        try:
            with open(PASSWD_FILE, 'r') as f:
                password_file_content_list = f.readlines()
        except IOError as error:
            return [], "Failed to read password file with error: " + str(error)
        return password_file_content_list, ""

    def update_password_if_user_found(self, user_name, user_password,
                                      password_file_content_list):
        """If user with user_name is found in password_file_content_list, then
           this function will update password with user_password in
           password_file_content_list. Logs an error if user_name is not found"""
        found_user = False
        for index,each_line in enumerate(password_file_content_list):
            if each_line.split(':', 1)[0] == user_name:
                found_user = True
                password_file_content_list[index] = (user_name + ":" +
                                                     user_password +
                                                     TRAILING_PASSWORD_INFO)
        if not found_user:
            logger.error("%s: The given user name: %s does not exist in the "
                             "password file" % (MOD_NAME, user_name))

    def _write_password_file(self, path, password_file_content_list):
        """Atomically write a root-owned password file with mode 0600."""
        fd, staging_path = tempfile.mkstemp(
            prefix='.' + os.path.basename(path) + '.',
            dir=os.path.dirname(path))
        try:
            with os.fdopen(fd, 'w') as password_file:
                fd = None
                os.fchown(password_file.fileno(), 0, grp.getgrnam('shadow').gr_gid)
                os.fchmod(password_file.fileno(), 0o600)
                password_file.writelines(password_file_content_list)
                password_file.flush()
                os.fsync(password_file.fileno())
            os.replace(staging_path, path)
        finally:
            if fd is not None:
                os.close(fd)
            if os.path.lexists(staging_path):
                os.remove(staging_path)

    def create_temp_passwd_file(self, password_file_content_list):
        """Writes the contents of password_file_content_list into a temporary
           file"""
        rc = 0
        output = ""
        try:
            self._write_password_file(PASSWD_FILE_TEMP, password_file_content_list)
        except (OSError, KeyError) as error:
            rc = 1
            output = ("Failed to create temporary password file with error: "
                      + str(error))

        return rc, output

    def update_password_file(self, given_password_file):
        """Secure the given password file before atomically replacing shadow."""
        rc = 0
        output = "Successfully updated console passwords"
        try:
            fd = os.open(given_password_file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                file_stat = os.fstat(fd)
                if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_nlink != 1:
                    raise OSError("Password file must be a regular file with one link")
                os.fchmod(fd, 0o600)
                os.fchown(fd, 0, grp.getgrnam('shadow').gr_gid)
            finally:
                os.close(fd)
            os.replace(given_password_file, PASSWD_FILE)
        except Exception as error:
            rc = 1
            output = ("Failed to replace original password file with "
                      "given password file with error: "
                      + str(error))

        # Retain a checkpoint on failure so restoration can be retried.
        if rc and given_password_file == PASSWD_FILE_TEMP and os.path.isfile(given_password_file):
            try:
                os.remove(given_password_file)
            except Exception as error:
                output += (" and also failed to remove given password file "
                           "with error: " + str(error))

        return rc, output

    @host_service.method(host_service.bus_name(MOD_NAME), in_signature='as', out_signature='is')
    def set(self, options):
        """Updates console passwords for exisitng users based on input request.
           This API does not support creation or deletion of new user accounts."""
        if not os.path.isfile(PASSWD_FILE_CHECKPOINT_FILE):
            return 1, "Trying to update console password without creating checkpoint"

        """Convert input json formatted password set request into python dict.
           console_password_info_dict is a python dict with the following format:
              {
               "ConsolePasswords": [
                 { "name": "alice", "password" : "password-alice" },
                 { "name": "bob", "password" : "password-bob" }
               ]
              }
        """
        try:
            console_password_info_dict = json.loads(options[0])
        except (json.JSONDecodeError, IndexError, TypeError):
            return 1, "Failed to parse json formatted password change request"

        if (not isinstance(console_password_info_dict, dict) or
                not isinstance(console_password_info_dict.get("ConsolePasswords"), list)):
            return 1, "Received invalid password request"

        # Return on failed to read contents of /etc/shadow file
        password_file_content_list, errstr = self.read_password_file()
        if not password_file_content_list:
            return 1, errstr

        # Iterate over each line in password file and update the passwords for
        # the corresponding users in the input request
        for index, each_request in enumerate(console_password_info_dict["ConsolePasswords"]):
            # Skip processing the current element in input request if
            # either "name" or "password" key is missing
            if (not isinstance(each_request, dict) or
                    not isinstance(each_request.get("name"), str) or
                    not isinstance(each_request.get("password"), str)):
                logger.error("%s: Either name or password is not present at "
                                 "index %d in password change request"
                                 % (MOD_NAME, index))
                continue

            hashed_password = self.get_hashed_password(each_request["password"])
            if not hashed_password:
                continue

            self.update_password_if_user_found(each_request["name"], hashed_password,
                                               password_file_content_list)

        # Create a temporary password file with new changes
        err, errstr = self.create_temp_passwd_file(password_file_content_list)
        if err:
            return err, errstr

        # Update the contents in /etc/shadow password file
        result = self.update_password_file(PASSWD_FILE_TEMP)
        return result[0], "set: " + result[1]


def register():
    """Return the class name"""
    return GnsiConsole, MOD_NAME
