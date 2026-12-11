"""The holdout hash of the address and checkout reminders (spec 2026-12-10 §11, D9; contract C-7), pinned to its
sha256 buckets so a changed salt or key spelling cannot re-deal who is held out."""

import pytest

from business_app.services.onboarding_reminders.holdout import is_held_out, person_key


def test_person_key_spells_both_key_classes():
    assert person_key(("user", 42)) == "user:42"
    assert person_key(("canonical", 7)) == "canonical:7"


@pytest.mark.parametrize(
    "key, percent, held",
    [
        ("user:42", 20, True),  # bucket 12
        ("user:42", 12, False),  # 12 < 12 is false
        ("user:42", 13, True),
        ("user:1", 20, False),  # bucket 89
        ("canonical:3", 38, True),  # bucket 37
        ("canonical:3", 37, False),
        ("user:1", 0, False),
        ("user:1", 100, True),
    ],
)
def test_is_held_out_pins_the_sha256_bucket(key, percent, held):
    assert is_held_out(key, percent) is held
