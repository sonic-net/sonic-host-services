"""Collects techsupport, NPU techsupport, and udump for one Healthz Check.

start() returns the job JSON at once. The worker writes each archive under
ARTIFACT_DIR. status() reports READY, PENDING, FAILED, or MISSING.
acknowledge() deletes one archive.
"""

import collections
import glob
import json
import logging
import os
import re
import shutil
import signal
import stat
import subprocess
import threading
from datetime import datetime

from host_modules import secure_dir

logger = logging.getLogger(__name__)

ARTIFACT_DIR = "/tmp/dump"
DUMP_DIR = "/var/dump"
MIN_FREE_BYTES = 1 << 30
# Unacknowledged jobs kept in ARTIFACT_DIR, the new one included. /tmp is memory, so a
# Check that starts when the limit is reached removes the archives of the oldest job.
MAX_JOBS = 3
STAMP_LEN = len("20260101_000000000000")
# Space left free in ARTIFACT_DIR after an archive is written, for other users of /tmp.
ARCHIVE_RESERVE = 64 << 20
# Limit for compressing a collector's output (NPU techsupport and udump; generate_dump already
# makes a .tar.gz and is only copied). Compressing a local file takes minutes at most, so this is
# much shorter than the collector's own limit. Worst case for one Check: 3 x 20 min to collect
# plus 2 x COMPRESS_TIMEOUT to compress.
COMPRESS_TIMEOUT = 5 * 60
# Full paths, like the collector argvs, so the result does not depend on host-service's PATH.
NICE = "/usr/bin/nice"
GZIP = "/bin/gzip"
TAR = "/bin/tar"

Collector = collections.namedtuple(
    "Collector",
    ["kind", "argv", "suffix", "globs", "source_re", "path_re", "timeout", "min_free"])

COLLECTORS = (
    Collector(
        kind="techsupport",
        argv=["/usr/local/bin/generate_dump", "-t", "5"],
        suffix="_techsupport.tar.gz",
        globs=("sonic_dump_*.tar.gz",),
        source_re=re.compile(r"sonic_dump_[A-Za-z0-9._-]+\.tar\.gz"),
        path_re=None,
        timeout=20 * 60,
        min_free=1 << 30),
    Collector(
        kind="npu_techsupport",
        argv=["/usr/bin/generate_npu_dump", "-P", "-t", "5"],
        suffix="_npu_techsupport.tar.gz",
        globs=("sonic_npu_dump_*.tar", "sonic_npu_dump_*.tar.gz"),
        source_re=re.compile(r"sonic_npu_dump_[A-Za-z0-9._-]+\.tar(?:\.gz)?"),
        path_re=None,
        timeout=20 * 60,
        min_free=1 << 30),
    Collector(
        kind="udump",
        argv=["/usr/bin/udump", "-t", "full", "--force"],
        suffix="_udump.tar.gz",
        globs=(),
        source_re=re.compile(r"[A-Za-z0-9._-]+"),
        path_re=re.compile(r"Created udump\s+(\S+)"),
        timeout=20 * 60,
        min_free=2 << 30),
)

# Collectors per component. Only the chassis has any today. The data is system-wide.
COMPONENT_COLLECTORS = {"chassis": COLLECTORS}

ERR_INVALID = "INVALID_ARGUMENT"
ERR_NOT_FOUND = "NOT_FOUND"
ERR_EXHAUSTED = "RESOURCE_EXHAUSTED"
ERR_PRECONDITION = "FAILED_PRECONDITION"
ERR_INTERNAL = "INTERNAL"

STATE_READY = "READY"
STATE_PENDING = "PENDING"
STATE_FAILED = "FAILED"
STATE_MISSING = "MISSING"

_COMPONENT_RE = re.compile(r"[A-Za-z0-9._:-]{1,64}")

_lock = threading.Lock()
_job = {}
_pending = set()


# sonic-gnmi gnmi_server/gnoi_healthz.go writes the same names out in checkArtifactIDPattern.
# Keep the two in sync when a collector or its suffix changes.
def id_regex():
    suffixes = "|".join(re.escape(c.suffix) for c in COLLECTORS)
    return re.compile(re.escape(ARTIFACT_DIR) + r"/[A-Za-z0-9._-]{1,128}(?:" + suffixes + ")")


def error(kind, message):
    return 1, "{}: {}".format(kind, message)


