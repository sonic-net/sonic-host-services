from __future__ import absolute_import

from types import SimpleNamespace

from dldd.qualification import qualify_e2e


def test_e2e_reports_a_missing_direct_adapter_without_running_remediation():
    item = SimpleNamespace(
        rule_id=1000001,
        rule_name="DIRECT_QUALIFICATION",
        event_id=1,
        component_name="SENSOR0",
        correlation_key="1000001:1:SENSOR0:redis",
        source_id="SENSOR|0",
        source_type="redis",
    )
    bundle = SimpleNamespace(
        work_items={item.correlation_key: item},
        templates={},
        signatures={},
    )

    result = qualify_e2e(bundle, {})

    assert result.failed is True
    assert result.event_results[0]["state"] == "EXECUTION_ERROR"
    assert "no adapter is registered for source type 'redis'" in (
        result.event_results[0]["error"]
    )
    assert result.rule_results == (
        {
            "rule": "DIRECT_QUALIFICATION",
            "rule_id": 1000001,
            "component": "SENSOR0",
            "stage": "rule_logic",
            "state": "UNQUALIFIED",
            "reason": "no adapter is registered for source type 'redis'",
        },
    )
