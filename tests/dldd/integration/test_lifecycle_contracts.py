from __future__ import absolute_import

from copy import deepcopy
import json
from pathlib import Path

import pytest
import yaml

from dldd.watcher import RulesWatcher

from .conftest import integration_rule_document


pytestmark = pytest.mark.dldd_integration


def test_no_rules_source_stops_cleanly_without_fatal_status(
    integration_environment_factory,
):
    environment = integration_environment_factory(document=None)
    running = environment.running().start()

    assert running.wait_stopped() is None
    assert running.service.stop_event.is_set()
    assert running.service.activation is None
    assert running.service.orchestrator is None
    assert not environment.row("DLDD_STATUS|process_state")
    assert not Path(environment.paths.state_file).exists()


def test_present_invalid_candidate_without_fallback_stays_fatal(
    integration_environment_factory,
):
    invalid = deepcopy(integration_rule_document())
    del invalid["signatures"][0]["signature"]["metadata"]["severity"]
    environment = integration_environment_factory(document=invalid)
    with environment.running() as running:
        status = environment.wait_for_status("BROKEN|FATAL")

        assert running.service.activation is None
        assert "no candidate produced a usable rules generation" in (
            running.service.fatal_reason
        )
        assert status["reason"] == running.service.fatal_reason
        assert status["active_rules_checksum"] == ""
        diagnostics = json.loads(status["broken_rules"])
        assert len(diagnostics) == 1
        assert diagnostics[0]["rule"] == "DLDD_INTEGRATION_THRESHOLD"
        assert diagnostics[0]["state"] == "BROKEN"
        assert "severity" in diagnostics[0]["reason"]


def test_existing_active_generation_is_reused_without_rollback_metadata(
    integration_environment_factory,
):
    invalid = deepcopy(integration_rule_document())
    del invalid["signatures"][0]["signature"]["metadata"]["severity"]
    environment = integration_environment_factory(document=None)
    active = Path(environment.paths.active)
    active.parent.mkdir(parents=True, exist_ok=True)
    active_content = yaml.safe_dump(integration_rule_document(), sort_keys=False)
    active.write_text(active_content, encoding="utf-8")
    Path(environment.paths.manifest).write_text(
        json.dumps({"platform_identity": "test-platform|TEST-PRODUCT|TEST-SOFTWARE"}),
        encoding="utf-8",
    )
    inbox = Path(environment.paths.inbox)
    inbox.parent.mkdir(parents=True, exist_ok=True)
    inbox.write_text(yaml.safe_dump(invalid, sort_keys=False), encoding="utf-8")
    watcher = RulesWatcher(
        environment.paths.inbox, environment.paths.lock,
        environment.paths.watcher_state, settle_time=0, restart=lambda: None,
    )
    assert watcher.check_once() is False
    assert watcher.check_once() is True

    with environment.running() as running:
        status = environment.wait_for_status("OK")
        assert running.service.activation.source == "active"
        assert status["active_rules_source"] == "active"

        manifest = json.loads(
            Path(environment.paths.manifest).read_text(encoding="utf-8")
        )
        rejected, activated = manifest["activation_attempts"]
        assert rejected["source"] == "inbox"
        assert rejected["activation_result"] == "REJECTED"
        assert rejected["broken_rule_count"] == 1
        assert activated["activation_result"] == "ACTIVATED"
        assert active.read_text(encoding="utf-8") == active_content


def test_one_schema_error_rejects_the_whole_candidate(
    integration_environment_factory,
):
    document = integration_rule_document()
    broken = deepcopy(document["signatures"][0])
    broken_signature = broken["signature"]
    broken_signature["metadata"].update(
        name="DLDD_INTEGRATION_BROKEN",
        id=9900099,
    )
    del broken_signature["metadata"]["severity"]
    document["signatures"].append(broken)

    environment = integration_environment_factory(document=document)
    with environment.running() as running:
        status = environment.wait_for_status("BROKEN|FATAL")
        assert running.service.activation is None
        assert "file validation failed" in status["reason"]
        assert not environment.state_db.keys("FAULT_INFO|*")