def free_bytes(path=None):
    """Free bytes on the filesystem that holds path, ARTIFACT_DIR by default. A directory
    that does not exist yet is measured through its nearest parent that does."""
    path = path or ARTIFACT_DIR
    while not os.path.exists(path) and path != "/":
        path = os.path.dirname(path)
    return shutil.disk_usage(path).free


def job_key(name):
    """The host_stamp part of an archive name, or None if the file is not ours."""
    for ext in (".partial", ".failed"):
        if name.endswith(ext):
            name = name[:-len(ext)]
    # The longest suffix first, because "_npu_techsupport..." also ends with "_techsupport...".
    for collector in sorted(COLLECTORS, key=lambda c: -len(c.suffix)):
        if name.endswith(collector.suffix):
            return name[:-len(collector.suffix)]
    return None


def old_job_files():
    """The files of the oldest jobs. Removing them keeps the newest MAX_JOBS - 1 jobs, so the
    job about to start makes MAX_JOBS. Nothing is removed here."""
    jobs = {}
    for name in os.listdir(ARTIFACT_DIR):
        key = job_key(name)
        if key:
            jobs.setdefault(key, []).append(name)
    ordered = sorted(jobs, key=lambda key: key[-STAMP_LEN:])
    return [os.path.join(ARTIFACT_DIR, name)
            for key in ordered[:max(0, len(ordered) - (MAX_JOBS - 1))]
            for name in jobs[key]]


