"""
Tests the circuit breaker state machine in isolation: closed -> open on
threshold failures, open blocks requests during cooldown, half-open after
cooldown allows exactly one trial, and that trial's outcome determines
whether it closes or re-opens.
"""
import time

from app.core.circuit_breaker import CircuitBreaker, CircuitBreakerRegistry, CircuitState


def test_starts_closed_and_allows_requests():
    cb = CircuitBreaker(name="test", failure_threshold=3, reset_timeout_seconds=1.0)
    assert cb.state == CircuitState.closed
    assert cb.allow_request() is True


def test_opens_after_threshold_consecutive_failures():
    cb = CircuitBreaker(name="test", failure_threshold=3, reset_timeout_seconds=1.0)
    cb.record_failure()
    assert cb.state == CircuitState.closed  # 1 failure, threshold is 3
    cb.record_failure()
    assert cb.state == CircuitState.closed  # 2 failures
    cb.record_failure()
    assert cb.state == CircuitState.open    # 3rd failure trips it


def test_open_circuit_blocks_requests_until_cooldown():
    cb = CircuitBreaker(name="test", failure_threshold=1, reset_timeout_seconds=0.3)
    cb.record_failure()  # trips immediately, threshold=1
    assert cb.state == CircuitState.open
    assert cb.allow_request() is False, "should block while cooldown hasn't elapsed"

    time.sleep(0.35)  # wait past reset_timeout_seconds

    assert cb.allow_request() is True, "should allow a trial request after cooldown"
    assert cb.state == CircuitState.half_open


def test_successful_trial_closes_circuit():
    cb = CircuitBreaker(name="test", failure_threshold=1, reset_timeout_seconds=0.1)
    cb.record_failure()
    time.sleep(0.15)
    cb.allow_request()  # transitions to half_open
    assert cb.state == CircuitState.half_open

    cb.record_success()
    assert cb.state == CircuitState.closed
    assert cb.consecutive_failures == 0


def test_failed_trial_reopens_circuit():
    cb = CircuitBreaker(name="test", failure_threshold=1, reset_timeout_seconds=0.1)
    cb.record_failure()
    time.sleep(0.15)
    cb.allow_request()  # transitions to half_open
    assert cb.state == CircuitState.half_open

    cb.record_failure()  # trial failed
    assert cb.state == CircuitState.open, "a failed trial should re-open, not stay half-open"
    assert cb.allow_request() is False, "should immediately block again after failed trial"


def test_registry_creates_independent_breakers_per_target():
    registry = CircuitBreakerRegistry(failure_threshold=1, reset_timeout_seconds=10.0)

    breaker_a = registry.get("ollama", "mistral:7b")
    breaker_b = registry.get("ollama", "llama3.1:8b")

    breaker_a.record_failure()  # trips breaker_a only
    assert breaker_a.state == CircuitState.open
    assert breaker_b.state == CircuitState.closed, "a different model's breaker should be unaffected"

    # Getting the same target again returns the SAME breaker instance.
    assert registry.get("ollama", "mistral:7b") is breaker_a


if __name__ == "__main__":
    test_starts_closed_and_allows_requests()
    test_opens_after_threshold_consecutive_failures()
    test_open_circuit_blocks_requests_until_cooldown()
    test_successful_trial_closes_circuit()
    test_failed_trial_reopens_circuit()
    test_registry_creates_independent_breakers_per_target()
    print("All Phase 3 circuit breaker tests passed.")
