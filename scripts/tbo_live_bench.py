"""Live speed check against the real TBO APIs, run through PRISM's own connector and planner.

usage:
    .venv/bin/python scripts/tbo_live_bench.py [--env-file .env.tbo.local] [--city Dubai] [--hotels 50]
    .venv/bin/python scripts/tbo_live_bench.py --search-check --hotels 10 --check-in 2027-04-12

Credentials come only from the env file (gitignored) or the environment; their values are never printed.
Every write goes to a throwaway copy of backend/app.db (HOLIDAY_DB_PATH), never to backend/app.db itself.

Stages timed:
  Air    ValidateAgency login (raw HTTP; PRISM has no flight integration yet)
  Hotel  Cache-first CityList -> cache-first TBOHotelCodeList -> live Search through `prism_connectivity.sync_connector`
         (TBO round trip vs PRISM work: scrub, cache, normalise, match, persist), then the same Search
         again from PRISM's replay cache, then a PRISM discover over the refreshed catalogue.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
SECRET_VARS = ("PRISM_TBO_STAGING_PASSWORD", "TBO_AIR_PASSWORD", "PRISM_TBO_STAGING_API_KEY")


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        os.environ.setdefault(name.strip(), value.strip())


def isolated_db(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    target = Path(tempfile.mkdtemp(prefix="tbo_live_bench_")) / "app.db"
    src = sqlite3.connect(f"file:{ROOT / 'backend' / 'app.db'}?mode=ro", uri=True)
    dst = sqlite3.connect(target)
    src.backup(dst)
    dst.close()
    src.close()
    return target


def ms(seconds: float) -> str:
    return f"{seconds * 1000:,.0f} ms"


def air_login(runs: int) -> list[str]:
    import httpx

    url = os.environ.get("TBO_AIR_AUTH_URL", "").strip()
    user = os.environ.get("TBO_AIR_USERNAME", "").strip()
    password = os.environ.get("TBO_AIR_PASSWORD", "").strip()
    if not (url and user and password):
        return ["Air: skipped (TBO_AIR_AUTH_URL / TBO_AIR_USERNAME / TBO_AIR_PASSWORD not set)"]
    lines = []
    # A rejected login takes ~40 s on this API, so allow 90 s before calling it a timeout.
    with httpx.Client(timeout=90) as client:
        for i in range(runs):
            started = time.perf_counter()
            try:
                resp = client.post(url, json={"BookingMode": "API", "UserName": user, "Password": password})
            except httpx.HTTPError as exc:
                lines.append(f"Air ValidateAgency #{i + 1}: {type(exc).__name__} after {ms(time.perf_counter() - started)}")
                continue
            elapsed = time.perf_counter() - started
            try:
                body = resp.json()
            except ValueError:
                body = {}
            ok = bool(body.get("IsSuccess"))
            errors = "; ".join(str(e.get("UserMessage")) for e in body.get("Errors") or [] if isinstance(e, dict))
            token = "token issued" if body.get("TokenId") else "no token"
            lines.append(f"Air ValidateAgency #{i + 1}: HTTP {resp.status_code}, IsSuccess={ok}, {token}, "
                         f"{ms(elapsed)}" + (f", errors: {errors}" if errors else ""))
    return lines


def cached_payload(result: dict) -> dict:
    """Read exactly this successful live call, even if the database already held other cities."""
    from app.services.prism_connectivity import _load_replay_body

    if result.get("source") != "live_tbo_staging" or result.get("status") != "ok":
        return {}
    return _load_replay_body(result["cache"]["cache_key"], recorded_at=result["cache"]["recorded_at"]) or {}


def connector_call(label: str, endpoint: str, params: dict, mode: str = "live_refresh") -> tuple[dict, list[str]]:
    from app.services import prism_connectivity as connectivity

    started = time.perf_counter()
    res = connectivity.sync_connector("tbo-staging-api", mode=mode, endpoint=endpoint, search_params=params)
    total = time.perf_counter() - started
    status = res.get("status")
    if status != "ok":
        # Never echo a supplier message, which can contain credentials or raw request material.
        if status == "outage_timeout":
            reason = re.match(r"TBO Staging request failed \(([a-zA-Z]+)\)", res.get("message") or "")
            return res, [f"{label}: {reason[1] if reason else status} after {ms(total)}"]
        return res, [f"{label}: {status} (HTTP {res.get('http_status')}, TBO code {res.get('supplier_status_code')}) "
                     f"after {ms(total)}"]
    http_ms = res.get("http_latency_ms")
    ingest_ms = res.get("ingest_latency_ms")
    ing = res.get("ingestion") or {}
    if res.get("cache_hit"):
        return res, [f"{label}: served from PRISM replay cache in {ms(total)} (0 TBO calls)"]
    own = total * 1000 - (http_ms or 0)
    lines = [
        f"{label}: total {ms(total)} = TBO round trip {http_ms:,} ms + PRISM {own:,.0f} ms "
        f"(of which normalise/match/persist {ingest_ms:,.0f} ms); "
        f"inserted {ing.get('inserted', 0)}, updated {ing.get('updated', 0)}, quarantined {ing.get('quarantined', 0)}"
    ]
    if phases := res.get("ingest_timings_ms"):
        lines.append(f"  -> preparation and fingerprint {phases['prepare']:,.1f} ms, "
                     f"matching and database transaction {phases['persist']:,.1f} ms")
    return res, lines


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--env-file", default=str(ROOT / ".env.tbo.local"))
    ap.add_argument("--db", help="SQLite file to write to (default: fresh copy of backend/app.db in a temp dir)")
    ap.add_argument("--country", default="AE")
    ap.add_argument("--city", default="Dubai")
    ap.add_argument("--hotels", type=int, default=50, help="hotel codes per Search (TBO allows up to 100)")
    ap.add_argument("--check-in", default=(date.today() + timedelta(days=30)).isoformat())
    ap.add_argument("--nights", type=int, default=2)
    ap.add_argument("--adults", type=int, default=2)
    ap.add_argument("--nationality", default="IN")
    ap.add_argument("--air-runs", type=int, default=2, help="0 skips the Air login")
    ap.add_argument("--keep-db", action="store_true", help="keep the temporary database copy for inspection")
    ap.add_argument("--search-check", action="store_true",
                    help="HTTPS hotel-only check of live ingestion, offline replay, dated rates and indexed lookup")
    args = ap.parse_args()

    load_env_file(Path(args.env_file))
    missing = [v for v in ("PRISM_TBO_STAGING_BASE_URL", "PRISM_TBO_STAGING_USERNAME", "PRISM_TBO_STAGING_PASSWORD")
               if not os.environ.get(v, "").strip()]
    if missing:
        print(f"Missing {', '.join(missing)}: fill them in {args.env_file} first.", file=sys.stderr)
        return 2

    if args.search_check:
        if args.db or args.keep_db:
            ap.error("--search-check always uses and discards an isolated database copy")
        base = urlsplit(os.environ["PRISM_TBO_STAGING_BASE_URL"].strip())
        if base.scheme not in {"http", "https"} or not base.hostname or base.username or base.password:
            ap.error("Use a TBO staging host without credentials in the URL")
        os.environ["PRISM_TBO_STAGING_BASE_URL"] = base._replace(scheme="https").geturl()
        if not (1 <= args.hotels <= 100 and 2 <= args.nights <= 6 and 1 <= args.adults <= 4):
            ap.error("Select 1–100 hotels, 2–6 nights and 1–4 adults")
        try:
            date.fromisoformat(args.check_in)
        except ValueError:
            ap.error("Use an ISO check-in date")

    db_path = isolated_db(args.db)
    os.environ["HOLIDAY_DB_PATH"] = str(db_path)
    try:
        return run(args, db_path)
    except Exception as exc:
        if not args.search_check:
            raise
        print(f"Search check stopped ({type(exc).__name__})", file=sys.stderr)
        return 1
    finally:
        for name in SECRET_VARS:
            os.environ.pop(name, None)
        if not args.db and not args.keep_db:
            shutil.rmtree(db_path.parent, ignore_errors=True)


def run(args: argparse.Namespace, db_path: Path) -> int:
    sys.path.insert(0, str(ROOT / "backend"))
    from app.db import create_tables
    from app.prism import planning
    from app.repositories import prism_catalogue as repo
    from app.services.prism_connectivity import cached_tbo_hotel_codes
    from app.services.prism_ingestion import ensure_demo_catalogue_synced

    create_tables()
    ensure_demo_catalogue_synced()
    print(f"Isolated database: {db_path}\n")

    report: list[str] = []
    if not args.search_check:
        report += air_login(args.air_runs)

    country_params = {"CountryCode": args.country.strip().upper()}
    res, lines = connector_call("Hotel CityList", "city_list", country_params, mode="cache_first")
    report += lines
    if res.get("status") != "ok":
        print("\n".join(report))
        return 1
    cities = res.get("cities") or []
    city = next((c for c in cities if c["name"].casefold() == args.city.casefold()), None)
    if city is None:
        city = next((c for c in cities if c["name"].lower().startswith(args.city.lower())), None)
    if city is None:
        report.append(f"City '{args.city}' not in CityList for {args.country} ({len(cities)} cities returned)")
        print("\n".join(report))
        return 1
    report.append(f"  -> {len(cities)} cities; {args.city} found")

    directory_params = {"CityCode": city["code"], "IsDetailedResponse": "true"}
    res, lines = connector_call("Hotel TBOHotelCodeList", "hotel_static", directory_params, mode="cache_first")
    report += lines
    if res.get("status") != "ok":
        print("\n".join(report))
        return 1
    hotels = cached_tbo_hotel_codes("tbo-staging-api", city["code"], cache_key=res["cache"]["cache_key"])
    codes = hotels[:args.hotels]
    report.append(f"  -> {len(hotels)} distinct hotels in {args.city}; searching the first {len(codes)}")
    if not codes:
        print("\n".join(report))
        return 1

    check_out = (date.fromisoformat(args.check_in) + timedelta(days=args.nights)).isoformat()
    search = {
        "CityCode": city["code"],  # Local directory scope. Removed before supplier transport.
        "CheckIn": args.check_in,
        "CheckOut": check_out,
        "HotelCodes": ",".join(codes),
        "GuestNationality": args.nationality,
        "PaxRooms": [{"Adults": args.adults, "Children": 0, "ChildrenAges": []}],
        "ResponseTime": 23.0,
        "IsDetailedResponse": True,
        "Filters": {"Refundable": False, "NoOfRooms": 0, "MealType": "All"},
    }
    res, lines = connector_call(f"Hotel Search ({len(codes)} hotels, {args.check_in} +{args.nights}n)",
                                "hotel_search", search)
    report += lines
    if res.get("status") != "ok":
        print("\n".join(report))
        return 1
    payload = cached_payload(res)
    rooms = sum(len(h.get("Rooms") or []) for h in payload.get("HotelResult") or [] if isinstance(h, dict))
    report.append(f"  -> {len(payload.get('HotelResult') or [])} hotels with availability, {rooms} room rates")
    if args.search_check:
        print("\n".join(report))
        # Block outbound traffic during the repeat lookup even if a directory expired during Search.
        from app.services import prism_connectivity as connectivity

        def no_supplier_call(*_args):
            raise RuntimeError("Unexpected directory cache miss")

        for endpoint, params in (("city_list", country_params), ("hotel_static", directory_params)):
            started = time.perf_counter()
            hit = connectivity.sync_connector("tbo-staging-api", mode="cache_first", endpoint=endpoint,
                                              search_params=params, _http_fetcher=no_supplier_call)
            if not hit.get("cache_hit") or hit.get("live_api_calls_used") != 0:
                print(f"{endpoint} reuse check failed")
                return 1
            if endpoint == "city_list":
                same = hit.get("cities") == cities
            else:
                same = cached_tbo_hotel_codes("tbo-staging-api", city["code"],
                                              cache_key=hit["cache"]["cache_key"], limit=args.hotels) == codes
            if not same:
                print(f"{endpoint} changed during reuse check")
                return 1
            print(f"{endpoint} reuse: {ms(time.perf_counter() - started)} (0 TBO calls)")
        return check_live_search(args, search, res, payload)
    _, lines = connector_call("Hotel Search again (cache_first)", "hotel_search", search, mode="cache_first")
    report += lines

    prefs = dict(destination=args.city, start_date=args.check_in, days=args.nights + 1, adults=args.adults,
                 budget=200000, pace="balanced", interests=["culture", "adventure"])
    timings = []
    for _ in range(3):
        started = time.perf_counter()
        snapshot = repo.load_persisted_snapshot(destination=prefs["destination"], start_date=prefs["start_date"],
                                                days=prefs["days"], adults=prefs["adults"])
        result = planning.discover(prefs, snapshot, use_reopt_cache=False, compact=True)
        timings.append(time.perf_counter() - started)
    tbo = [h for h in snapshot.get("hotels") or [] if "tbo" in str(h.get("supplier", "")).lower()]
    bookable = [h for h in tbo if h.get("available")]
    plans = result.get("plans") or []
    report.append(f"PRISM discover {args.city} (snapshot load + plan, compact): median {ms(statistics.median(timings))} "
                  f"over 3 runs; {len(plans)} plans; live TBO offers in snapshot: {len(tbo)} "
                  f"({len(bookable)} bookable for these exact nights)")
    full = planning.discover(prefs, snapshot, use_reopt_cache=False)
    for plan in full.get("plans") or []:
        h = plan.get("hotel") or {}
        report.append(f"  -> {plan.get('label')}: {h.get('name')} [{h.get('supplier')}, {h.get('price_basis', 'undated')}]")
    report += [f"  note: {d}" for d in full.get("diagnostics") or [] if "projected" in d or "No dated" in d]

    print("\n".join(report))
    return 0


def check_live_search(args: argparse.Namespace, search: dict, live: dict, payload: dict) -> int:
    """Check the returned stay through local PRISM APIs, excluding pre-existing and simulated offers."""
    from fastapi.testclient import TestClient

    from app.db import connect
    from app.main import app

    replay, lines = connector_call("Hotel Search (replay_only)", "hotel_search", search, mode="replay_only")
    print(*lines, sep="\n")
    if (not replay.get("cache_hit") or replay.get("live_api_calls_used") != 0
            or replay["cache"]["cache_key"] != live["cache"]["cache_key"]):
        print("Replay check failed")
        return 1

    # A successful search with zero usable rates must never take credit for old copied inventory.
    run_id = live["ingestion"]["run_id"]
    returned_codes = {str(h["HotelCode"]) for h in payload.get("HotelResult", []) if h.get("HotelCode")}
    with connect() as conn:
        current = {r["offer_id"] for r in conn.execute(
            """SELECT offer_id FROM prism_offers
               WHERE source_run_id = ? AND data_mode = 'live' AND kind = 'hotel' AND active = 1""",
            (run_id,),
        )}
    first_day = date.fromisoformat(args.check_in)
    nights = {(first_day + timedelta(days=i)).isoformat() for i in range(args.nights)}
    prefs = dict(destination=args.city, start_date=args.check_in, days=args.nights + 1, adults=args.adults)
    previous = None
    with TestClient(app) as client:
        for budget in (200_000, 210_000):
            started = time.perf_counter()
            response = client.post("/api/prism/discover", json={**prefs, "budget": budget})
            elapsed = time.perf_counter() - started
            response.raise_for_status()
            body = response.json()
            offers = [
                offer for group in body["hotel_groups"] for offer in group["offers"]
                if offer["id"] in current and str(offer.get("supplier_property_id")) in returned_codes
                and offer.get("available") is True
                and offer.get("quote_source") == "live" and offer.get("price_basis") == "dated_quote"
                and offer.get("quoted_at") == payload.get("RecordedAt") and offer.get("quoted_at")
                and set(offer.get("nightly_prices") or {}) == nights
            ]
            print(f"Discovery at INR {budget}: {ms(elapsed)}, {len(offers)} new available live rates, "
                  f"{len(body['plans'])} plans")
            if not offers:
                print("No available dated rates from this live ingestion to verify")
                return 1
            rates = {o["id"]: (o["canonical_id"], o["stay_total_per_room"], o["nightly_prices"]) for o in offers}
            if previous is not None and rates != previous:
                print("Dated rates changed on budget-only edit")
                return 1
            previous = rates

        target = offers[0]
        params = {"destination": args.city, "q": target["name"], "ids_only": True, "limit": 100}
        page = client.get("/api/prism/catalogue/hotels", params=params)
        page.raise_for_status()
        if target["canonical_id"] not in {row["canonical_id"] for row in page.json()["items"]}:
            print("Live property missing from indexed hotel results")
            return 1
    print("Verified live property lookup and unchanged exact-stay rates across a budget edit")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
