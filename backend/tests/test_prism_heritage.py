"""Offline heritage catalogue integration with the same browse and calendar paths as city tours."""

from fastapi.testclient import TestClient

from app.db import connect
from app.main import app
from app.prism import heritage
from app.prism.generator.heritage import OFFERS_PER_SITE, offers_for_site
from app.services import prism_ingestion
from test_prism_reaudit_fixes import isolated  # noqa: F401


def test_pinned_source_and_supplier_keys():
    sites, countries, offers = heritage.catalogue()
    assert len(sites) == len({s["id"] for s in sites}) == 1247
    assert len(countries) == 171 and len(countries["India"]) == 44 * OFFERS_PER_SITE
    assert len(offers) == 3741
    assert all(-90 <= s["lat"] <= 90 and -180 <= s["lng"] <= 180 for s in sites)
    for site in sites:
        for offer in offers_for_site(site):
            assert offers[offer["id"]] == site
            assert len(offer["dated_quotes"]) == 30
            assert offer["destination"] == heritage.DESTINATION


def test_import_is_additive_repeatable_and_same_country_applies_to_calendar(isolated, monkeypatch):
    client = TestClient(app)
    sites, countries, offers = heritage.catalogue()
    sample = [offers["wh-252-a"], offers["wh-154-a"], next(s for s in sites if len(s["countries"]) > 1)]
    keys = {key for key, site in offers.items() if site in sample}
    monkeypatch.setattr(heritage, "catalogue", lambda: (
        sample, {c: [key for key in ids if key in keys] for c, ids in countries.items() if keys.intersection(ids)},
        {key: offers[key] for key in keys},
    ))

    def browse(endpoint="sightseeing", **params):
        response = client.get("/api/prism/" + endpoint, params={"destination": heritage.DESTINATION, **params})
        assert response.status_code == 200
        return response.json()

    before = browse(destination="Bali")["total"]
    assert before and prism_ingestion.ensure_heritage_catalogue() == 9
    assert prism_ingestion.ensure_heritage_catalogue() == 0
    assert browse(destination="Bali")["total"] == before
    with connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM prism_ingestion_runs WHERE batch_profile = ?", (heritage.PROFILE,)).fetchone()[0] == 1
    facets = browse("catalogue/experiences/facets")
    assert "India" in facets["countries"]
    assert (facets["attractions"], facets["listings"]) == (3, 9)
    result = browse(country="India", q="Taj Mahal")
    site, = result["items"]
    assert site["site"] == sample[0] and site["variant_count"] == 2 and site["supplier_count"] == 3
    assert [len(v["offers"]) for v in site["variants"]] == [2, 1]
    for country in sample[-1]["countries"]:
        assert sample[-1]["id"] in {item["site"]["id"] for item in browse(country=country)["items"]}
    assert not browse(country="Australia", q="Taj Mahal")["items"]
    assert not browse(country="Unknown")["items"]
    filters = {"country": "India", "q": "Taj Mahal", "language": "arabic", "meal": True}
    days = browse("sightseeing/calendar", start="2027-04-10", days=2, **filters)["days"]
    assert [day["status"] for day in days] == ["unavailable", "available"]
    for day in days:
        assert browse(date=day["date"], **filters)["matching_offers"] == day["listings"]
    assert browse("sightseeing/calendar", start="2027-04-11", days=1,
                  **{**filters, "country": "Australia"})["days"][0]["status"] == "unknown"
