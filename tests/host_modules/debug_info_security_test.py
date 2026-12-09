import importlib.util
import os
from pathlib import Path
import stat
import sys
from types import ModuleType
from unittest import mock

import pytest


@pytest.fixture
def debug_info(monkeypatch, tmp_path):
    service = ModuleType("host_modules.host_service")
    service.HostModule = object
    service.bus_name = lambda name: name
    service.method = lambda *args, **kwargs: lambda function: function
    package = ModuleType("host_modules")
    package.__path__ = []
    package.host_service = service
    utils = ModuleType("utils")
    utils.__path__ = []
    database = ModuleType("utils.sonic_db_utils")
    database.SonicDbUtils = mock.Mock()
    swss = ModuleType("swsscommon")
    swss.swsscommon = mock.Mock()
    for name, module in {
        "host_modules": package,
        "host_modules.host_service": service,
        "utils": utils,
        "utils.sonic_db_utils": database,
        "swsscommon": swss,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    path = Path(__file__).resolve().parents[2] / "host_modules" / "debug_info.py"
    spec = importlib.util.spec_from_file_location("debug_info_security", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ARTIFACT_DIR = str(tmp_path / "dump")
    return module


def test_acknowledgement_removes_only_selected_artifact(debug_info):
    root = Path(debug_info.ARTIFACT_DIR)
    root.mkdir(mode=0o700)
    artifact = root / "fixture.tar.gz"
    artifact.write_bytes(b"fixture")
    retained = root / "retained.tar.gz"
    retained.write_bytes(b"retained")
    collector = debug_info.DebugArtifactCollector.__new__(debug_info.DebugArtifactCollector)
    assert collector.ack(str(artifact)) == (0, "")
    assert not artifact.exists()
    assert retained.read_bytes() == b"retained"


@pytest.mark.parametrize("kind", ["sibling", "parent", "relative", "directory", "symlink"])
def test_acknowledgement_rejects_out_of_scope_entries(debug_info, tmp_path, kind):
    root = Path(debug_info.ARTIFACT_DIR)
    root.mkdir(mode=0o700)
    outside = tmp_path / "retained"
    outside.write_bytes(b"retained")
    sibling = tmp_path / "dump-sibling"
    sibling.mkdir()
    sibling_artifact = sibling / "fixture"
    sibling_artifact.write_bytes(b"retained")
    link = root / "link"
    link.symlink_to(outside)
    requested = {
        "sibling": str(sibling_artifact),
        "parent": str(root / ".." / "retained"),
        "relative": "../retained",
        "directory": str(root),
        "symlink": str(link),
    }[kind]
    collector = debug_info.DebugArtifactCollector.__new__(debug_info.DebugArtifactCollector)
    assert collector.ack(requested)[0] != 0
    assert outside.read_bytes() == b"retained"
    assert sibling_artifact.read_bytes() == b"retained"
    assert link.is_symlink()


def test_collection_keeps_artifact_root_private(debug_info, monkeypatch):
    root = Path(debug_info.ARTIFACT_DIR)
    root.mkdir()
    root.chmod(0o777)
    collector = debug_info.DebugArtifactCollector
    monkeypatch.setattr(collector, "_collect_host_files", mock.Mock())
    monkeypatch.setattr(collector, "_collect_teamdctl_data", mock.Mock())
    monkeypatch.setattr(collector, "_run_command", mock.Mock(return_value=(0, "", "")))
    rc, _ = collector.collect_artifacts("{}", "20261208", "", "fixture")
    assert rc == 0
    assert stat.S_IMODE(os.stat(debug_info.ARTIFACT_DIR).st_mode) == 0o700
    archive = Path(debug_info.ARTIFACT_DIR) / "fixture_20261208.tar.gz"
    assert stat.S_IMODE(archive.stat().st_mode) == 0o600


def test_collection_rejects_symlink_root_before_backend_calls(debug_info, monkeypatch, tmp_path):
    target = tmp_path / "retained"
    target.mkdir()
    Path(debug_info.ARTIFACT_DIR).symlink_to(target, target_is_directory=True)
    collector = debug_info.DebugArtifactCollector
    commands = mock.Mock(return_value=(0, "", ""))
    monkeypatch.setattr(collector, "_run_command", commands)
    monkeypatch.setattr(collector, "_collect_host_files", mock.Mock())
    monkeypatch.setattr(collector, "_collect_teamdctl_data", mock.Mock())
    rc, _ = collector.collect_artifacts("{}", "20261208", "", "fixture")
    assert rc != 0
    commands.assert_not_called()
    assert list(target.iterdir()) == []


@pytest.mark.parametrize("options", [None, [], ["one", "two"], [1], "", "fixture\0"])
def test_acknowledgement_rejects_malformed_options(debug_info, options):
    collector = debug_info.DebugArtifactCollector.__new__(debug_info.DebugArtifactCollector)
    assert collector.ack(options)[0] != 0
    assert not Path(debug_info.ARTIFACT_DIR).exists()


def test_acknowledgement_rejects_symlink_root(debug_info, tmp_path):
    target = tmp_path / "retained"
    target.mkdir()
    artifact = target / "fixture.tar.gz"
    artifact.write_bytes(b"retained")
    root = Path(debug_info.ARTIFACT_DIR)
    root.symlink_to(target, target_is_directory=True)
    collector = debug_info.DebugArtifactCollector.__new__(debug_info.DebugArtifactCollector)
    assert collector.ack(str(root / artifact.name))[0] != 0
    assert artifact.read_bytes() == b"retained"


def test_collection_rejects_existing_staging_entry(debug_info, monkeypatch, tmp_path):
    root = Path(debug_info.ARTIFACT_DIR)
    root.mkdir(mode=0o700)
    target = tmp_path / "retained"
    target.mkdir()
    (root / "fixture_20261208").symlink_to(target, target_is_directory=True)
    collector = debug_info.DebugArtifactCollector
    commands = mock.Mock()
    monkeypatch.setattr(collector, "_run_command", commands)
    monkeypatch.setattr(collector, "_collect_host_files", mock.Mock())
    monkeypatch.setattr(collector, "_collect_teamdctl_data", mock.Mock())
    rc, _ = collector.collect_artifacts("{}", "20261208", "", "fixture")
    assert rc != 0
    commands.assert_not_called()
    collector._collect_host_files.assert_not_called()
    assert list(target.iterdir()) == []


def test_persistent_artifact_storage_is_private(debug_info, monkeypatch, tmp_path):
    root = Path(debug_info.ARTIFACT_DIR)
    root.mkdir(mode=0o700)
    artifact = root / "fixture.tar.gz"
    artifact.write_bytes(b"fixture")
    artifact.chmod(0o600)
    destination = tmp_path / "persistent"
    monkeypatch.setattr(debug_info, "NONVOLATILE_ARTIFACT_DIR", str(destination))
    monkeypatch.setattr(debug_info, "NONVOLATILE_TMP_FLAG", str(tmp_path / "saved"))
    monkeypatch.setattr(debug_info, "NONVOLATILE_PARTITION", str(tmp_path))
    monkeypatch.setattr(
        debug_info.shutil, "disk_usage",
        mock.Mock(return_value=(10**9, 0, 10**9)))

    debug_info.DebugArtifactCollector._save_persistent_storage(artifact.name)

    retained = destination / artifact.name
    assert retained.read_bytes() == b"fixture"
    assert stat.S_IMODE(destination.stat().st_mode) == 0o700
    assert stat.S_IMODE(retained.stat().st_mode) == 0o600
