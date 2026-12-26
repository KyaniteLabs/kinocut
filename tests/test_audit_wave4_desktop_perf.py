from kinocut.audio_sync.onsets import Onset, _envelope_onsets, pocket_lock


def test_constant_noise_has_no_initial_onset():
    assert _envelope_onsets([0.003] * 100, "hat", 0.001) == []


def test_pocket_lock_rounds_half_up():
    events, _ = pocket_lock([{"time_s": 0.025}], [Onset(0.025, "hat", 1.0, 1.0)], fine_grid_step_ms=10)
    assert events[0]["time_s"] == 0.03
