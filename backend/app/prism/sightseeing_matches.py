"""Describe a single alternative offer using only the preferences its own terms support."""


def match_preferences(product, requested):
    """Describe one listing and return a set of filters it actually satisfies."""
    adjusted = requested.copy()
    kept, changes = [], []

    def check(key, matches, label, difference):
        if key not in requested:
            return
        if matches:
            kept.append(label)
        else:
            adjusted.pop(key)
            changes.append(difference)

    for key, positive, negative in (
        ("free_cancellation", "Free cancellation", "No free cancellation"),
        ("refundable", "Refundable", "Non-refundable"),
        ("guided", "Guided", "Guide excluded"),
        ("transfer", "Transfers included", "Transfers excluded"),
        ("meal", "Meal included", "Meal excluded"),
    ):
        if key not in requested or (key == "meal" and "meal_type" in requested):
            continue
        if key == "free_cancellation" and "refundable" in product:
            # These feeds report refundability but publish no cancellation fee or cutoff.
            adjusted.pop(key)
            if requested[key] and product["refundable"] is True:
                adjusted["refundable"] = True
                if "refundable" not in requested:
                    kept.append("Refundable")
            changes.append("Non-refundable" if requested[key] and product["refundable"] is False
                           else "Free cancellation unconfirmed")
            continue
        actual = product[key]
        label = positive if requested[key] else negative
        check(key, actual == requested[key], label,
              f"{label} unconfirmed" if actual is None else positive if actual else negative)

    if kind := requested.get("meal_type"):
        confirmed = kind in product["meals"]
        check("meal_type", confirmed, f"{kind.title()} included",
              "Meal excluded" if product["meal"] is False else f"{kind.title()} unconfirmed")
        if "meal" in adjusted and product["meal"] != adjusted["meal"]:
            adjusted.pop("meal")

    if language := requested.get("language"):
        check("language", language.strip().lower() in product["languages"], f"{language.title()} guide",
              f"{language.title()} guide unconfirmed")
    if category := requested.get("category"):
        label = category.replace("_", " ").capitalize()
        check("category", category in product["categories"], label, f"{label} category unconfirmed")
    if supplier := requested.get("supplier"):
        check("supplier", product["supplier"] == supplier, supplier, f"Offered by {product['supplier']}")
    if maximum := requested.get("max_duration_minutes"):
        duration = product["duration_minutes"]
        check("max_duration_minutes", duration is not None and duration <= maximum, f"Up to {maximum} min",
              "Duration unconfirmed" if duration is None else f"Duration up to {duration} min")
    return adjusted, kept, list(dict.fromkeys(changes))