def file_bytes(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def remove_files(paths):
    for path in paths:
        try:
            os.remove(path)
        except OSError as exc:
            logger.warning("could not remove %s: %s", path, exc)


def is_available(collector):
    return os.access(collector.argv[0], os.X_OK)


def is_multi_asic():
    try:
        from sonic_py_common import multi_asic
        return multi_asic.is_multi_asic()
    except ImportError:
        return False


def is_supported(collector):
    """udump needs -n <namespace> on a multi-ASIC device, which is out of scope here.
    generate_dump and generate_npu_dump loop over all ASICs themselves."""
    return not (collector.kind == "udump" and is_multi_asic())


# Identity of the real artifact directory, pinned without following a symlink.
_artifact_dir = None


# gnmi bind-mounts this directory into its container (sonic-buildimage, docker-gnmi.mk) and keeps
# that mount's directory. Never remove or recreate /tmp/dump, or gnmi keeps the old directory and
# stops seeing new archives. This function only creates the directory when it is missing.
def ensure_artifact_dir(create=True):
    """Pin the artifact directory. With create, secure_dir makes and restricts it.
    Refuse a symlink or a directory this service does not own."""
    global _artifact_dir
    if create:
        secure_dir.prepare(ARTIFACT_DIR)
    fd = os.open(ARTIFACT_DIR, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid():
            raise OSError("artifact directory must be owned by this service")
        _artifact_dir = (info.st_dev, info.st_ino)
    finally:
        os.close(fd)


def valid_id(artifact_id):
    if not isinstance(artifact_id, str) or not id_regex().fullmatch(artifact_id):
        return False
    if _artifact_dir is None:
        try:
            ensure_artifact_dir(create=False)
        except OSError:
            return False
    try:
        info = os.lstat(os.path.dirname(artifact_id))
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and (info.st_dev, info.st_ino) == _artifact_dir


def start(request, hostname):
    """Return (rc, job JSON). A second call while a job is running returns that job."""
    try:
        body = json.loads(request)
    except (TypeError, ValueError):
        return error(ERR_INVALID, "request is not valid JSON")
    component = body.get("component") if isinstance(body, dict) else None
    if not isinstance(component, str) or not _COMPONENT_RE.fullmatch(component):
        return error(ERR_INVALID, "invalid component name")
    if component not in COMPONENT_COLLECTORS:
        return error(ERR_INVALID, "no collectors for component {}".format(component))

    safe_host = re.sub(r"[^A-Za-z0-9._-]", "_", hostname or "switch")[:64] or "switch"
    with _lock:
        if _pending:
            return 0, json.dumps(_job)
        try:
            ensure_artifact_dir()
            old_files = old_job_files()
            # The oldest job goes only when the new job starts, but its space counts as free.
            free = free_bytes() + sum(file_bytes(path) for path in old_files)
        except OSError as exc:
            return error(ERR_INTERNAL, "artifact directory unavailable: {}".format(exc))
        if free < MIN_FREE_BYTES:
            return error(ERR_EXHAUSTED, "not enough free space for a diagnostic archive")
        collectors = [c for c in COMPONENT_COLLECTORS[component] if is_available(c) and is_supported(c)]
        if not collectors:
            return error(ERR_INTERNAL, "no diagnostic collector is installed")
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S%f")
        items = []
        pattern = id_regex()
        for collector in collectors:
            artifact_id = "{}/{}_{}{}".format(ARTIFACT_DIR, safe_host, stamp, collector.suffix)
            if not pattern.fullmatch(artifact_id):
                return error(ERR_INTERNAL, "could not build an artifact id")
            items.append((collector, artifact_id))
        _job.clear()
        _job["job"] = "{}_{}".format(safe_host, stamp)
        _job["artifacts"] = [{"kind": c.kind, "id": i} for c, i in items]
        _pending.clear()
        _pending.update(i for _, i in items)
        reply = json.dumps(_job)
        # The worker waits at this gate until the oldest job is gone, so its own free-space
        # check sees the space that job held.
        gate = threading.Event()
        try:
            threading.Thread(target=run_job, args=(items, gate), daemon=True).start()
        except Exception as exc:  # pylint: disable=broad-except
            # No worker will clear these, so give the reservation back. Nothing is removed,
            # because no new job replaces the oldest one.
            _pending.clear()
            _job.clear()
            return error(ERR_INTERNAL, "could not start the collection: {}".format(exc))
        try:
            # The worker exists, so the new job will run and the oldest job can go.
            remove_files(old_files)
        finally:
            gate.set()
    return 0, reply


def run_job(items, gate=None):
    if gate is not None:
        gate.wait()
    for collector, artifact_id in items:
        collect(collector, artifact_id)


def safe_source(path, collector):
    real = os.path.realpath(path)
    root = os.path.realpath(DUMP_DIR)
    if os.path.dirname(real) != root:
        raise ValueError("archive is outside the dump directory")
    if not collector.source_re.fullmatch(os.path.basename(real)):
        raise ValueError("archive name is not a {} archive".format(collector.kind))
    if not os.path.isfile(real):
        raise ValueError("archive is not a regular file")
    return real


def listing(collector):
    found = set()
    for pattern in collector.globs:
        found.update(glob.glob(os.path.join(DUMP_DIR, pattern)))
    return found


def tail(data):
    return data.decode("utf-8", "replace")[-200:] if data else ""


def reported_path(proc):
    """Last non-empty stdout line. generate_dump and generate_npu_dump print the path there."""
    data = proc.stdout or b""
    if len(data) > 8192:
        data = data[-8192:]
    lines = [line.strip() for line in data.decode("utf-8", "replace").splitlines() if line.strip()]
    return lines[-1] if lines else ""


def find_source(collector, proc, before):
    """Return (output file, files to remove). Only the file the program reported is used."""
    name = os.path.basename(collector.argv[0])
    if collector.path_re is not None:
        match = collector.path_re.search(proc.stdout.decode("utf-8", "replace")
                                         if proc.stdout else "")
        if not match:
            raise RuntimeError("{} did not report an output file, rc {} {}".format(
                name, proc.returncode, tail(proc.stderr)))
        path = match.group(1)
        if "/" not in path:
            path = os.path.join(DUMP_DIR, path)
        source = safe_source(path, collector)
        return source, [source]
    created = sorted(listing(collector) - before)
    reported = reported_path(proc)
    if not reported:
        if not created:
            raise RuntimeError("{} produced no archive, rc {} {}".format(
                name, proc.returncode, tail(proc.stderr)))
        raise RuntimeError("{} did not report an output file, rc {} {}".format(
            name, proc.returncode, tail(proc.stderr)))
    path = reported if "/" in reported else os.path.join(DUMP_DIR, reported)
    source = safe_source(path, collector)
    if os.path.basename(source) not in set(os.path.basename(p) for p in created):
        raise ValueError("archive was not made by {}".format(name))
    return source, [source]


def write_archive(source, partial, timeout):
    """Write source to partial as a .tar.gz. A compressor that runs past timeout seconds
    is killed and subprocess.TimeoutExpired is raised, so collect() can mark the job failed."""
    name = os.path.basename(source)
    if name.endswith((".tar.gz", ".tgz")):
        shutil.copyfile(source, partial)
    elif name.endswith(".tar"):
        # Compress in a child process so the host service does not spend CPU on it.
        with open(partial, "wb") as dst:
            subprocess.run([NICE, "-n", "19", GZIP, "-c", source],
                           stdout=dst, check=True, timeout=timeout)
    else:
        subprocess.run([NICE, "-n", "19", TAR, "-czf", partial,
                        "-C", os.path.dirname(source), name], check=True, timeout=timeout)
    os.chmod(partial, 0o600)


def run_collector(argv, timeout):
    """Run one collector. On timeout, stop the script and the commands it started."""
    child = subprocess.Popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True)
    try:
        stdout, stderr = child.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if child.pid > 0:
            try:
                os.killpg(child.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        grace_expired = False
        try:
            child.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            grace_expired = True
        # The script can exit within the grace period while a command it started ignores
        # SIGTERM and holds no pipe, so communicate() returns. Kill the group whatever it
        # returned, or the next collector could overlap with that command.
        if child.pid > 0:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if grace_expired:
            child.communicate()
        raise
    return subprocess.CompletedProcess(argv, child.returncode, stdout, stderr)


def collect(collector, artifact_id):
    partial = artifact_id + ".partial"
    failed = artifact_id + ".failed"
    created = []
    try:
        # The collector writes under DUMP_DIR (on disk), then the archive is copied to
        # ARTIFACT_DIR (in memory). Both need room.
        for directory in (ARTIFACT_DIR, DUMP_DIR):
            if free_bytes(directory) < collector.min_free:
                raise RuntimeError("not enough free space in {} for a {} archive".format(
                    directory, collector.kind))
        before = listing(collector)
        proc = run_collector(collector.argv, timeout=collector.timeout)
        source, created = find_source(collector, proc, before)
        if proc.returncode != 0:
            # A partial dump is still useful, so it is published. Keep the failure in the log.
            logger.warning("%s exited with code %s but reported %s, publishing it as %s. stderr: %s",
                           os.path.basename(collector.argv[0]), proc.returncode,
                           source, artifact_id, tail(proc.stderr))
        # The archive is no larger than its source plus a few header bytes. Check that against
        # the space left now, so a big dump cannot fill the shared /tmp before the copy fails.
        needed = file_bytes(source) + ARCHIVE_RESERVE
        if free_bytes(ARTIFACT_DIR) < needed:
            raise RuntimeError("not enough free space in {} for the {} archive ({} bytes)".format(
                ARTIFACT_DIR, collector.kind, needed))
        write_archive(source, partial, COMPRESS_TIMEOUT)
        os.replace(partial, artifact_id)
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning("%s check %s failed: %s", collector.kind, artifact_id, exc)
        try:
            os.remove(partial)
        except OSError:
            pass
        try:
            with open(failed, "w") as handle:
                handle.write(str(exc)[-300:])
        except OSError:
            pass
    finally:
        for old in created:
            try:
                os.remove(old)
            except OSError as exc:
                logger.warning("could not remove %s: %s", old, exc)
        with _lock:
            _pending.discard(artifact_id)


def status(artifact_id):
    if not valid_id(artifact_id):
        return error(ERR_INVALID, "invalid artifact id")
    with _lock:
        if artifact_id in _pending:
            return 0, STATE_PENDING
    if os.path.isfile(artifact_id):
        return 0, STATE_READY
    marker = artifact_id + ".failed"
    if os.path.isfile(marker):
        try:
            with open(marker) as handle:
                reason = handle.read(300)
        except OSError:
            reason = "unknown"
        return 0, "{}: {}".format(STATE_FAILED, reason)
    partial = artifact_id + ".partial"
    if os.path.exists(partial):
        # Left for acknowledge() or the retention cap to remove, so a status query stays read-only.
        return 0, "{}: collection was interrupted".format(STATE_FAILED)
    return 0, STATE_MISSING


def acknowledge(artifact_id):
    if not valid_id(artifact_id):
        return error(ERR_INVALID, "invalid artifact id")
    with _lock:
        if artifact_id in _pending:
            return error(ERR_PRECONDITION, "collection is still running")
    removed = False
    for path in (artifact_id, artifact_id + ".failed", artifact_id + ".partial"):
        try:
            os.remove(path)
            removed = True
        except FileNotFoundError:
            continue
        except OSError as exc:
            return error(ERR_INTERNAL, "could not delete {}: {}".format(path, exc))
    if not removed:
        return error(ERR_NOT_FOUND, "artifact not found")
    return 0, ""
