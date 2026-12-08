"""Shared interest eligibility for Retrieval and the published Prediction catalog."""

CATEGORIES = frozenset({
    "soc_politic", "econ_mgmt", "comp_tech", "applied_eng", "natural_sci",
    "visual_art", "lit_culture", "fash_style", "human_phil",
})


def interest_categories(values):
    selected = dict.fromkeys(value for value in values if isinstance(value, str) and (value in CATEGORIES or value == "hum_phil"))
    if "human_phil" in selected or "hum_phil" in selected:
        selected.update({"human_phil": None, "hum_phil": None})
    return list(selected)
