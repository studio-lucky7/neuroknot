from backend.rec_service.interests import CATEGORIES, interest_categories


def test_legacy_and_canonical_philosophy_interests_resolve_to_both_catalog_categories():
    assert "human_phil" in CATEGORIES
    assert "hum_phil" not in CATEGORIES
    for value in ("hum_phil", "human_phil"):
        assert set(interest_categories([value, value, "invalid"])) == {"human_phil", "hum_phil"}
