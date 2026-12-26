"""Public audio additions participate in Client aliases, contracts and guardrails."""

from unittest.mock import Mock

import pytest

from kinocut import Client
from kinocut.errors import MCPVideoError


@pytest.mark.parametrize(
    "method,kwargs",
    [
        ("mix_audio", {"video": "in.mp4", "tracks": [], "input_path": "other.mp4"}),
        ("duck_audio", {"video": "in.mp4", "music": "bed.wav", "music_path": "other.wav"}),
    ],
)
def test_conflicting_audio_aliases_fail_before_engine_execution(method, kwargs, monkeypatch):
    target = "kinocut.engine_audio_mix.mix_audio" if method == "mix_audio" else "kinocut.engine_audio_ops.duck_audio"
    engine = Mock()
    monkeypatch.setattr(target, engine)
    with pytest.raises(MCPVideoError) as error:
        getattr(Client(), method)(**kwargs)
    assert error.value.code == "ambiguous_parameter"
    engine.assert_not_called()
