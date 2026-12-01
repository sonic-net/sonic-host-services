"""Stable-inbox detection for the systemd rules watcher timer."""

from __future__ import annotations

import fcntl
import os
import stat
import subprocess
import time
from typing import Callable, Optional

from .filesystem import atomic_write_json, load_json_object
from .lifecycle import ACTIVATION_MANIFEST_NAME, MAX_SOURCE_BYTES, sha256_stream
from .timestamps import floor_timestamp

RESTART_RETRY_SECONDS = 60


def _observation(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


class RulesWatcher:
    """Restart DLDD after a stable, newly accepted rule generation appears."""

    def __init__(
        self,
        inbox_path: str,
        lock_path: str,
        state_path: str,
        settle_time: int = 30,
        restart: Optional[Callable[[], None]] = None,
        clock=time.time,
    ) -> None:
        self.inbox_path = inbox_path
        self.lock_path = lock_path
        self.state_path = state_path
        self.manifest_path = os.path.join(
            os.path.dirname(lock_path), ACTIVATION_MANIFEST_NAME
        )
        self.settle_time = settle_time
        self.restart = restart or self._restart_service
        self.clock = clock

    @staticmethod
    def _restart_service() -> None:
        subprocess.run(
            ["/bin/systemctl", "--no-block", "restart", "dldd.service"],
            shell=False,
            check=True,
        )

    def check_once(self) -> bool:
        os.makedirs(os.path.dirname(self.lock_path), mode=0o755, exist_ok=True)
        with open(self.lock_path, "a+", encoding="utf-8") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            request = self._prepare_restart()
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
            if request is None:
                return False
            checksum, requested_at = request
            try:
                self.restart()
            except Exception as error:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
                state = load_json_object(self.state_path)
                if (
                    state.get("last_restart_checksum") == checksum
                    and state.get("last_restart_requested_at") == requested_at
                ):
                    state.pop("last_restart_checksum")
                    state["last_restart_error"] = str(error)
                    atomic_write_json(self.state_path, state)
                raise
        return True

    def _prepare_restart(self) -> Optional[tuple[str, int]]:
        try:
            info = os.stat(self.inbox_path, follow_symlinks=False)
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
            return None
        now = self.clock()
        state = load_json_object(self.state_path)
        observation = _observation(info)
        if info.st_size > MAX_SOURCE_BYTES:
            state.update(
                observation=observation,
                first_seen=now,
                last_restart_error=(
                    "rules source exceeds {} bytes".format(MAX_SOURCE_BYTES)
                ),
            )
            atomic_write_json(self.state_path, state)
            return None
        first_seen = state.get("first_seen")
        if (
            observation != state.get("observation")
            or not isinstance(first_seen, (int, float))
            or not first_seen <= now
        ):
            state.update(observation=observation, first_seen=now)
            atomic_write_json(self.state_path, state)
            return None
        if now - first_seen < self.settle_time:
            return None

        try:
            descriptor = os.open(
                self.inbox_path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
            )
            with os.fdopen(descriptor, "rb") as stream:
                if observation != _observation(os.fstat(stream.fileno())):
                    return None
                checksum = sha256_stream(stream)
                if (
                    observation != _observation(os.fstat(stream.fileno()))
                    or observation != _observation(
                        os.stat(self.inbox_path, follow_symlinks=False)
                    )
                    or stream.tell() != info.st_size
                ):
                    return None
        except (OSError, RuntimeError) as error:
            state.pop("observation", None)
            state["last_restart_error"] = str(error)
            atomic_write_json(self.state_path, state)
            return None

        manifest = load_json_object(self.manifest_path)
        if checksum == manifest.get("last_attempted_inbox_checksum"):
            return None
        requested_at = state.get("last_restart_requested_at")
        if (
            checksum == state.get("last_restart_checksum")
            and isinstance(requested_at, (int, float))
            and 0 <= now - requested_at < RESTART_RETRY_SECONDS
        ):
            return None

        requested_at = floor_timestamp(now)
        state.pop("last_restart_error", None)
        state.update(
            last_restart_checksum=checksum,
            last_restart_requested_at=requested_at,
        )
        atomic_write_json(self.state_path, state)
        return checksum, requested_at
