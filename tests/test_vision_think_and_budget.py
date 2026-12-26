"""Reasoning-model replies and operator-set token budgets (KC-5)."""

import json

from kinocut.defaults import (
    DEFAULT_VISION_PROVIDER_MAX_TOKENS,
    ENV_VISION_MAX_TOKENS,
    token_budget,
)
from kinocut.vision_policy import strip_think_blocks
from kinocut.watching.vision_provider import SemanticVisionAssessment

ASSESSMENT = {"verdict": "pass", "summary": "clean", "findings": []}


def test_think_block_followed_by_json_parses():
    reply = "<think>Hmm, {not json} yet.\nCheck frames.</think>\n" + json.dumps(ASSESSMENT)
    assessment = SemanticVisionAssessment.model_validate_json(strip_think_blocks(reply))
    assert assessment.verdict == "pass"


def test_unterminated_think_block_is_dropped():
    assert strip_think_blocks("Answer.<think>ran out of tokens") == "Answer."


def test_token_budget_defaults_and_overrides(monkeypatch):
    default = DEFAULT_VISION_PROVIDER_MAX_TOKENS
    monkeypatch.delenv(ENV_VISION_MAX_TOKENS, raising=False)
    assert token_budget(ENV_VISION_MAX_TOKENS, default) == default
    monkeypatch.setenv(ENV_VISION_MAX_TOKENS, "4096")
    assert token_budget(ENV_VISION_MAX_TOKENS, default) == 4096
    for bad in ("abc", "0", "-5", "999999", ""):
        monkeypatch.setenv(ENV_VISION_MAX_TOKENS, bad)
        assert token_budget(ENV_VISION_MAX_TOKENS, default) == default
