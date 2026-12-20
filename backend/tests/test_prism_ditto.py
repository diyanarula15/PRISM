"""Ditto input preparation: no answer leaks into the model input, and augmentation keeps the label's evidence."""

import random

from app.prism import ditto
from test_prism_planning import activity


def offer(**changes):
    row = activity("sup-dxb-e001-v0", transfers=True, core="Desert Safari")
    row.update({"name": "Evening Desert Safari with BBQ Dinner and Hotel Pickup", "city": "Dubai",
                "description": "Dune bashing in the Dubai desert followed by a BBQ dinner at the camp.",
                "guide": True, "meal": "Dinner", "access": "Standard admission", "equipment": ["Sandboard"],
                "cancellation": "Free cancellation until 24 hours before the activity",
                "supplier_product_id": "SUP-DXB-001-V0", "duration_minutes": 360})
    row.update(changes)
    return row


def test_serialization_uses_col_val_format_and_leaks_no_answer():
    text = ditto.serialize(offer())
    assert text.startswith("COL name VAL Evening Desert Safari")
    assert "COL transfer VAL yes" in text and "COL meal VAL Dinner" in text
    assert "COL duration VAL 360 min [4 to 8h]" in text
    # Ids and product codes encode the generator's ground truth; canonical labels are the answer itself.
    for leak in ("sup-dxb-e001-v0", "SUP-DXB-001-V0", "Test Outings", "attraction", "250"):
        assert leak not in text


def test_transfer_wording_is_normalized_when_the_flag_is_missing():
    pickup = dict(ditto.attributes(offer(transfers=None, name="Desert Safari with pickup")))
    car = dict(ditto.attributes(offer(transfers=None, name="Desert Safari with car")))
    plain = dict(ditto.attributes(offer(transfers=None, name="Desert Safari")))
    assert pickup["transfer"] == car["transfer"] == "yes"
    assert plain["transfer"] == "unknown"


def test_summarize_drops_stopwords_only_when_text_is_too_long():
    assert ditto.summarize("the tour of the fort") == "the tour of the fort"
    long_text = " ".join(["the", "fort", "of", "level", "124"] * 20)
    short = ditto.summarize(long_text, limit=10).split()
    assert len(short) == 10 and "the" not in short and "124" in short


def test_augmentation_never_touches_inclusion_attributes():
    rng = random.Random(7)
    base = ditto.attributes(offer())
    other = ditto.attributes(offer(meal=None, transfers=False))
    protected = ("transfer", "guide", "meal", "equipment", "access", "duration")
    for _ in range(200):
        left, right = ditto.augment(base, other, rng)
        values = {dict(left)[key] for key in protected} | {dict(right)[key] for key in protected}
        assert {dict(left)["meal"], dict(right)["meal"]} == {"Dinner", "none"}
        assert {dict(left)["transfer"], dict(right)["transfer"]} == {"yes", "no"}
        assert "360 min [4 to 8h]" in values
