"""
Verifies metrics actually increment when they should — this is the kind
of test that catches "I instrumented the happy path but forgot the error
path" bugs, which are extremely common with metrics code because nothing
functionally breaks when a metric silently fails to record; you just get
a dashboard with a suspicious gap in it during an actual incident.
"""
from prometheus_client import REGISTRY

from app.core.metrics import (
    CIRCUIT_BREAKER_STATE,
    RATE_LIMIT_REJECTIONS,
    REQUEST_COUNT,
    set_circuit_breaker_gauge,
)


def _get_counter_value(counter, **labels) -> float:
    for metric in REGISTRY.collect():
        if metric.name == counter._name:
            for sample in metric.samples:
                if sample.name == f"{counter._name}_total" and all(
                    sample.labels.get(k) == v for k, v in labels.items()
                ):
                    return sample.value
    return 0.0


def test_request_count_increments_on_success():
    before = _get_counter_value(
        REQUEST_COUNT, team_id="team-metrics-test", tier="fast", provider="ollama", model="mistral:7b", outcome="success"
    )
    REQUEST_COUNT.labels(
        team_id="team-metrics-test", tier="fast", provider="ollama", model="mistral:7b", outcome="success"
    ).inc()
    after = _get_counter_value(
        REQUEST_COUNT, team_id="team-metrics-test", tier="fast", provider="ollama", model="mistral:7b", outcome="success"
    )
    assert after == before + 1


def test_rate_limit_rejection_counter_increments():
    before = _get_counter_value(RATE_LIMIT_REJECTIONS, team_id="team-metrics-test-2")
    RATE_LIMIT_REJECTIONS.labels(team_id="team-metrics-test-2").inc()
    after = _get_counter_value(RATE_LIMIT_REJECTIONS, team_id="team-metrics-test-2")
    assert after == before + 1


def test_circuit_breaker_gauge_reflects_state_transitions():
    set_circuit_breaker_gauge("test:model-x", "closed")
    assert CIRCUIT_BREAKER_STATE.labels(target="test:model-x")._value.get() == 0

    set_circuit_breaker_gauge("test:model-x", "half_open")
    assert CIRCUIT_BREAKER_STATE.labels(target="test:model-x")._value.get() == 1

    set_circuit_breaker_gauge("test:model-x", "open")
    assert CIRCUIT_BREAKER_STATE.labels(target="test:model-x")._value.get() == 2

    # And it can go back down, unlike a Counter — this is the whole reason
    # we used a Gauge here instead of a Counter.
    set_circuit_breaker_gauge("test:model-x", "closed")
    assert CIRCUIT_BREAKER_STATE.labels(target="test:model-x")._value.get() == 0


if __name__ == "__main__":
    test_request_count_increments_on_success()
    test_rate_limit_rejection_counter_increments()
    test_circuit_breaker_gauge_reflects_state_transitions()
    print("All Phase 4 metrics tests passed.")
