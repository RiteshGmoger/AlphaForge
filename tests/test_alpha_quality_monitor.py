from evolution.alpha_quality_monitor import (
    AlphaHealthStatus,
    AlphaPerformanceRecord,
    AlphaQualityMonitor,
)


def _load(monitor, alpha_id, sharpes):
    monitor.alpha_history[alpha_id] = [
        AlphaPerformanceRecord(float(index), sharpe, 1.0, 0.1)
        for index, sharpe in enumerate(sharpes)
    ]


def test_existing_behavior_remains_compatible():
    monitor = AlphaQualityMonitor()
    _load(monitor, 'healthy', [1.0] * 15)
    _load(monitor, 'decay', [2.0] * 5 + [1.0] * 10)
    assert monitor.detect_degradation('healthy') is False
    assert monitor.detect_degradation('decay') is True
    assert monitor.get_alpha_health_score('missing') == 1.0
    assert monitor.get_alpha_statistics('healthy')['num_records'] == 15
    monitor.remove_alpha('healthy')
    assert 'healthy' not in monitor.get_all_alpha_ids()


def test_healthy_and_degrading_statuses_reuse_existing_detector():
    monitor = AlphaQualityMonitor()
    _load(monitor, 'healthy', [1.0] * 15)
    _load(monitor, 'decay', [2.0] * 5 + [1.0] * 10)
    healthy = monitor.get_alpha_health_status('healthy')
    decay = monitor.get_alpha_health_status('decay')
    assert healthy.status == 'healthy'
    assert healthy.is_degrading is False
    assert healthy.sufficient_history is True
    assert decay.status == 'degrading'
    assert decay.is_degrading is True
    assert '80%' in decay.reasoning


def test_untracked_and_insufficient_data_are_explicit():
    monitor = AlphaQualityMonitor()
    missing = monitor.get_alpha_health_status('missing')
    assert missing == AlphaHealthStatus(
        alpha_id='missing', status='untracked', is_degrading=None,
        health_score=None, num_records=0, sufficient_history=False,
        reasoning='No live performance records are available for this alpha.'
    )
    _load(monitor, 'new', [1.0] * 10)
    new = monitor.get_alpha_health_status('new')
    assert new.status == 'insufficient_data'
    assert new.is_degrading is None
    assert new.health_score == 1.0
    assert new.num_records == 10


def test_status_output_shape_and_all_statuses_are_downstream_safe():
    monitor = AlphaQualityMonitor()
    _load(monitor, 'zeta', [1.0] * 11)
    _load(monitor, 'alpha', [1.0] * 11)
    statuses = monitor.get_all_alpha_health_statuses()
    assert list(statuses) == ['alpha', 'zeta']
    payload = statuses['alpha'].to_dict()
    assert set(payload) == {
        'alpha_id', 'status', 'is_degrading', 'health_score', 'num_records',
        'sufficient_history', 'reasoning', 'first_seen', 'last_seen'
    }
