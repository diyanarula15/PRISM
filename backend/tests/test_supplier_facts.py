"""Static supplier evidence without any dependency on a private archive."""

import pytest

from app.prism.supplier_facts import facts


@pytest.mark.parametrize(("value", "maximum"), [
    ("180 minute", 180), ("1 Hours 30 Minutes", 90), ("10 Minutes - 2 Hours 15 Minutes", 135),
    ("1 Hours 45 Minutes - 2 Hours ", 120), ("0 minute", None), ("Flexible", None),
])
def test_duration_uses_upper_bound_for_filter(value, maximum):
    result = facts({"DurationDescription": [{"TotalDuration": value}]})
    assert result["duration_minutes"] == maximum
    assert result["duration_text"] == value.strip()


def test_preserves_lists_and_separates_cancellation_and_unknowns():
    result = facts({
        "IsRefundable": True,
        "Highlights": "Cliffs &amp; beach|<b>Nature trail</b> |",
        "TourSummary": "<script>x()</script>A gentle walk",
        "TourDescription": "Our route<br>is short",
        "SightseeingTypes": ["Nature and Wildlife Tours", "Family-friendly activities"],
    })
    assert result["summary"] == "A gentle walk"
    assert result["description"] == "Our route\nis short"
    assert result["highlights"] == ["Cliffs & beach", "Nature trail"]
    assert result["categories"] == ["family_activity", "nature_excursion"]
    assert result["types"] == ["Nature and Wildlife Tours", "Family-friendly activities"]
    assert result.get("free_cancellation") is None
    assert all(result[key] is None for key in ("guided", "meal", "transfer", "duration_minutes"))


def test_inclusions_win_over_names_but_exclusions_and_options_block_claims():
    result = facts({
        "SightseeingName": "Pickup, private guide and dinner",
        "Inclusions": "Guide (if option selected)\nBuffet dinner (additional cost)\nMap",
        "Exclusions": "Hotel pick-up and drop-off|Personal expenses",
    })
    assert result["inclusions"][-1] == "Map"
    assert result["exclusions"] == ["Hotel pick-up and drop-off", "Personal expenses"]
    assert result["transfer"] is False
    assert result["guided"] is None and result["meal"] is None
    assert result["meals"] == [] and result["languages"] == []


def test_explicit_guide_languages_and_meal_only():
    result = facts({
        "Inclusions": "Professional English & Spanish speaking tour guide\nHotel pick-up\nBBQ Dinner",
        "TourSummary": "Arabic coffee and Japanese tea.",
        "Exclusions": "Tips for your guide",
    })
    assert result["guided"] is True and result["transfer"] is True and result["meal"] is True
    assert result["languages"] == ["english", "spanish"]
    assert result["meals"] == ["dinner"]


def test_summary_only_supplier_does_not_promote_an_excluded_meal_or_audio_guide():
    result = facts({
        "TourSummary": "English audio guide. Pickup from your hotel. Lunch at your own expense.",
        "SightseeingTypes": ["Audio Guides", "Walking Tours"],
    })
    assert result["languages"] == [] and result["guided"] is None
    assert result["meal"] is False and result["transfer"] is True
    assert result["inclusions"] == [] and result["exclusions"] == []


def test_allowlisted_photo_paths_only_and_no_duplicates():
    photos = [f"https://cdn.getyourguide.com/img/tour/photo{x}.jpeg/90.jpg" for x in range(5)]
    photos[0] = "https://media-cdn.tripadvisor.com/media/test/picture.jpg"
    rejected = [
        "https://cdn.getyourguide.com.example.com/img/file.jpg",
        "https://cdn.getyourguide.com@malicious.com/img/file.jpg",
        "http://cdn.getyourguide.com/img/file.jpg",
        "https://cdn.getyourguide.com/img/../redirect.jpg",
        "https://media-cdn.tripadvisor.com/media/abc.jpg?redirect=evil",
        "javascript:alert(1)", None,
    ]
    assert facts({"ImageList": [*rejected, photos[0], *photos]})["images"] == photos[:4]


def test_local_negation_keeps_separate_inclusions_and_options():
    result = facts({"SightseeingName": "Tour with dinner without transfers"})
    assert result["meal"] is True and result["transfer"] is False
    assert facts({"SightseeingName": "Tour with or without transfers"})["transfer"] is None
    assert facts({"Inclusions": "Pickup at no extra cost"})["transfer"] is True
