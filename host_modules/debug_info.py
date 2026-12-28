"""Debug Artifact Collector.

This host service module implements the backend support for 
collecting host debug artifacts. Depending on the log level 
and board type input, the relevant log files, DB snapshots, 
counters, record files, and various command outputs are collected 
and aggregated under a specified artifact directory and the directory is 
compressed to a *.tar.gz in the host.

As part of the SONiC Debug artifact collection,below are the list of files.
core, log, db, counter files, routing.txt and version.txt
"""

from datetime import datetime
import json
import logging
import os
import re
import shlex
import shutil
import stat
import subprocess
import tempfile

from host_modules import host_service
from utils.sonic_db_utils import SonicDbUtils
from swsscommon import swsscommon

MOD_NAME = "debug_info"
ARTIFACT_DIR = "/tmp/dump"
NONVOLATILE_PARTITION = "/var/log/"
NONVOLATILE_ARTIFACT_DIR = "/var/log/dump"
NONVOLATILE_STORAGE_REQUIRED = 5 * 10**8
NONVOLATILE_TMP_FLAG = "/tmp/nonvolatile_saved"
ARTIFACT_DIR_HOST = "host"
DB_ARTIFACT_DIR = ARTIFACT_DIR_HOST + "/db"
CORE_DIR = "core"
ARTIFACT_LEVEL_ALERT = "alert"
ARTIFACT_LEVEL_CRITICAL = "critical"
ARTIFACT_LEVEL_ALL = "all"
LOG_LEVEL_KEY = "level"
PERSISTENT_STORAGE_KEY = "use_persistent_storage"


DEBUG_INFO_FLAG = "debug_info"
DEFAULT_HOSTNAME = "switch"

logger = logging.getLogger(__name__)

