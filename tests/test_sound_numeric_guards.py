"""Guard every inventoried field without tightening its accepted numeric controls."""

from copy import deepcopy
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from kinocut_sound._canonical import canonical_digest
from tests.sound_numeric_cases import MODEL_DATA, model_case, control_case

FIXTURES = Path(__file__).parent / "fixtures"
INVENTORY = json.loads((FIXTURES / "sound_numeric_guard_inventory.json").read_text())
BASELINE = json.loads((FIXTURES / "sound_numeric_baseline.json").read_text())
ROWS = INVENTORY["existing_guards"] + INVENTORY["added_guards"]
GUARDS = [(row["module"] + "." + row["model"], field) for row in ROWS for field in row["fields"]]
CONTROLS = [
    (row["model"], row["field"], kind, expected)
    for row in BASELINE["controls"]
    for kind, expected in row["expected"].items()
]


def test_valid_companion_models_keep_canonical_data():
    for name in sorted(MODEL_DATA):
        cls, data = model_case(name)
        assert canonical_digest(cls.model_validate(data)) == BASELINE["model_hashes"][name], name


def test_numeric_boolean_is_rejected_at_its_field():
    for name, field in GUARDS:
        for value in (True, False):
            cls, data = model_case(name)
            cls.model_validate(deepcopy(data))
            data[field] = (("voice", value),) if field == "profile_versions" else value
            expected_loc = (field, 0, 1) if field == "profile_versions" else (field,)
            with pytest.raises(ValidationError) as failure:
                cls.model_validate(data)
            assert any(error["loc"] == expected_loc for error in failure.value.errors()), (name, field, value)


def test_field_specific_baseline_controls():
    for name, field, kind, expected in CONTROLS:
        cls, data = control_case(name, field, kind)
        if expected is None:
            with pytest.raises(ValidationError):
                cls.model_validate(data)
        else:
            assert canonical_digest(cls.model_validate(data)) == expected, (name, field, kind)


def test_inventory_and_factories_cover_every_migration_row():
    assert INVENTORY["existing_guard_count"] == len(INVENTORY["existing_guards"]) == 28
    assert len(INVENTORY["added_guards"]) == 2
    assert {name for name, _ in GUARDS} <= MODEL_DATA.keys()
    controls = {(row["model"], row["field"]) for row in BASELINE["controls"]}
    assert set(GUARDS) <= controls
    for row in INVENTORY["excluded_already_before"]:
        assert row["current_mode"] == "before" and row["target_mode"] == "unchanged"


def test_preexisting_strict_receipt_fields_stay_strict():
    targets = (
        ("kinocut_sound.receipt.OrderedInput", "in_point"),
        ("kinocut_sound.receipt.OrderedInput", "out_point"),
        ("kinocut_sound.receipt.OrderedInput", "probed_duration"),
        ("kinocut_sound.receipt.Transformation", "output_duration"),
    )
    for model, field in targets:
        for invalid in (True, False, "1.0"):
            cls, data = model_case(model)
            data[field] = invalid
            with pytest.raises(ValidationError) as failure:
                cls.model_validate(data)
            assert any(error["loc"] == (field,) for error in failure.value.errors()), (model, field, invalid)
