"""Public numeric validation must not bypass a supplied invalid plan."""

from copy import deepcopy
import os
import warnings

import pytest

from kinocut import Client
from kinocut_sound._errors import SoundContractError
from kinocut_sound.public.adapters import _minimal_plan, invoke_sound_operation
from kinocut_sound.public.mix_request import load_mix_request
from kinocut_sound.public.master_request import load_master_request
from tests.test_sound_public_mix import mix_project  # noqa: F401
from tests.sound_numeric_cases import SHA


@pytest.mark.parametrize("value", [{}, False])
def test_explicit_invalid_plan_cannot_select_demo(value):
    with pytest.raises(ValueError):
        Client().sound_plan_validate(value)


def test_valid_typed_and_raw_plan_keep_public_hash():
    plan = _minimal_plan()
    assert Client().sound_plan_validate(plan) == Client().sound_plan_validate(plan.model_dump(mode="json"))
    assert (
        invoke_sound_operation("sound-plan-validate", plan_json=plan.model_dump(mode="json"))["plan_hash"]
        == plan.canonical_id()
    )
    assert Client().sound_plan_validate() == Client().sound_plan_validate(None)


def test_plan_aliases_are_not_silently_ignored():
    plan = _minimal_plan().model_dump(mode="json")
    with pytest.raises(ValueError):
        invoke_sound_operation("sound-plan-validate", plan=plan, plan_json=plan)
    with pytest.raises(ValueError):
        invoke_sound_operation("sound-plan-validate", unrelated=True)


def test_typed_voice_plan_cannot_bypass_numeric_validation(monkeypatch):
    from kinocut_sound.public import adapters

    plan = _minimal_plan()
    cue = plan.timeline.cues[0].model_copy(update={"duration_seconds": True})
    plan = plan.model_copy(update={"timeline": plan.timeline.model_copy(update={"cues": (cue,)})})
    monkeypatch.setattr(adapters, "BatchPlanner", lambda **kwargs: pytest.fail("invalid plan reached rendering"))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with pytest.raises(ValueError):
            adapters.SoundPythonAdapter().voice_batch(plan)


@pytest.mark.parametrize("value", [True, False])
def test_mix_request_rejects_boolean_timeline(mix_project, value):  # noqa: F811
    _, request = mix_project
    load_mix_request(request)
    changed = deepcopy(request)
    changed["plan"]["timeline"]["cues"][0]["duration_seconds"] = value
    with pytest.raises(SoundContractError):
        load_mix_request(changed)


@pytest.mark.parametrize("value", [True, False])
def test_master_request_rejects_boolean_tolerance(value):
    request = {"source": {"path": "source.wav", "sha256": SHA}, "output_path": "master.zip"}
    load_master_request(request, ".")
    request["delivery"] = {"loudness": {"integrated_lufs": -14, "true_peak_dbtp": -1, "tolerance_lu": value}}
    with pytest.raises(SoundContractError):
        load_master_request(request, ".")


async def _mcp_plans(valid, invalid):
    import json
    import sys
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable, args=["-m", "kinocut"], env={**os.environ, "KINOCUT_TOOLS": "all"}
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        good = await session.call_tool("sound_plan_validate", {"plan": valid})
        assert not good.is_error
        payload = good.structured_content or json.loads(good.content[0].text)
        assert payload.get("result", payload)["ok"] is True
        bad = await session.call_tool("sound_plan_validate", {"plan": invalid})
        assert bad.is_error
        payload = bad.structured_content or json.loads(bad.content[0].text)
        payload = payload.get("result", payload)
        assert payload.get("success") is False
        assert payload["error"]["type"] == "validation_error"
        assert payload["error"]["details"], payload