class DebugArtifactCollector(host_service.HostModule):
  """DBus endpoint that collects debug artifacts."""

  def __init__(self, mod_name):
    self._hostname = DEFAULT_HOSTNAME
    self._board_type = ""
    super(DebugArtifactCollector, self).__init__(mod_name)

  @staticmethod
  def _prepare_artifact_directory(directory):
    """Keep diagnostic storage private and reject substituted directories."""
    try:
      os.mkdir(directory, mode=0o700)
    except FileExistsError:
      pass
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
      if os.fstat(descriptor).st_uid != os.geteuid():
        raise PermissionError("Artifact directory has an unexpected owner")
      # Validated directory: owner-only traversal requires execute permission.
      # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions
      os.fchmod(descriptor, 0o700)
    finally:
      os.close(descriptor)

  @staticmethod
  def _run_command(cmd: str | list[str], timeout: int = 20, *,
                   output_file: str | None = None):
    """Run a command and handle stdout redirection without a shell."""
    mode = "w"
    if isinstance(cmd, str):
      if " > " in cmd or " >> " in cmd:
        append = " >> " in cmd
        parts = cmd.split(" >> " if append else " > ")
        cmd = parts[0]
        output_file = parts[1].strip()
        mode = "a" if append else "w"
      cmd = shlex.split(cmd)

    if output_file is not None:
      try:
        with open(output_file, mode) as f:
          proc = subprocess.Popen(
            cmd,
            stdout=f, # Redirect stdout to file directly
            stderr=subprocess.PIPE,
            shell=False, # Semgrep safe
            text=True,
            close_fds=True)
        stdout, stderr = proc.communicate(timeout=timeout)
        return proc.returncode, "", stderr
      except Exception as e:
        return 1, "", str(e)

    # Standard command without redirection
    proc = subprocess.Popen(
        cmd,
        shell=False, # Semgrep safe
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        close_fds=True)
    try:
      stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
      proc.kill()
      return 1, "command timeout", "command timeout"
    return proc.returncode, stdout, stderr

  @staticmethod
  def get_device_metadata() -> str:
    """
    Get hostname and board_type from CONFIG_DB
    using a single swsscommon call.
    """
    hostname = DEFAULT_HOSTNAME
    board_type = ""
    try:
      # Connect to CONFIG_DB
      db = swsscommon.SonicV2Connector(use_unix_socket_path=True)
      db.connect(db.CONFIG_DB)
      # Get device metadata
      metadata = db.get_all(db.CONFIG_DB, 'DEVICE_METADATA|localhost')
      db.close()
      if not metadata:
        logger.warning("DEVICE_METADATA|localhost empty or missing")
        return hostname, board_type
      hostname = metadata.get('hostname', hostname)
      board_type = metadata.get('platform', board_type)
    except Exception as e:
      logger.warning(f"Failed to read hostname/board_type from CONFIG_DB: {e}")
    return hostname, board_type
  
  @staticmethod
  def _collect_counter_artifacts(directory: str, prefix: str,
                                 board_type: str) -> None:
    COUNTER_CMDS = [
        "top -b -n 1 -w 500 > {}/top.txt",
        ('docker exec -i database '
        'sonic-db-dump -t unix_socket -n COUNTERS_DB -y > {}/counter_db.json'),
    ]
    counter_artifact_dir = os.path.join(
        directory,
        datetime.now().strftime(prefix + "counter_%Y%m%d_%H%M%S"))
    os.makedirs(counter_artifact_dir, exist_ok=True)

    for cmd in COUNTER_CMDS:
      rc, _, err = DebugArtifactCollector._run_command(cmd.format(counter_artifact_dir), timeout=60)
      if rc != 0:
        # Continue the artifact collection in case of error.
        logger.warning(f"fail to execute command {cmd}, error:{err}")

  @staticmethod
  def _collect_teamdctl_data(artifact_dir_host):
    TEAMD_CTL_CMD = 'docker exec -i teamd teamdctl {} state dump'
    try:
      portchannels = SonicDbUtils.get_portchannels()
      if not portchannels:
        logger.warning("teamdctl: No PortChannels found, skipping teamdctl collection")
        return
      for trk in portchannels:
        teamdctl_cmd = shlex.split(TEAMD_CTL_CMD.format(trk))
        teamdctl_result = subprocess.run(
            teamdctl_cmd, shell=False, capture_output=True, text=True)
        if teamdctl_result.returncode == 0:
          filepath = os.path.join(artifact_dir_host, f'teamdctl_{trk}.txt')
          try:
            with open(filepath, 'w') as f:
              f.write(teamdctl_result.stdout)
              # If the filepath is invalid, then just return silently. If the
              # filepath is valid, the file will be created.
          except FileNotFoundError:
            logger.warning(
                f"teamdctl: Could not write file {filepath},invalid path. Skipping write."
              )
        else:
          logger.warning(
              f"Error running teamdctl for {trk}: {teamdctl_result.stderr}")
    except Exception as e:
      logger.warning(f"Failed to collect Portchannel data: {e}")

  @staticmethod
  def _dir_size(path: str) -> int:
    """Return the total size in bytes of the files under path, 0 if missing."""
    total = 0
    for root, _, files in os.walk(path):
      for name in files:
        try:
          total += os.path.getsize(os.path.join(root, name))
        except OSError:
          pass
    return total

  @staticmethod
  def _replace_persistent_artifact(source: str, artifact_name: str) -> None:
    """Make source the only artifact in NONVOLATILE_ARTIFACT_DIR.

    The copy goes to a temporary name in the same directory and is renamed
    into place, so a failed copy leaves the previous artifact as it was.
    """
    descriptor, staging = tempfile.mkstemp(
        prefix=".partial-", dir=NONVOLATILE_ARTIFACT_DIR)
    os.close(descriptor)
    try:
      shutil.copy(source, staging)
      os.replace(staging,
                 os.path.join(NONVOLATILE_ARTIFACT_DIR, artifact_name))
    except BaseException:
      try:
        os.unlink(staging)
      except OSError:
        pass
      raise

    for name in os.listdir(NONVOLATILE_ARTIFACT_DIR):
      if name == artifact_name:
        continue
      path = os.path.join(NONVOLATILE_ARTIFACT_DIR, name)
      try:
        if os.path.isdir(path) and not os.path.islink(path):
          shutil.rmtree(path)
        else:
          os.unlink(path)
      except OSError as e:
        logger.warning(
            f"fail to remove previous persistent artifact {path}: {e}")

  @staticmethod
  def _save_persistent_storage(artifact_name: str) -> None:
    if os.path.isfile(NONVOLATILE_TMP_FLAG):
      logger.warning(
          f"already exists, skipping saving artifacts to "
          f"persistent storage {NONVOLATILE_TMP_FLAG}")
      return
    try:
      with open(NONVOLATILE_TMP_FLAG, "w+"):
        pass
    except OSError as e:
      logger.warning(f"error creating flag in tmp: {NONVOLATILE_TMP_FLAG}, Error: {e}")
      return

    host_artifact_name = ARTIFACT_DIR + "/" + artifact_name
    try:
      artifact_size = os.path.getsize(host_artifact_name)
    except OSError:
      logger.warning(f"path {host_artifact_name} did not exist")
      return

    # Check before touching the previous persistent artifact, so that a save
    # that cannot happen does not lose it. The previous artifact makes way for
    # the new one, so its space counts as free.
    required = NONVOLATILE_STORAGE_REQUIRED + artifact_size
    _, _, free = shutil.disk_usage(NONVOLATILE_PARTITION)
    reclaimable = DebugArtifactCollector._dir_size(NONVOLATILE_ARTIFACT_DIR)
    if free + reclaimable < required:
      logger.warning(
          f"free space remaining on {NONVOLATILE_PARTITION}, "
          f"is less than {required}:{free + reclaimable}. "
          f"Not saving artifacts to persistent storage")
      return

    # Keep the previous artifact until the new one is in place, unless the
    # new one only fits once the previous one is gone.
    if free < required:
      shutil.rmtree(NONVOLATILE_ARTIFACT_DIR, ignore_errors=True)
      # The check above counted the previous artifact's space as free. The
      # removal may not release it, for example while the file is still open
      # or when it could not be removed, so measure again.
      _, _, free = shutil.disk_usage(NONVOLATILE_PARTITION)
      if free < required:
        logger.warning(
            f"free space remaining on {NONVOLATILE_PARTITION} after removing "
            f"the previous artifact is less than {required}:{free}. "
            f"Not saving artifacts to persistent storage")
        return

    try:
      DebugArtifactCollector._prepare_artifact_directory(NONVOLATILE_ARTIFACT_DIR)
      DebugArtifactCollector._replace_persistent_artifact(
          host_artifact_name, artifact_name)
    except Exception as e:
      logger.warning(f"fail to copy artifact to persistent storage: {e}")
 
  @staticmethod
  def _collect_host_files(artifact_dir_host):
    """
    Copy common host files/dirs into the artifact dir using Python APIs.
    This replaces shell 'cp -r' usage.
    """
    # 1) /var/log -> <artifact_dir_host>/var_log
    try:
      src = "/var/log"
      dst = os.path.join(artifact_dir_host, "var_log")
      if os.path.isdir(src):
        # copytree errors if dst exists; use copytree into a subdir name that doesn't exist yet
        if os.path.exists(dst):
          shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src, dst, dirs_exist_ok=True, ignore_dangling_symlinks=True)
      else:
        logger.warning(f"_collect_host_files: {src} does not exist, skipping")
    except Exception as e:
      logger.warning(f"_collect_host_files: failed to copy /var/log: {e}")
 
    # 2) /var/core -> <artifact_dir_host>/core (if exists)
    try:
      src = "/var/core"
      dst = os.path.join(artifact_dir_host, "core")
      if os.path.isdir(src):
        if os.path.exists(dst):
          shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src, dst)
      else:
        logger.warning(f"_collect_host_files: {src} does not exist, skipping")
    except Exception as e:
      logger.warning(f"_collect_host_files: failed to copy /var/core: {e}")
 
  @staticmethod
  def collect_artifacts(req: str, timestamp: str, board_type: str,
                        hostname: str):
    """Collect all artifacts for a given board type.

    Currently only host-level and DB artifacts are collected.
    Component-level (e.g., gnmi/orch) artifact collection is not supported

    This method can also be called by the CLI.

    Args:
      req: = string, a single JSON string that contains the log level, 
        and optional with persistent_storage flag to indicate if the artifacts should
        be stored in persistent storage, in addition to volatile storage
      timestamp: = string, a timestamp string that is used in the artifact name.
      board_type: = string, a string representation of the board type.
      hostname: = string, the hostname of the device, used to name the output
        directory.

    Returns:
      string: a return code and a return string to indicate the output artifact
      in the host.
    """
    COMMON_CMDS = [
        "show version > {}/version.txt",
        "ip -6 route > {}/routing.txt",
        "ip neigh >> {}/routing.txt",
        "ip route >> {}/routing.txt",
        "netstat -tplnaW | grep telemetry >> {}/routing.txt",
        "ip link >> {}/routing.txt",
    ]
    DB_CMDS = [
        ('docker exec -i database '
        'sonic-db-dump -t unix_socket -n APPL_DB -y > {}/appl_db.json'),
        ('docker exec -i database '
        'sonic-db-dump -t unix_socket -n ASIC_DB -y > {}/asic_db.json'),
        ('docker exec -i database '
        'sonic-db-dump -t unix_socket -n CONFIG_DB -y > {}/config_db.json'),
    ]
    try:
      request = json.loads(req)
    except json.JSONDecodeError:
      return 1, "invalid input: " + req
    log_level = request.get(LOG_LEVEL_KEY, ARTIFACT_LEVEL_ALERT)
    use_persistent_storage = request.get(
        PERSISTENT_STORAGE_KEY) if PERSISTENT_STORAGE_KEY in request else False
    
    dir_name = hostname + "_" + timestamp
    if re.fullmatch(r"[A-Za-z0-9_.-]+", dir_name) is None:
      return 1, "Invalid artifact directory name"
    artifact_dir_host = os.path.join(ARTIFACT_DIR, dir_name, ARTIFACT_DIR_HOST)
    db_artifact_dir = os.path.join(ARTIFACT_DIR, dir_name, DB_ARTIFACT_DIR)

    # Prepare directories
    try:
      DebugArtifactCollector._prepare_artifact_directory(ARTIFACT_DIR)
      os.mkdir(os.path.join(ARTIFACT_DIR, dir_name), mode=0o700)
      os.mkdir(artifact_dir_host, mode=0o700)
    except Exception as e:
      logger.warning(f"collect_artifacts: failed to create artifact directory {artifact_dir_host}: {e}")
      return 1, str(e)
    
    # Collect counter artifacts at the beginning of the collection.
    if log_level == ARTIFACT_LEVEL_CRITICAL or log_level == ARTIFACT_LEVEL_ALL:
      DebugArtifactCollector._collect_counter_artifacts(artifact_dir_host, "pre_",
                                           board_type)

    # Collect host files (replaces cp -r /var/log etc.)
    DebugArtifactCollector._collect_host_files(artifact_dir_host)
 
    # Collect routing/network text info and append outputs to routing.txt
    for cmd in COMMON_CMDS:
      rc, _, err = DebugArtifactCollector._run_command(cmd.format(artifact_dir_host))
      if rc != 0:
        # Continue the artifact collection in case of error.
        logger.warning(f"fail to execute command {cmd}, error:{err}")

    # Ensure core dir exists
    try:
      os.makedirs(os.path.join(artifact_dir_host, CORE_DIR), exist_ok=True)
    except Exception as e:
      logger.warning(f"collect_artifacts: failed to create core dir: {e}")

    DebugArtifactCollector._collect_teamdctl_data(artifact_dir_host)

    # DB commands collection (if requested by log_level)
    if log_level == ARTIFACT_LEVEL_CRITICAL or log_level == ARTIFACT_LEVEL_ALL:
      os.makedirs(db_artifact_dir, exist_ok=True)
      for cmd in DB_CMDS:
        rc, _, err = DebugArtifactCollector._run_command(cmd.format(db_artifact_dir), timeout=60)
        if rc != 0:
          # Continue the artifact collection in case of error.
          logger.warning(f"fail to execute command {cmd}, error:{err}")

      try:
        socket_path = swsscommon.SonicDBConfig.getDbSock("ASIC_DB")
        db_id = swsscommon.SonicDBConfig.getDbId("ASIC_DB")
      except Exception as e:
        logger.warning("Failed to look up ASIC_DB for vidtorid.txt: %s", e)
      else:
        rc, _, err = DebugArtifactCollector._run_command(
            ["docker", "exec", "-i", "database", "redis-cli", "-s", socket_path,
             "-n", str(db_id), "hgetall", "VIDTORID"],
            timeout=60, output_file=os.path.join(db_artifact_dir, "vidtorid.txt"))
        if rc != 0:
          logger.warning("Failed to collect vidtorid.txt: %s", err)

    # Collect counter artifacts at the end of the collection.
    if log_level == ARTIFACT_LEVEL_CRITICAL or log_level == ARTIFACT_LEVEL_ALL:
      DebugArtifactCollector._collect_counter_artifacts(artifact_dir_host, "post_",
                                           board_type)

    artifact_name = dir_name + ".tar.gz"
    host_artifact_name = ARTIFACT_DIR + "/" + artifact_name
    try:
      descriptor = os.open(
          host_artifact_name,
          os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
          0o600)
      os.close(descriptor)
    except OSError as error:
      logger.warning(f"collect_artifacts: failed to create archive: {error}")
      try:
        shutil.rmtree(os.path.join(ARTIFACT_DIR, dir_name))
      except OSError as cleanup_error:
        logger.warning(f"collect_artifacts: failed to remove staging directory: {cleanup_error}")
      return 1, str(error)

    cmd = ("tar -C " + ARTIFACT_DIR + " -zcvf " + host_artifact_name + " " +
           dir_name)

    rc, _, err = DebugArtifactCollector._run_command(cmd, timeout=60)
    shutil.rmtree(os.path.join(ARTIFACT_DIR, dir_name), ignore_errors=True)
    if rc != 0:
      return rc, "fail to execute command '" + cmd + "': " + err

    if use_persistent_storage:
      DebugArtifactCollector._save_persistent_storage(artifact_name)
    
    return 0, host_artifact_name

  @host_service.method(
      host_service.bus_name(MOD_NAME), in_signature="as", out_signature="is")
  def collect(self, options):
    """DBus entrypoint to collect debug artifacts from host"""
    # Converts single string input into a one-element list.
    if isinstance(options, str):
        options = [options]
    try:
      json.loads(options[0])
    except json.JSONDecodeError:
      return 1, "invalid input: " + options[0]

    if not self._board_type or self._hostname == DEFAULT_HOSTNAME:
      self._hostname, self._board_type = DebugArtifactCollector.get_device_metadata()

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S%f")
    try:
      rc, artifact_path = self.collect_artifacts(options[0], timestamp, self._board_type, self._hostname)
    except Exception as error:
      return 1, "Artifact collection failed: " + str(
          error)
    if rc != 0:
      return rc, artifact_path
    return 0, artifact_path

  @host_service.method(
      host_service.bus_name(MOD_NAME), in_signature="as", out_signature="is")
  def check(self, options):
    """Always ready because artifact collection is synchronous."""
    return 0, "Artifact ready"

  @host_service.method(
      host_service.bus_name(MOD_NAME), in_signature="as", out_signature="is")
  def ack(self, options):
    """Delete a regular artifact directly beneath the diagnostic directory."""
    if isinstance(options, str):
        options = [options]
    if (not isinstance(options, (list, tuple)) or len(options) != 1
        or not isinstance(options[0], str) or "\0" in options[0]):
      return 1, "Invalid artifact path"
    artifact = os.path.normpath(options[0])
    if (not os.path.isabs(artifact)
        or os.path.dirname(artifact) != os.path.abspath(ARTIFACT_DIR)):
      return 1, "Invalid artifact path"
    try:
      directory = os.open(
          ARTIFACT_DIR, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
      try:
        if os.fstat(directory).st_uid != os.geteuid():
          raise PermissionError("Artifact directory has an unexpected owner")
        name = os.path.basename(artifact)
        if not stat.S_ISREG(os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode):
          return 1, "Invalid artifact file"
        os.unlink(name, dir_fd=directory)
      finally:
        os.close(directory)
    except FileNotFoundError:
      return 1, "Artifact file not found: " + str(artifact)
    except PermissionError:
      return 1, "Artifact file permission denied: " + str(artifact)
    except OSError as error:
      return 1, "Failed to delete artifact file with error: " + str(error)
    return 0, ""

def register():
  """Return class name."""
  return DebugArtifactCollector, MOD_NAME
