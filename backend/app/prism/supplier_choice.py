"""Pick one supplier when several sell the same thing. One rule for tours, hotel rooms and holiday changes."""
from __future__ import annotations

FLEXIBLE_PREMIUM_PERCENT = 5  # how much dearer a free-cancellation seller may be and still win


def best_offer(offers: list[dict]) -> dict | None:
    """The cheapest seller, or one that costs at most a little more and can be cancelled free.

    Every offer must be the same product at the same basis. Unpriced and unavailable offers are ignored."""
    usable = [o for o in offers if o.get("price_inr") is not None and not o.get("unavailable_reason")]
    if not usable:
        return None
    limit = min(o["price_inr"] for o in usable) * (100 + FLEXIBLE_PREMIUM_PERCENT)
    flexible = [o for o in usable if o.get("free_cancellation") and o["price_inr"] * 100 <= limit]
    return min(flexible or usable, key=lambda o: (o["price_inr"], o["supplier"], o.get("id") or o.get("offer_id") or ""))


def compare(offers: list[dict]) -> dict | None:
    """What a traveller sees: the pick, how many suppliers it beat and what it saves on the dearest of them."""
    pick = best_offer(offers)
    if pick is None or len({o.get("fee_basis") for o in offers}) > 1:
        return None
    usable = [o for o in offers if o.get("price_inr") is not None and not o.get("unavailable_reason")]
    return {"offer_id": pick.get("id") or pick.get("offer_id"), "supplier": pick["supplier"], "price_inr": pick["price_inr"],
            "suppliers": len({o["supplier"] for o in usable}),
            "saving_inr": max(o["price_inr"] for o in usable) - pick["price_inr"]}


def mark_best(offers: list[dict]) -> list[dict]:
    """Tag the best seller of each `product` with `best`, and list best sellers first, then by price, unavailable last."""
    products = {}
    for offer in offers:
        offer["best"] = None
        products.setdefault(offer["product"], []).append(offer)
    for same in products.values():
        if result := compare(same):
            next(o for o in same if o["offer_id"] == result["offer_id"])["best"] = {k: result[k] for k in ("suppliers", "saving_inr")}
    return sorted(offers, key=lambda o: (bool(o.get("unavailable_reason")), o["best"] is None, o["price_inr"] is None, o["price_inr"] or 0, o["supplier"]))
