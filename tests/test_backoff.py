from core.compliance.backoff import CoordinatedBackoff


def test_delay_grows_exponentially_with_jitter():
    backoff = CoordinatedBackoff(base_delay=2, max_delay=100, random_value=lambda: 0.5)
    assert backoff.next_delay("wq", 0) == 2
    assert backoff.next_delay("wq", 3) == 16


def test_429_is_process_global_and_success_clears_block():
    CoordinatedBackoff.clear_all()
    clock = lambda: 100.0
    first = CoordinatedBackoff(clock=clock, random_value=lambda: 0.5)
    second = CoordinatedBackoff(clock=clock, random_value=lambda: 0.5)
    first.record_429("credential-fingerprint")
    assert second.blocked_until("credential-fingerprint") == 101.0
    second.record_success("credential-fingerprint")
    assert first.blocked_until("credential-fingerprint") is None
