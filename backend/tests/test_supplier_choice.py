from app.prism.supplier_choice import best_offer, compare


def offer(oid, price, free=False, **extra):
    return {"id": oid, "supplier": f"Supplier {oid}", "price_inr": price, "free_cancellation": free, **extra}


def test_a_slightly_dearer_flexible_seller_wins_and_a_much_dearer_one_does_not():
    assert best_offer([offer("a", 1000), offer("b", 1050, True)])["id"] == "b"
    assert best_offer([offer("a", 1000), offer("b", 1051, True)])["id"] == "a"
    assert best_offer([offer("a", 0), offer("b", 10, True)])["id"] == "a"


def test_unpriced_and_unavailable_offers_never_win_or_count():
    offers = [offer("a", None), offer("b", 500, unavailable_reason="Sold out."), offer("c", 900), offer("d", 1200)]
    assert compare(offers) == {"offer_id": "c", "supplier": "Supplier c", "price_inr": 900, "suppliers": 2, "saving_inr": 300}
    assert compare(offers[:2]) is None


def test_prices_on_different_bases_are_not_compared():
    assert compare([offer("a", 900, fee_basis="per_person"), offer("b", 1200, fee_basis="per_group")]) is None
