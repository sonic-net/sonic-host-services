"""Tests for host_modules/diag_collect.py."""

import gzip
import json
import os
import shutil
import sys
import tarfile
import tempfile
import unittest

if sys.version_info >= (3, 3):
    from unittest import mock
else:
    import mock

test_path = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(test_path))

from host_modules import diag_collect as dc  # noqa: E402

HOST = "switch1"
REQUEST = '{"component": "chassis"}'
TECHSUPPORT = "techsupport"
NPU = "npu_techsupport"
UDUMP = "udump"

DEFAULT_OUTPUTS = {
    TECHSUPPORT: ("sonic_dump_x_1.tar.gz", b"techsupport-bytes"),
    NPU: ("sonic_npu_dump_x_1.tar", b"npu-tar-bytes"),
    UDUMP: ("udump_full_1.dump", b"udump-bytes"),
}


def collector(kind):
    return next(c for c in dc.COLLECTORS if c.kind == kind)


class DiagCollectTestBase(unittest.TestCase):

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.artifact_dir = os.path.join(self.root, "dump")
        self.dump_dir = os.path.join(self.root, "var_dump")
        os.makedirs(self.artifact_dir)
        os.makedirs(self.dump_dir)
        self.calls = []
        for patch in (
            mock.patch.object(dc, "ARTIFACT_DIR", self.artifact_dir),
            mock.patch.object(dc, "DUMP_DIR", self.dump_dir),
            mock.patch.object(dc, "MIN_FREE_BYTES", 0),
            mock.patch.object(dc, "free_bytes", lambda path=None: 1 << 60),
            mock.patch.object(dc, "is_available", lambda c: True),
            mock.patch.object(dc, "is_multi_asic", lambda: False),
            mock.patch.object(dc, "_job", {}),
            mock.patch.object(dc, "_pending", set()),
            mock.patch.object(dc, "_artifact_dir", None),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(shutil.rmtree, self.root, True)

    def artifact_id(self, kind=TECHSUPPORT, stamp="20260101_000000000000"):
        return os.path.join(self.artifact_dir, "switch1_{}{}".format(stamp, collector(kind).suffix))

    def fake_run(self, outputs=None, returncode=0, stderr=b""):
        spec = dict(DEFAULT_OUTPUTS)
        spec.update(outputs or {})

        def run(argv, **kwargs):
            found = next(c for c in dc.COLLECTORS if c.argv == argv)
            self.calls.append(found.kind)
            entry = spec[found.kind]
            stdout = b""
            if entry is not None:
                name, content = entry
                path = os.path.join(self.dump_dir, name)
                with open(path, "wb") as handle:
                    handle.write(content)
                if found.kind == UDUMP:
                    stdout = "Created udump {}\n".format(path).encode()
                else:
                    stdout = "{}\n".format(path).encode()
            return mock.Mock(returncode=returncode, stdout=stdout, stderr=stderr)
        return run

    def collect(self, kind, run=None):
        artifact_id = self.artifact_id(kind)
        dc._pending.add(artifact_id)
        with mock.patch.object(dc, "run_collector", run or self.fake_run()):
            dc.collect(collector(kind), artifact_id)
        return artifact_id


class TestCollectors(unittest.TestCase):

    def test_the_three_collectors(self):
        self.assertEqual(
            [(c.kind, c.argv, c.timeout) for c in dc.COLLECTORS],
            [
                (TECHSUPPORT, ["/usr/local/bin/generate_dump", "-t", "5"], 20 * 60),
                (NPU, ["/usr/bin/generate_npu_dump", "-P", "-t", "5"], 20 * 60),
                (UDUMP, ["/usr/bin/udump", "-t", "full", "--force"], 20 * 60),
            ])


class TestStart(DiagCollectTestBase):

    def test_returns_one_artifact_per_collector(self):
        with mock.patch.object(dc.threading, "Thread") as thread:
            rc, reply = dc.start(REQUEST, HOST)
        self.assertEqual(rc, 0)
        job = json.loads(reply)
        self.assertEqual([a["kind"] for a in job["artifacts"]], [TECHSUPPORT, NPU, UDUMP])
        for artifact in job["artifacts"]:
            self.assertTrue(dc.id_regex().fullmatch(artifact["id"]))
        self.assertEqual(os.stat(self.artifact_dir).st_mode & 0o777, 0o700)
        thread.return_value.start.assert_called_once_with()

        with mock.patch.object(dc.threading, "Thread") as again:
            rc, same = dc.start(REQUEST, HOST)
        self.assertEqual((rc, same), (0, reply))
        self.assertEqual(again.call_count, 0)

    def test_failure_to_start_the_worker_gives_the_job_back(self):
        with mock.patch.object(dc.threading, "Thread") as thread:
            thread.return_value.start.side_effect = RuntimeError("can't start new thread")
            rc, msg = dc.start(REQUEST, HOST)
        self.assertEqual(rc, 1)
        self.assertTrue(msg.startswith("INTERNAL"))
        self.assertEqual(dc._pending, set())
        self.assertEqual(dc._job, {})

        with mock.patch.object(dc.threading, "Thread"):
            rc, reply = dc.start(REQUEST, HOST)
        self.assertEqual(rc, 0)
        self.assertEqual(len(json.loads(reply)["artifacts"]), 3)

    def test_unknown_component_is_refused_and_nothing_starts(self):
        with mock.patch.object(dc.threading, "Thread") as thread:
            rc, msg = dc.start('{"component": "fan"}', HOST)
        self.assertEqual(rc, 1)
        self.assertTrue(msg.startswith("INVALID_ARGUMENT"))
        self.assertEqual(thread.call_count, 0)
        self.assertEqual(dc._pending, set())

    def test_missing_collector_is_left_out(self):
        with mock.patch.object(dc, "is_available", lambda c: c.kind == TECHSUPPORT), \
                mock.patch.object(dc.threading, "Thread"):
            rc, reply = dc.start(REQUEST, HOST)
        self.assertEqual(rc, 0)
        self.assertEqual([a["kind"] for a in json.loads(reply)["artifacts"]], [TECHSUPPORT])

    def test_udump_is_left_out_on_multi_asic(self):
        with mock.patch.object(dc, "is_multi_asic", lambda: True), \
                mock.patch.object(dc.threading, "Thread"):
            rc, reply = dc.start(REQUEST, HOST)
        self.assertEqual(rc, 0)
        self.assertEqual([a["kind"] for a in json.loads(reply)["artifacts"]], [TECHSUPPORT, NPU])

    def test_symlink_dump_dir_is_refused(self):
        os.rmdir(self.artifact_dir)
        outside = os.path.join(self.root, "outside")
        os.mkdir(outside)
        os.symlink(outside, self.artifact_dir)
        rc, msg = dc.start(REQUEST, HOST)
        self.assertEqual(rc, 1)
        self.assertTrue(msg.startswith("INTERNAL"))
        self.assertFalse(dc.valid_id(self.artifact_id()))
        self.assertEqual(os.listdir(outside), [])
        self.assertTrue(os.path.islink(self.artifact_dir))

    def test_no_collector_and_no_space(self):
        with mock.patch.object(dc, "is_available", lambda c: False):
            rc, msg = dc.start(REQUEST, HOST)
        self.assertEqual(rc, 1)
        self.assertTrue(msg.startswith("INTERNAL"))

        with mock.patch.object(dc, "MIN_FREE_BYTES", 1 << 62):
            rc, msg = dc.start(REQUEST, HOST)
        self.assertTrue(msg.startswith("RESOURCE_EXHAUSTED"))


class TestRetention(DiagCollectTestBase):

    STAMPS = ["20260101_000000000001", "20260101_000000000002", "20260101_000000000003"]

    def make_job(self, stamp, extra=()):
        names = ["switch1_{}{}".format(stamp, c.suffix) for c in dc.COLLECTORS]
        for name in list(names) + list(extra):
            with open(os.path.join(self.artifact_dir, name), "wb") as handle:
                handle.write(b"x")
        return names

    def start(self):
        with mock.patch.object(dc.threading, "Thread"):
            rc, reply = dc.start(REQUEST, HOST)
        self.assertEqual(rc, 0)
        return reply

    def test_job_key_groups_all_kinds_of_one_job(self):
        keys = {dc.job_key("switch1_{}{}{}".format(self.STAMPS[0], c.suffix, ext))
                for c in dc.COLLECTORS for ext in ("", ".partial", ".failed")}
        self.assertEqual(keys, {"switch1_" + self.STAMPS[0]})
        self.assertIsNone(dc.job_key("notes.txt"))

    def test_the_fourth_check_removes_the_oldest_job(self):
        oldest = self.make_job(self.STAMPS[0], extra=["switch1_{}_udump.tar.gz.failed".format(self.STAMPS[0])])
        second = self.make_job(self.STAMPS[1])
        third = self.make_job(self.STAMPS[2])
        self.start()
        self.assertEqual(sorted(os.listdir(self.artifact_dir)), sorted(second + third))
        for name in oldest:
            self.assertFalse(os.path.exists(os.path.join(self.artifact_dir, name)))

    def test_nothing_is_removed_below_the_limit(self):
        kept = self.make_job(self.STAMPS[0]) + self.make_job(self.STAMPS[1])
        self.start()
        self.assertEqual(sorted(os.listdir(self.artifact_dir)), sorted(kept))

    def test_other_files_are_left_alone(self):
        for stamp in self.STAMPS:
            self.make_job(stamp)
        for name in ("notes.txt", "switch1_other.tar.gz"):
            with open(os.path.join(self.artifact_dir, name), "wb") as handle:
                handle.write(b"x")
        self.start()
        self.assertIn("notes.txt", os.listdir(self.artifact_dir))
        self.assertIn("switch1_other.tar.gz", os.listdir(self.artifact_dir))

    def test_a_check_that_returns_the_running_job_removes_nothing(self):
        reply = self.start()
        kept = []
        for stamp in self.STAMPS:
            kept += self.make_job(stamp)
        with mock.patch.object(dc.threading, "Thread"):
            rc, same = dc.start(REQUEST, HOST)
        self.assertEqual((rc, same), (0, reply))
        self.assertEqual(sorted(os.listdir(self.artifact_dir)), sorted(kept))

    def full_directory(self):
        """Three jobs, so the next Check that starts would remove the oldest one."""
        kept = []
        for stamp in self.STAMPS:
            kept += self.make_job(stamp)
        return sorted(kept)

    def test_a_refused_check_keeps_the_oldest_job(self):
        kept = self.full_directory()
        refusals = (
            ("invalid request", "not json", None, "INVALID_ARGUMENT"),
            ("unknown component", '{"component": "fan"}', None, "INVALID_ARGUMENT"),
            ("no collector installed", REQUEST, ("is_available", lambda c: False), "INTERNAL"),
            ("not enough free space", REQUEST, ("free_bytes", lambda path=None: 0), "RESOURCE_EXHAUSTED"),
        )
        for label, request, patch, expected in refusals:
            with self.subTest(label), mock.patch.object(dc, "MIN_FREE_BYTES", 1 << 62 if patch and patch[0] == "free_bytes" else 0), \
                    mock.patch.object(dc.threading, "Thread") as thread:
                if patch:
                    with mock.patch.object(dc, patch[0], patch[1]):
                        rc, msg = dc.start(request, HOST)
                else:
                    rc, msg = dc.start(request, HOST)
            self.assertEqual(rc, 1)
            self.assertTrue(msg.startswith(expected), msg)
            self.assertEqual(thread.call_count, 0)
            self.assertEqual(sorted(os.listdir(self.artifact_dir)), kept)
            self.assertEqual(dc._pending, set())

    def test_a_failed_worker_start_keeps_the_oldest_job(self):
        kept = self.full_directory()
        with mock.patch.object(dc.threading, "Thread") as thread:
            thread.return_value.start.side_effect = RuntimeError("can't start new thread")
            rc, msg = dc.start(REQUEST, HOST)
        self.assertEqual(rc, 1)
        self.assertTrue(msg.startswith("INTERNAL"), msg)
        self.assertEqual(sorted(os.listdir(self.artifact_dir)), kept)
        self.assertEqual((dc._pending, dc._job), (set(), {}))

        # The next Check starts, and only now does the oldest job go.
        self.start()
        remaining = sorted(os.listdir(self.artifact_dir))
        self.assertEqual(remaining, sorted(n for n in kept if self.STAMPS[0] not in n))


class TestReadOnlyQueries(DiagCollectTestBase):

    def test_status_does_not_create_or_chmod_the_directory(self):
        os.chmod(self.artifact_dir, 0o755)
        rc, state = dc.status(self.artifact_id())
        self.assertEqual((rc, state), (0, "MISSING"))
        self.assertEqual(os.stat(self.artifact_dir).st_mode & 0o777, 0o755)

    def test_status_on_a_missing_directory_creates_nothing(self):
        os.rmdir(self.artifact_dir)
        rc, msg = dc.status(self.artifact_id())
        self.assertEqual(rc, 1)
        self.assertTrue(msg.startswith("INVALID_ARGUMENT"))
        self.assertFalse(os.path.exists(self.artifact_dir))

    def test_status_finds_an_archive_before_the_identity_is_saved(self):
        with open(self.artifact_id(), "wb") as handle:
            handle.write(b"x")
        self.assertIsNone(dc._artifact_dir)
        self.assertEqual(dc.status(self.artifact_id()), (0, "READY"))

    def test_a_replaced_directory_is_still_refused_after_a_query(self):
        dc.status(self.artifact_id())
        os.rename(self.artifact_dir, self.artifact_dir + "_old")
        os.mkdir(self.artifact_dir)
        rc, msg = dc.status(self.artifact_id())
        self.assertEqual(rc, 1)
        self.assertTrue(msg.startswith("INVALID_ARGUMENT"))


class TestInterruptedJob(DiagCollectTestBase):

    def test_status_does_not_delete_the_partial_file(self):
        partial = self.artifact_id() + ".partial"
        with open(partial, "wb") as handle:
            handle.write(b"half")
        self.assertEqual(dc.status(self.artifact_id())[1], "FAILED: collection was interrupted")
        self.assertEqual(dc.status(self.artifact_id())[1], "FAILED: collection was interrupted")
        self.assertTrue(os.path.exists(partial))

    def test_acknowledge_removes_the_partial_file(self):
        partial = self.artifact_id() + ".partial"
        with open(partial, "wb") as handle:
            handle.write(b"half")
        self.assertEqual(dc.acknowledge(self.artifact_id()), (0, ""))
        self.assertFalse(os.path.exists(partial))


class TestCollect(DiagCollectTestBase):

    def test_techsupport_is_copied_and_udump_is_wrapped(self):
        tech = self.collect(TECHSUPPORT)
        self.assertEqual(os.stat(tech).st_mode & 0o777, 0o600)
        with open(tech, "rb") as handle:
            self.assertEqual(handle.read(), b"techsupport-bytes")
        self.assertEqual(os.listdir(self.dump_dir), [])

        udump = self.collect(UDUMP)
        with tarfile.open(udump, "r:gz") as tar:
            self.assertEqual(tar.getnames(), ["udump_full_1.dump"])
            self.assertEqual(tar.extractfile("udump_full_1.dump").read(), b"udump-bytes")

    def test_npu_tar_is_gzip_compressed(self):
        artifact = self.collect(NPU)
        with gzip.open(artifact, "rb") as handle:
            self.assertEqual(handle.read(), b"npu-tar-bytes")

    def test_failed_copy_removes_the_source(self):
        artifact_id = self.artifact_id()
        dc._pending.add(artifact_id)
        with mock.patch.object(dc, "run_collector", self.fake_run()), \
                mock.patch.object(dc, "write_archive", side_effect=OSError("disk full")):
            dc.collect(collector(TECHSUPPORT), artifact_id)
        self.assertEqual(os.listdir(self.dump_dir), [])
        self.assertFalse(os.path.exists(artifact_id))
        self.assertTrue(dc.status(artifact_id)[1].startswith("FAILED"))

    def test_udump_outside_dump_dir_is_refused(self):
        outside = os.path.join(self.root, "secret")
        with open(outside, "wb") as handle:
            handle.write(b"secret")

        def run(argv, **kwargs):
            return mock.Mock(returncode=0, stdout="Created udump {}\n".format(outside).encode(), stderr=b"")

        artifact_id = self.collect(UDUMP, run)
        self.assertFalse(os.path.exists(artifact_id))
        self.assertIn("outside the dump directory", dc.status(artifact_id)[1])
        self.assertTrue(os.path.exists(outside))

    def test_one_failure_does_not_stop_the_rest(self):
        items = [(c, self.artifact_id(c.kind)) for c in dc.COLLECTORS]
        dc._pending.update(i for _, i in items)
        with mock.patch.object(dc, "run_collector", self.fake_run({NPU: None})):
            dc.run_job(items)
        self.assertEqual(self.calls, [TECHSUPPORT, NPU, UDUMP])
        self.assertEqual(dc.status(self.artifact_id(TECHSUPPORT))[1], "READY")
        self.assertTrue(dc.status(self.artifact_id(NPU))[1].startswith("FAILED"))
        with gzip.open(self.artifact_id(UDUMP), "rb") as handle:
            self.assertTrue(handle.read())

    def test_timeout_marks_failure(self):
        artifact_id = self.artifact_id(UDUMP)
        dc._pending.add(artifact_id)
        with mock.patch.object(dc, "run_collector", side_effect=dc.subprocess.TimeoutExpired("udump", 1)):
            dc.collect(collector(UDUMP), artifact_id)
        self.assertTrue(dc.status(artifact_id)[1].startswith("FAILED"))
        self.assertNotIn(artifact_id, dc._pending)

    def test_compression_timeout_marks_failure(self):
        artifact_id = self.artifact_id(NPU)
        dc._pending.add(artifact_id)
        with mock.patch.object(dc, "run_collector", self.fake_run()), \
                mock.patch.object(dc.subprocess, "run",
                                  side_effect=dc.subprocess.TimeoutExpired("gzip", 1)):
            dc.collect(collector(NPU), artifact_id)
        self.assertTrue(dc.status(artifact_id)[1].startswith("FAILED"))
        self.assertNotIn(artifact_id, dc._pending)
        self.assertFalse(os.path.exists(artifact_id + ".partial"))
        self.assertEqual(os.listdir(self.dump_dir), [])

    def test_compression_uses_its_own_shorter_timeout(self):
        self.assertLess(dc.COMPRESS_TIMEOUT, min(c.timeout for c in dc.COLLECTORS))
        with mock.patch.object(dc, "write_archive", wraps=dc.write_archive) as write:
            self.collect(NPU)
        self.assertEqual(write.call_args[0][2], dc.COMPRESS_TIMEOUT)

    def test_compressors_run_by_full_path_with_the_given_timeout(self):
        tar_source = os.path.join(self.root, "npu_dump.tar")
        plain_source = os.path.join(self.root, "udump_full_1.dump")
        for path in (tar_source, plain_source):
            with open(path, "wb") as handle:
                handle.write(b"x")
        partial = os.path.join(self.root, "out.partial")
        with mock.patch.object(dc.subprocess, "run") as run, \
                mock.patch.object(dc.os, "chmod"):
            dc.write_archive(tar_source, partial, 1200)
            dc.write_archive(plain_source, partial, 1200)
        gzip_call, tar_call = run.call_args_list
        self.assertEqual(gzip_call[0][0][:4], ["/usr/bin/nice", "-n", "19", "/bin/gzip"])
        self.assertEqual(tar_call[0][0][:4], ["/usr/bin/nice", "-n", "19", "/bin/tar"])
        self.assertEqual(gzip_call[1]["timeout"], 1200)
        self.assertEqual(tar_call[1]["timeout"], 1200)

    def test_timeout_kills_the_group_even_when_the_child_exits_in_the_grace_period(self):
        child = mock.Mock()
        child.pid = 4242
        child.communicate.side_effect = [dc.subprocess.TimeoutExpired("udump", 1), (b"", b"")]
        with mock.patch.object(dc.subprocess, "Popen", return_value=child), \
                mock.patch.object(dc.os, "killpg") as killpg:
            with self.assertRaises(dc.subprocess.TimeoutExpired):
                dc.run_collector(["/usr/bin/udump", "-t", "full", "--force"], 1)
        # A command the script started may still be running after the script itself exited.
        self.assertEqual(killpg.call_args_list, [
            mock.call(4242, dc.signal.SIGTERM),
            mock.call(4242, dc.signal.SIGKILL),
        ])
        self.assertEqual(child.communicate.call_count, 2)

    def test_timeout_kills_the_process_group_after_the_grace_period(self):
        child = mock.Mock()
        child.pid = 4242
        child.communicate.side_effect = [
            dc.subprocess.TimeoutExpired("udump", 1),
            dc.subprocess.TimeoutExpired("udump", 10),
            (b"", b""),
        ]
        with mock.patch.object(dc.subprocess, "Popen", return_value=child), \
                mock.patch.object(dc.os, "killpg") as killpg:
            with self.assertRaises(dc.subprocess.TimeoutExpired):
                dc.run_collector(["/usr/bin/udump", "-t", "full", "--force"], 1)
        self.assertEqual(killpg.call_args_list, [
            mock.call(4242, dc.signal.SIGTERM),
            mock.call(4242, dc.signal.SIGKILL),
        ])

    def test_both_directories_need_free_space_before_the_collector_runs(self):
        for kind in (TECHSUPPORT, UDUMP):
            need = collector(kind).min_free
            artifact_id = self.artifact_id(kind)
            for short in (self.artifact_dir, self.dump_dir):
                with self.subTest(kind=kind, short=short):
                    def free(path=None, short=short, need=need):
                        return need - 1 if path == short else 1 << 60
                    dc._pending.add(artifact_id)
                    with mock.patch.object(dc, "free_bytes", free), \
                            mock.patch.object(dc, "run_collector") as run:
                        dc.collect(collector(kind), artifact_id)
                    self.assertEqual(run.call_count, 0)
                    state = dc.status(artifact_id)[1]
                    self.assertTrue(
                        state.startswith("FAILED: not enough free space in {} ".format(short)), state)
                    self.assertNotIn(artifact_id, dc._pending)
            # Exactly the minimum is enough.
            with self.subTest(kind=kind, exactly=need):
                os.remove(artifact_id + ".failed")
                dc._pending.add(artifact_id)
                with mock.patch.object(dc, "free_bytes", lambda path=None, need=need: need), \
                        mock.patch.object(dc, "run_collector", self.fake_run()):
                    dc.collect(collector(kind), artifact_id)
                self.assertEqual(dc.status(artifact_id), (0, "READY"))

    def test_an_archive_that_would_not_fit_is_not_copied(self):
        size = len(DEFAULT_OUTPUTS[TECHSUPPORT][1])
        needed = size + dc.ARCHIVE_RESERVE
        artifact_id = self.artifact_id()

        def free_after_the_collector(amount):
            # Plenty of space for the collector, then `amount` once it has produced its file.
            return lambda path=None: amount if self.calls else 1 << 60

        dc._pending.add(artifact_id)
        with mock.patch.object(dc, "free_bytes", free_after_the_collector(needed - 1)), \
                mock.patch.object(dc, "run_collector", self.fake_run()), \
                mock.patch.object(dc, "write_archive") as write:
            dc.collect(collector(TECHSUPPORT), artifact_id)
        self.assertEqual(write.call_count, 0)
        self.assertEqual(
            dc.status(artifact_id),
            (0, "FAILED: not enough free space in {} for the techsupport archive ({} bytes)".format(
                self.artifact_dir, needed)))
        self.assertNotIn(artifact_id, dc._pending)
        # The collector's file is removed, and nothing partial is left behind.
        self.assertEqual(os.listdir(self.dump_dir), [])
        self.assertFalse(os.path.exists(artifact_id))
        self.assertFalse(os.path.exists(artifact_id + ".partial"))

        # With exactly enough space the archive is copied.
        os.remove(artifact_id + ".failed")
        del self.calls[:]
        dc._pending.add(artifact_id)
        with mock.patch.object(dc, "free_bytes", free_after_the_collector(needed)), \
                mock.patch.object(dc, "run_collector", self.fake_run()):
            dc.collect(collector(TECHSUPPORT), artifact_id)
        self.assertEqual(dc.status(artifact_id), (0, "READY"))
        with open(artifact_id, "rb") as handle:
            self.assertEqual(handle.read(), DEFAULT_OUTPUTS[TECHSUPPORT][1])

    def test_a_nonzero_exit_with_an_archive_is_published_with_a_warning(self):
        source = os.path.join(self.dump_dir, DEFAULT_OUTPUTS[TECHSUPPORT][0])
        with mock.patch.object(dc.logger, "warning") as warning:
            artifact_id = self.collect(TECHSUPPORT, self.fake_run(returncode=3, stderr=b"disk is slow"))
        self.assertEqual(dc.status(artifact_id), (0, "READY"))
        self.assertEqual(warning.call_count, 1)
        self.assertEqual(warning.call_args[0][1:], ("generate_dump", 3, source, artifact_id, "disk is slow"))


class TestStatusAndAcknowledge(DiagCollectTestBase):

    def test_states_and_delete(self):
        artifact_id = self.artifact_id()
        self.assertEqual(dc.status(artifact_id), (0, "MISSING"))
        rc, msg = dc.status("/etc/passwd")
        self.assertEqual(rc, 1)
        self.assertTrue(msg.startswith("INVALID_ARGUMENT"))

        dc._pending.add(artifact_id)
        self.assertEqual(dc.status(artifact_id), (0, "PENDING"))
        rc, msg = dc.acknowledge(artifact_id)
        self.assertEqual(rc, 1)
        self.assertTrue(msg.startswith("FAILED_PRECONDITION"))
        dc._pending.clear()

        with open(artifact_id + ".failed", "w") as handle:
            handle.write("boom")
        self.assertEqual(dc.status(artifact_id), (0, "FAILED: boom"))
        self.assertEqual(dc.acknowledge(artifact_id), (0, ""))
        self.assertEqual(dc.status(artifact_id), (0, "MISSING"))

        with open(artifact_id, "w") as handle:
            handle.write("x")
        self.assertEqual(dc.status(artifact_id), (0, "READY"))
        self.assertEqual(dc.acknowledge(artifact_id), (0, ""))
        self.assertFalse(os.path.exists(artifact_id))


if __name__ == "__main__":
    unittest.main()
