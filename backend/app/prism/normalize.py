"""Single source of truth for PRISM normalization, geo math, numeric safety, blocking keys and hashes.

Shared by supplier adapters, ingestion/quarantine, canonical matching, persistence, and planning so
text folding, address parsing, bed/amenity aliases, coordinate bounds, Haversine math, and price
arithmetic never drift across modules.
"""

from datetime import date
from difflib import SequenceMatcher
from functools import lru_cache
from math import asin, cos, isfinite, radians, sin, sqrt
import re
import unicodedata

from app.lib.catalog_identity import canonical_hash
from app.lib.money import CURRENCY

MAX_SAFE_INTEGER = 2 ** 53 - 1  # Exact across the Python/JavaScript JSON boundary.
EARTH_KM = 6371

ISO_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

ROAD_WORDS = {
    "jl": "jalan",
    "jln": "jalan",
    "st": "street",
    "rd": "road",
    "ave": "avenue",
    "blvd": "boulevard",
    "ln": "lane",
    "dr": "drive",
    "soi": "soi",
    "marg": "marg",
    "dori": "dori",
}
HOTEL_ABBREV = {
    "htl": "hotel",
    "btq": "boutique",
    "res": "resort",
    "rsrt": "resort",
    "apt": "apartment",
    "apts": "apartments",
    "ste": "suite",
    "stes": "suites",
    "intl": "international",
    "ctr": "center",
    "centre": "center",
    "gdns": "gardens",
    "gdn": "garden",
    "bch": "beach",
    "vlg": "village",
    "twr": "tower",
    "twrs": "towers",
    "plz": "plaza",
    "svcd": "serviced",
    "mnsn": "mansion",
    "exec": "executive",
    "dlx": "deluxe",
    "sup": "superior",
    "std": "standard",
    "stnd": "standard",
    "stndrd": "standard",
    "standrd": "standard",
    "hotl": "hotel",
    "rst": "resort",
    "bqv": "boutique",
    "pnths": "penthouse",
    "dwtwn": "downtown",
    "arpt": "airport",
    "bvd": "boulevard",
    "stn": "station",
    "pkwy": "parkway",
}

GENERIC_HOTEL_STOPWORDS = {
    "hotel", "hotels", "resort", "resorts", "spa", "inn", "suites", "suite",
    "boutique", "grand", "palace", "royal", "the", "and", "by", "at", "of",
    "in", "on", "near", "city", "center", "central", "beach", "garden", "gardens",
    "villa", "villas", "house", "lodge", "residence", "residences", "apartments",
    "apartment", "international", "plaza", "tower", "towers", "park", "view",
    "heritage", "luxury", "collection", "club", "stay", "stays", "rooms", "room",
}

ROOM_BED_TOKENS = {
    "king", "kings", "kng", "kg",
    "queen", "queens", "qn", "qen",
    "twin", "twins", "twn", "tw",
    "double", "doubles", "dbl", "db",
    "single", "singles", "sgl", "sg",
    "bunk", "sofa",
}
ROOM_GENERIC_WORDS = {
    "room", "rooms", "rm", "rms", "bed", "beds", "with", "w", "and", "or", "the",
    "guest", "guestroom", "category", "cat", "only", "incl", "including",
    "free", "pax", "adults", "adult", "view", "vw",
}
ROOM_CATEGORY_ALIASES = {
    "std": "standard",
    "stnd": "standard",
    "stndrd": "standard",
    "standrd": "standard",
    "standart": "standard",
    "stdrd": "standard",
    "cls": "standard",
    "clsc": "standard",
    "classic": "standard",
    "eco": "standard",
    "econ": "standard",
    "economy": "standard",
    "bas": "standard",
    "basic": "standard",
    "roh": "run_of_house",
    "run of house": "run_of_house",
    "run of the house": "run_of_house",
    "sup": "superior",
    "supr": "superior",
    "spr": "superior",
    "super": "superior",
    "supirior": "superior",
    "dlx": "deluxe",
    "delx": "deluxe",
    "dlxe": "deluxe",
    "delux": "deluxe",
    "dlux": "deluxe",
    "prm": "premier",
    "prem": "premier",
    "premr": "premier",
    "premium": "premier",
    "exec": "executive",
    "exc": "executive",
    "exctv": "executive",
    "clb": "executive",
    "jr suite": "junior suite",
    "jr ste": "junior suite",
    "jnr suite": "junior suite",
    "jnr ste": "junior suite",
    "junior ste": "junior suite",
    "jsuite": "junior suite",
    "jrsuite": "junior suite",
    "js": "junior suite",
    "ste": "suite",
    "suit": "suite",
    "sut": "suite",
    "pres": "presidential suite",
    "pres ste": "presidential suite",
    "presidential": "presidential suite",
    "pnths": "penthouse",
    "fam": "family",
    "fmly": "family",
    "fml": "family",
    "vla": "villa",
    "vll": "villa",
}
ADDRESS_NOISE = {"no", "nomor"}

BED_COUNT_WORDS = {"1": "one", "2": "two", "3": "three", "4": "four"}
BED_SYNONYMS = {
    "singles": "twin",
    "single": "twin",
    "sgl": "twin",
    "sg": "twin",
    "twins": "twin",
    "twn": "twin",
    "tw": "twin",
    "kings": "king",
    "kng": "king",
    "kg": "king",
    "queens": "queen",
    "qn": "queen",
    "qen": "queen",
    "doubles": "double",
    "dbl": "double",
    "db": "double",
}
BED_NOISE = {"bed", "beds", "size"}

GDS_VIEW_ALIASES = {
    "sv": "sea_view",
    "sea view": "sea_view",
    "seaview": "sea_view",
    "sea vw": "sea_view",
    "ov": "ocean_view",
    "ocean view": "ocean_view",
    "oceanview": "ocean_view",
    "ocn vw": "ocean_view",
    "oceanfront": "ocean_view",
    "gv": "garden_view",
    "garden view": "garden_view",
    "gardenview": "garden_view",
    "gdn vw": "garden_view",
    "cv": "city_view",
    "city view": "city_view",
    "cityview": "city_view",
    "cty vw": "city_view",
    "skyline view": "city_view",
    "pv": "pool_view",
    "pool view": "pool_view",
    "poolview": "pool_view",
    "pl vw": "pool_view",
    "mv": "mountain_view",
    "mountain view": "mountain_view",
    "mtn vw": "mountain_view",
    "bv": "landmark_view",
    "burj view": "landmark_view",
    "burj vw": "landmark_view",
    "fountain view": "landmark_view",
}

GDS_BOARD_ALIASES = {
    "ro": "Room only",
    "ep": "Room only",
    "room only": "Room only",
    "european plan": "Room only",
    "no meal": "Room only",
    "no bfast": "Room only",
    "bb": "Breakfast included",
    "b b": "Breakfast included",
    "cp": "Breakfast included",
    "bf": "Breakfast included",
    "bfast": "Breakfast included",
    "bkft": "Breakfast included",
    "w bkft": "Breakfast included",
    "with breakfast": "Breakfast included",
    "breakfast included": "Breakfast included",
    "incl bfast": "Breakfast included",
    "bed and breakfast": "Breakfast included",
    "bed breakfast": "Breakfast included",
    "breakfast": "Breakfast included",
    "breakfast for 1": "Breakfast included",
    "breakfast for 2": "Breakfast included",
    "hb": "Half board",
    "map": "Half board",
    "half board": "Half board",
    "fb": "Full board",
    "ap": "Full board",
    "full board": "Full board",
    "ai": "All inclusive",
    "uai": "All inclusive",
    "all inclusive": "All inclusive",
    "all incl": "All inclusive",
}

GDS_SMOKING_ALIASES = {
    "ns": "non_smoking",
    "non smk": "non_smoking",
    "non smoking": "non_smoking",
    "nonsmoking": "non_smoking",
    "smoke free": "non_smoking",
    "smk": "smoking",
    "smoking": "smoking",
}

GDS_CANCEL_ALIASES = {
    "nrf": False,
    "nonref": False,
    "non ref": False,
    "non refundable": False,
    "nonrefundable": False,
    "no refund": False,
    "rf": True,
    "ref": True,
    "free cxl": True,
    "free cancel": True,
    "free cancellation": True,
    "refundable": True,
}

# Closed consonant-skeleton table for unseen vowel-dropped GDS room codes (e.g., STNDRD, DLUX, EXCTV, SPRR).
_CONSONANT_SKELETON_CATEGORIES = {
    "stndrd": "standard",
    "stnd": "standard",
    "dlx": "deluxe",
    "sprr": "superior",
    "exctv": "executive",
    "prmr": "premier",
    "fmly": "family",
    "pnths": "penthouse",
    "prsdntl": "presidential suite",
}
_CONSONANT_SKELETON_BEDS = {
    "kng": "king",
    "qn": "queen",
    "dbl": "double",
    "twn": "twin",
    "sgl": "twin",
}
_GLUED_COUNT_BED_RE = re.compile(
    r"\b([1-4])\s*(kng|kg|king|kings|qn|qen|queen|queens|dbl|db|double|doubles|twn|tw|twin|twins|sgl|sg|single|singles|pax|br)\b"
)
_VOWEL_STRIP_RE = re.compile(r"[aeiou]")

AMENITY_ALIASES = {
    "wifi": "wi-fi",
    "wi fi": "wi-fi",
    "free wifi": "wi-fi",
    "free wi fi": "wi-fi",
    "wireless internet": "wi-fi",
    "swimming pool": "pool",
    "outdoor pool": "pool",
    "indoor pool": "pool",
    "a c": "air conditioning",
    "ac": "air conditioning",
    "aircon": "air conditioning",
    "air conditioning": "air conditioning",
    "free parking": "parking",
    "car park": "parking",
    "gym": "fitness",
    "fitness center": "fitness",
    "fitness centre": "fitness",
    "wellness spa": "spa",
    "breakfast included": "breakfast",
    "free breakfast": "breakfast",
    "airport transfer": "airport shuttle",
    "shuttle to beach": "beach shuttle",
}

FEE_TYPE_ALIASES = {
    "base": "base_price",
    "base_rate": "base_price",
    "room_rate": "base_price",
    "base_price": "base_price",
    "tax": "taxes",
    "taxes": "taxes",
    "vat": "taxes",
    "gst": "taxes",
    "mandatory_fee": "mandatory_fees",
    "mandatory_fees": "mandatory_fees",
    "resort_fee": "mandatory_fees",
    "service_fee": "mandatory_fees",
    "cleaning_fee": "mandatory_fees",
    "facility_fee": "mandatory_fees",
    "local_fee": "mandatory_fees",
}

FEE_BASES = {"per_night", "per_room_night", "per_stay", "per_person", "per_booking"}


# ------------------------------------------------------------------ type & numeric guards

def clean_text(value) -> str | None:
    if isinstance(value, str):
        trimmed = value.strip()
        if trimmed:
            return trimmed
    return None


def is_text(value) -> bool:
    return clean_text(value) is not None


def is_offer_id(value) -> bool:
    text = clean_text(value)
    return text is not None and len(text) <= 100


def is_text_list(value) -> bool:
    return isinstance(value, list) and all(is_text(item) for item in value)


def is_bool(value) -> bool:
    return type(value) is bool


def is_whole(value) -> bool:
    return type(value) is int and 0 <= value <= MAX_SAFE_INTEGER


def is_positive_int(value) -> bool:
    return is_whole(value) and value > 0


def is_finite_number(value) -> bool:
    if type(value) is int:
        return -MAX_SAFE_INTEGER <= value <= MAX_SAFE_INTEGER
    if type(value) is float:
        return isfinite(value) and -MAX_SAFE_INTEGER <= value <= MAX_SAFE_INTEGER
    return False


def parse_finite_float(raw):
    value = float(raw)
    return value if isfinite(value) else None


def parse_iso_date_strict(value) -> date | None:
    if not isinstance(value, str) or not ISO_DATE_RE.fullmatch(value.strip()):
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def is_iso_currency(value) -> bool:
    return isinstance(value, str) and bool(ISO_CURRENCY_RE.fullmatch(value.strip()))


# ------------------------------------------------------------------ text, address, room & amenity normalization

_FOLD_TOKEN_RE = re.compile(r"[^\W_]+")
_DOTTED_INITIAL_RE = re.compile(r"\b([a-z])\.(?=[a-z]\b)")


@lru_cache(maxsize=65536)
def _fold_text_cached(value: str) -> str:
    folded = unicodedata.normalize("NFKD", value.casefold())
    plain = "".join(char for char in folded if not unicodedata.combining(char))
    # Collapse dotted single-letter initials ("J.W." -> "jw") without touching multi-letter abbrevs ("St.", "Rd.")
    plain = _DOTTED_INITIAL_RE.sub(r"\1", plain)
    plain = _DOTTED_INITIAL_RE.sub(r"\1", plain)
    return " ".join(_FOLD_TOKEN_RE.findall(plain))


def fold_text(value: str | None) -> str:
    """NFKD diacritic-stripped, casefolded alphanumeric tokens joined by single spaces (memoized per Playbook §1.2)."""
    if not isinstance(value, str):
        return ""
    return _fold_text_cached(value)


def normalize_names(offer: dict) -> set[str]:
    return {
        normalized
        for name in [offer.get("name"), *(offer.get("aliases") or [])]
        if (normalized := fold_text(name))
    }


def normalize_address(address: str | None) -> str:
    return " ".join(
        ROAD_WORDS.get(token, token)
        for token in fold_text(address).split()
        if token not in ADDRESS_NOISE
    )


def numbered_street(address: str | None) -> tuple[str, str] | None:
    first_line = (address or "").split(",", 1)[0]
    tokens = normalize_address(first_line).split()
    numbers = [token for token in tokens if re.fullmatch(r"\d{1,4}[a-z]?", token)]
    if len(numbers) != 1 or len(tokens) < 2:
        return None
    return numbers[0], " ".join(token for token in tokens if token != numbers[0])


def _consonant_skeleton(token: str) -> str:
    if len(token) < 4 or not token.isalpha():
        return ""
    # Preserve leading vowel if present (e.g. executive -> exctv) and drop interior vowels.
    head = token[0]
    rest = _VOWEL_STRIP_RE.sub("", token[1:])
    return head + rest


def _expand_gds_room_tokens(raw_text: str) -> list[str]:
    folded = fold_text(raw_text)
    if not folded:
        return []
    # Split glued count+bed/pax suffixes such as '2twn' -> '2 twn', '1kng' -> '1 kng', '3pax' -> '3 pax'.
    spaced = _GLUED_COUNT_BED_RE.sub(r"\1 \2", folded)
    return spaced.split()


@lru_cache(maxsize=32768)
def _parse_room_descriptor_cached(
    room_name: str,
    category: str,
    bed: str,
    meal: str,
    cancellation: str,
    view: str,
    smoking: str,
) -> dict:
    """Decompose raw GDS/OTA room codes (e.g. 'STNDRD-DBL-RO-NRF', 'DLX/2TWN/SV/BB/NS') cleanly.

    Strictly separates physical room attributes (category, bed, view, smoking) from commercial
    rate-plan attributes (board_meal, refundable_hint) and keeps missing attributes None/empty.
    """
    primary_raw = category or room_name
    tokens = _expand_gds_room_tokens(primary_raw)
    name_tokens = _expand_gds_room_tokens(room_name) if room_name else []
    scan_tokens = tokens if not name_tokens or primary_raw == room_name else [*tokens, *name_tokens]

    # 1. Extract multi-word & single-token view, smoking, board, and cancel hints from full scan_tokens
    extracted_view = fold_text(view) or None
    extracted_smoking = fold_text(smoking) or None
    raw_meal_clean = clean_text(meal)
    extracted_board = GDS_BOARD_ALIASES.get(fold_text(raw_meal_clean), raw_meal_clean) if raw_meal_clean else ""
    refundable_hint: bool | None = None
    inferred_occupancy: int | None = None

    consumed_commercial_or_meta: set[int] = set()
    # Check 2-gram and 3-gram phrases on tokens (the source for category extraction)
    def _scan_phrases(tok_list: list[str], mark_consumed: bool) -> None:
        nonlocal extracted_view, extracted_smoking, extracted_board, refundable_hint, inferred_occupancy
        n = len(tok_list)
        i = 0
        while i < n:
            matched_span = 0
            # Check 3-word phrases first, then 2-word, then 1-word
            for span in (3, 2, 1):
                if i + span > n:
                    continue
                phrase = " ".join(tok_list[i:i + span])
                if phrase in GDS_VIEW_ALIASES:
                    if not extracted_view:
                        extracted_view = GDS_VIEW_ALIASES[phrase]
                    matched_span = span
                    break
                if phrase in GDS_SMOKING_ALIASES:
                    if not extracted_smoking:
                        extracted_smoking = GDS_SMOKING_ALIASES[phrase]
                    matched_span = span
                    break
                if phrase in GDS_BOARD_ALIASES:
                    if not extracted_board:
                        extracted_board = GDS_BOARD_ALIASES[phrase]
                    matched_span = span
                    break
                if phrase in GDS_CANCEL_ALIASES:
                    if refundable_hint is None:
                        refundable_hint = GDS_CANCEL_ALIASES[phrase]
                    matched_span = span
                    break
            if matched_span:
                if mark_consumed:
                    for k in range(i, i + matched_span):
                        consumed_commercial_or_meta.add(k)
                i += matched_span
                continue
            # Check explicit pax counts like '2 pax' or '3pax'
            if tok_list[i].isdigit() and i + 1 < n and tok_list[i + 1] in ("pax", "adults", "adult"):
                if inferred_occupancy is None:
                    val = int(tok_list[i])
                    if 1 <= val <= 10:
                        inferred_occupancy = val
                if mark_consumed:
                    consumed_commercial_or_meta.add(i)
                    consumed_commercial_or_meta.add(i + 1)
                i += 2
                continue
            i += 1

    _scan_phrases(tokens, mark_consumed=True)
    if name_tokens and name_tokens != tokens:
        _scan_phrases(name_tokens, mark_consumed=False)
    if cancellation:
        _scan_phrases(_expand_gds_room_tokens(cancellation), mark_consumed=False)

    # 2. Extract bed configuration (explicit `bed` param wins; never fabricate when absent!)
    extracted_bed = normalize_bed(bed) if bed else ""
    if not extracted_bed:
        bed_scan = name_tokens or tokens
        found_beds: list[str] = []
        has_two_prefix = False
        for idx, tok in enumerate(bed_scan):
            if tok in ROOM_BED_TOKENS:
                mapped = BED_SYNONYMS.get(tok, tok)
                found_beds.append(mapped)
                if idx > 0 and bed_scan[idx - 1] in ("2", "two"):
                    has_two_prefix = True
            else:
                skel = _consonant_skeleton(tok)
                if skel in _CONSONANT_SKELETON_BEDS:
                    found_beds.append(_CONSONANT_SKELETON_BEDS[skel])
                    if idx > 0 and bed_scan[idx - 1] in ("2", "two"):
                        has_two_prefix = True
        if len(set(found_beds)) == 1:
            b = found_beds[0]
            if b == "twin" and (has_two_prefix or any(w in bed_scan for w in ("2", "two", "twins", "singles"))):
                extracted_bed = "two twin"
            else:
                extracted_bed = b
        elif len(set(found_beds)) > 1:
            # Disambiguate real TBO/OTA labels like "Deluxe Double or Twin Room,1 King Bed" or ",2 Twin Beds"
            counted_beds: list[tuple[str, str]] = []
            for idx, tok in enumerate(bed_scan):
                if idx > 0 and bed_scan[idx - 1] in ("1", "2", "one", "two") and tok in ROOM_BED_TOKENS:
                    mapped = BED_SYNONYMS.get(tok, tok)
                    counted_beds.append((bed_scan[idx - 1], mapped))
            if len({b for _, b in counted_beds}) == 1 and counted_beds:
                cnt_tok, b = counted_beds[-1]
                if b == "twin" and cnt_tok in ("2", "two"):
                    extracted_bed = "two twin"
                else:
                    extracted_bed = b

    # 3. Extract canonical room category tier (preserving tier distinctions; stripping bed/board/cancel/view/smoking)
    raw_folded = fold_text(primary_raw)
    if raw_folded in ROOM_CATEGORY_ALIASES:
        extracted_category = ROOM_CATEGORY_ALIASES[raw_folded]
        unrecognized: list[str] = []
    else:
        cat_tokens: list[str] = []
        unrecognized = []
        n = len(tokens)
        i = 0
        while i < n:
            if i in consumed_commercial_or_meta:
                i += 1
                continue
            # Check 3-word and 2-word category phrases (e.g., 'run of house', 'jr suite', 'pres ste')
            phrase_hit = None
            phrase_len = 0
            for span in (3, 2):
                if i + span <= n:
                    phr = " ".join(tokens[i:i + span])
                    if phr in ROOM_CATEGORY_ALIASES:
                        phrase_hit = ROOM_CATEGORY_ALIASES[phr]
                        phrase_len = span
                        break
            if phrase_hit is not None:
                cat_tokens.append(phrase_hit)
                i += phrase_len
                continue

            tok = tokens[i]
            if tok in ROOM_BED_TOKENS or tok in ROOM_GENERIC_WORDS or tok.isdigit():
                i += 1
                continue
            if tok in ROOM_CATEGORY_ALIASES:
                cat_tokens.append(ROOM_CATEGORY_ALIASES[tok])
                i += 1
                continue
            skel = _consonant_skeleton(tok)
            if skel in _CONSONANT_SKELETON_BEDS:
                i += 1
                continue
            if skel in _CONSONANT_SKELETON_CATEGORIES:
                cat_tokens.append(_CONSONANT_SKELETON_CATEGORIES[skel])
                i += 1
                continue
            # Keep meaningful descriptive tier words (e.g. 'lagoon', 'pool', 'garden', 'family', 'suite', 'villa')
            cat_tokens.append(tok)
            if tok not in ("standard", "superior", "deluxe", "premier", "executive", "suite", "junior", "family", "villa", "garden", "pool", "lagoon", "beach", "club", "penthouse", "presidential", "ocean", "sea", "city", "mountain", "balcony", "terrace", "private", "corner", "loft", "studio", "bungalow", "cottage"):
                unrecognized.append(tok)
            i += 1

        cleaned = " ".join(dict.fromkeys(cat_tokens))
        extracted_category = ROOM_CATEGORY_ALIASES.get(cleaned, cleaned)

    # Normalize view_type when explicit view was free-text (e.g. 'Sea View' -> 'sea_view')
    if extracted_view and extracted_view in GDS_VIEW_ALIASES:
        extracted_view = GDS_VIEW_ALIASES[extracted_view]
    if extracted_smoking and extracted_smoking in GDS_SMOKING_ALIASES:
        extracted_smoking = GDS_SMOKING_ALIASES[extracted_smoking]

    confidence = 0.96 if (extracted_category and not unrecognized) else (0.78 if extracted_category else 0.4)
    return {
        "category": extracted_category,
        "bed": extracted_bed,
        "view": extracted_view,
        "smoking": extracted_smoking,
        "board_meal": extracted_board,
        "refundable_hint": refundable_hint,
        "inferred_occupancy": inferred_occupancy,
        "unrecognized_tokens": unrecognized,
        "parse_confidence": confidence,
    }


def parse_room_descriptor(
    room_name: str | None = None,
    *,
    category: str | None = None,
    bed: str | None = None,
    meal: str | None = None,
    cancellation: str | None = None,
    view: str | None = None,
    smoking: str | None = None,
) -> dict:
    """Parse messy GDS/OTA room descriptors into normalized physical vs commercial attributes."""
    res = _parse_room_descriptor_cached(
        str(room_name or ""),
        str(category or ""),
        str(bed or ""),
        str(meal or ""),
        str(cancellation or ""),
        str(view or ""),
        str(smoking or ""),
    )
    return {**res, "unrecognized_tokens": list(res["unrecognized_tokens"])}


def normalize_bed(value: str | None) -> str:
    tokens = _expand_gds_room_tokens(value or "")
    tokens = [
        BED_SYNONYMS.get(word, BED_COUNT_WORDS.get(word, word))
        for word in tokens
        if word not in BED_NOISE
    ]
    if tokens[:1] == ["one"]:
        tokens = tokens[1:]
    return " ".join(tokens)


def normalize_room_category(category: str | None, room_name: str | None = None) -> str:
    """Normalize room category while stripping bed/commercial GDS codes so 'STNDRD-DBL-RO-NRF' and 'Standard Double' align.

    Preserves meaningful tier distinctions ('standard' vs 'superior' vs 'deluxe' vs 'run_of_house' vs 'family suite').
    """
    parsed = _parse_room_descriptor_cached(
        str(room_name or ""),
        str(category or ""),
        "",
        "",
        "",
        "",
        "",
    )
    return parsed["category"]


def extract_bed_from_room(room: dict | None) -> str:
    """Return normalized bed config from explicit room['bed']; only inspect name when 'bed' key is omitted."""
    if not isinstance(room, dict):
        return ""
    if "bed" in room:
        return normalize_bed(room.get("bed"))
    # Never fabricate bed type if room name is generic (e.g., 'Deluxe Room').
    parsed = _parse_room_descriptor_cached(str(room.get("name") or ""), "", "", "", "", "", "")
    return parsed["bed"]


def distinctive_name_tokens(text: str | None, *, limit: int = 3) -> list[str]:
    """Return distinctive non-generic tokens from a property/attraction name for high-recall candidate blocking."""
    expanded = expand_hotel_abbrevs(text or "")
    tokens = [
        tok for tok in expanded.split()
        if len(tok) >= 4 and tok not in GENERIC_HOTEL_STOPWORDS and not tok.isdigit()
    ]
    # Preserve longest/most distinctive tokens deterministically.
    unique = sorted(set(tokens), key=lambda t: (-len(t), t))
    return unique[:limit]


def normalize_amenity(value: str | None) -> str:
    folded = fold_text(value)
    if not folded:
        return ""
    return AMENITY_ALIASES.get(folded, folded)


def normalize_amenities(values) -> list[str]:
    if not isinstance(values, list):
        return []
    seen = {normalized for item in values if (normalized := normalize_amenity(item))}
    return sorted(seen)


def normalize_fee_type(key: str | None) -> str | None:
    if not isinstance(key, str):
        return None
    cleaned = "_".join(fold_text(key).split())
    return FEE_TYPE_ALIASES.get(cleaned)


def normalize_inclusion_value(offer: dict, key: str):
    value = offer.get(key)
    if key == "equipment" and value is not None:
        return frozenset(fold_text(piece) for piece in value)
    if isinstance(value, str):
        return fold_text(value)
    return value


def experience_coverage(offer: dict) -> set[str]:
    return {
        normalized
        for attraction in [offer.get("attraction"), *(offer.get("included_attractions") or [])]
        if (normalized := fold_text(attraction))
    }


# ------------------------------------------------------------------ coordinates, spatial cells & distance

def coordinates(offer: dict) -> tuple[float, float] | None:
    lat, lng = offer.get("lat"), offer.get("lng")
    if not (is_finite_number(lat) and is_finite_number(lng)):
        return None
    if -90 <= lat <= 90 and -180 <= lng <= 180:
        return float(lat), float(lng)
    return None


def haversine_km(first: tuple[float, float], second: tuple[float, float]) -> float:
    lat_a, lng_a = map(radians, first)
    lat_b, lng_b = map(radians, second)
    haversine = sin((lat_b - lat_a) / 2) ** 2 + (
        cos(lat_a) * cos(lat_b) * sin((lng_b - lng_a) / 2) ** 2
    )
    return 2 * EARTH_KM * asin(sqrt(min(1.0, haversine)))


def distance_km(a: dict, b: dict) -> float | None:
    first, second = coordinates(a), coordinates(b)
    if first is None or second is None:
        return None
    return haversine_km(first, second)


def geo_cell(coords: tuple[float, float] | None, step: float = 0.01) -> tuple[int, int] | None:
    """Grid cell (~1.1 km at equator for step=0.01 deg) for indexed candidate blocking."""
    if coords is None:
        return None
    return int(round(coords[0] / step)), int(round(coords[1] / step))


def geo_cell_key(cell: tuple[int, int] | None) -> str | None:
    if cell is None:
        return None
    return f"geo:{cell[0]}:{cell[1]}"


def geo_neighbor_keys(coords: tuple[float, float] | None, radius: int = 1) -> set[str]:
    """3x3 neighborhood of spatial cells so nearby pins across grid lines never miss each other."""
    cell = geo_cell(coords)
    if cell is None:
        return set()
    row, col = cell
    return {
        f"geo:{row + dr}:{col + dc}"
        for dr in range(-radius, radius + 1)
        for dc in range(-radius, radius + 1)
    }


# ------------------------------------------------------------------ pricing normalization

def compute_total_price(
    currency,
    base_price,
    taxes,
    mandatory_fees,
    *,
    tax_inclusive: bool | None = None,
) -> int | None:
    """Authoritative all-in integer INR total. Unknown when any required component is missing/invalid."""
    if currency != CURRENCY:
        return None
    if tax_inclusive is True:
        if not (is_whole(base_price) and is_whole(mandatory_fees)):
            return None
        if taxes is not None and not is_whole(taxes):
            return None
        total = base_price + mandatory_fees
    else:
        if not (is_whole(base_price) and is_whole(taxes) and is_whole(mandatory_fees)):
            return None
        total = base_price + taxes + mandatory_fees
    return total if is_whole(total) else None


# ------------------------------------------------------------------ indexing, blocking & 3-way hashes

def build_normalized_index(offer: dict, kind: str) -> dict:
    """Structured normalized attributes persisted alongside raw source values for matching & search."""
    coords = coordinates(offer)
    base = {
        "normalized_name": fold_text(offer.get("name")),
        "normalized_supplier": fold_text(offer.get("supplier")),
        "geo_cell": geo_cell_key(geo_cell(coords)),
        "fee_types": sorted(
            field for field in ("base_price", "taxes", "mandatory_fees") if offer.get(field) is not None
        ),
    }
    if kind == "hotel":
        room = offer.get("room") if isinstance(offer.get("room"), dict) else {}
        street = numbered_street(offer.get("address"))
        base.update({
            "normalized_aliases": sorted(normalize_names(offer)),
            "normalized_city": fold_text(offer.get("city")),
            "normalized_address": normalize_address(offer.get("address")),
            "numbered_street": list(street) if street else None,
            "normalized_amenities": normalize_amenities(offer.get("amenities")),
            "normalized_room_category": fold_text(room.get("category")),
            "normalized_bed": normalize_bed(room.get("bed")),
            "normalized_room_amenities": normalize_amenities(room.get("amenities")),
            "occupancy": room.get("occupancy"),
        })
    else:
        base.update({
            "normalized_attraction": fold_text(offer.get("attraction")),
            "normalized_coverage": sorted(experience_coverage(offer)),
            "normalized_access": fold_text(offer.get("access")),
            "normalized_meal": fold_text(offer.get("meal")) if offer.get("meal") is not None else None,
            "normalized_equipment": sorted(
                folded for item in (offer.get("equipment") or []) if (folded := fold_text(item))
            ),
            "normalized_interests": sorted(
                folded for item in (offer.get("interests") or []) if (folded := fold_text(item))
            ),
            "transfers": offer.get("transfers"),
            "guide": offer.get("guide"),
            "duration_minutes": offer.get("duration_minutes"),
        })
    return base


def offer_destination(offer: dict) -> str:
    """Resolve canonical destination display name for an offer (defaults to Bali for legacy fixtures)."""
    dest = clean_text(offer.get("destination")) or clean_text(offer.get("city"))
    return dest if dest else "Bali"


@lru_cache(maxsize=65536)
def expand_hotel_abbrevs(text: str) -> str:
    return " ".join(HOTEL_ABBREV.get(tok, tok) for tok in fold_text(text).split())


@lru_cache(maxsize=65536)
def _text_sim_folded(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    seq = SequenceMatcher(None, a, b).ratio()
    ta, tb = set(a.split()), set(b.split())
    jaccard = len(ta & tb) / len(ta | tb) if (ta or tb) else 0.0
    return round(0.6 * seq + 0.4 * jaccard, 4)


def text_similarity(first: str | None, second: str | None) -> float:
    a, b = fold_text(first), fold_text(second)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return _text_sim_folded(a, b) if a <= b else _text_sim_folded(b, a)


def blocking_keys(offer: dict, kind: str, *, include_geo_neighbors: bool = False) -> set[str]:
    """Indexed destination-scoped keys for scalable candidate lookup (store cell; query 3x3 neighbor cells)."""
    keys: set[str] = set()
    dest = fold_text(offer_destination(offer)) or "bali"
    supplier = fold_text(offer.get("supplier"))
    coords = coordinates(offer)
    if include_geo_neighbors:
        keys |= {f"{dest}|{k}" for k in geo_neighbor_keys(coords)}
    else:
        cell_key = geo_cell_key(geo_cell(coords))
        if cell_key:
            keys.add(f"{dest}|{cell_key}")

    if kind == "hotel":
        for name in normalize_names(offer):
            keys.add(f"{dest}|name:{name}")
            expanded = expand_hotel_abbrevs(name)
            if expanded and expanded != name:
                keys.add(f"{dest}|name:{expanded}")
            for tok in distinctive_name_tokens(name, limit=2):
                keys.add(f"{dest}|tok:{tok}")
        prop_id = offer.get("supplier_property_id")
        if supplier and prop_id:
            keys.add(f"{dest}|supplier:{supplier}|{prop_id}")
        street = numbered_street(offer.get("address"))
        if street:
            keys.add(f"{dest}|street:{street[0]}|{street[1]}")
    else:
        from app.prism.sightseeing_parser import parse_sightseeing_offer

        parsed_exp = parse_sightseeing_offer(offer)
        attraction = fold_text(offer.get("attraction"))
        if attraction:
            keys.add(f"{dest}|attraction:{attraction}")
            for tok in distinctive_name_tokens(attraction, limit=2):
                keys.add(f"{dest}|atok:{tok}")
        if parsed_exp.canonical_attraction:
            keys.add(f"{dest}|exp_anchor:{parsed_exp.canonical_attraction}")
            for tok in parsed_exp.anchor_tokens[:2]:
                keys.add(f"{dest}|atok:{tok}")
        for covered in experience_coverage(offer):
            keys.add(f"{dest}|coverage:{covered}")
        prod_id = offer.get("supplier_product_id")
        if supplier and prod_id:
            keys.add(f"{dest}|supplier:{supplier}|{prod_id}")
    return keys


def identity_hash(offer: dict, kind: str) -> str:
    """Hash of identity-defining fields only. If unchanged on re-ingest, canonical match cannot change."""
    coords = coordinates(offer)
    if kind == "hotel":
        room = offer.get("room") if isinstance(offer.get("room"), dict) else {}
        payload = {
            "kind": "hotel",
            "supplier": fold_text(offer.get("supplier")),
            "supplier_property_id": offer.get("supplier_property_id"),
            "names": sorted(normalize_names(offer)),
            "destination": fold_text(offer.get("destination")),
            "city": fold_text(offer.get("city")),
            "address": normalize_address(offer.get("address")),
            "coords": list(coords) if coords else None,
            "room": {
                "category": fold_text(room.get("category")),
                "bed": normalize_bed(room.get("bed")),
                "occupancy": room.get("occupancy"),
                "size_sqm": room.get("size_sqm"),
            },
        }
    else:
        payload = {
            "kind": "experience",
            "supplier": fold_text(offer.get("supplier")),
            "supplier_product_id": offer.get("supplier_product_id"),
            "attraction": fold_text(offer.get("attraction")),
            "coverage": sorted(experience_coverage(offer)),
            "coords": list(coords) if coords else None,
            "transfers": offer.get("transfers"),
            "meal": fold_text(offer.get("meal")) if offer.get("meal") is not None else None,
            "guide": offer.get("guide"),
            "access": fold_text(offer.get("access")) if offer.get("access") is not None else None,
            "equipment": sorted(
                folded for item in (offer.get("equipment") or []) if (folded := fold_text(item))
            ),
            "duration_minutes": offer.get("duration_minutes"),
            "start_minute": offer.get("start_minute"),
            "end_minute": offer.get("end_minute"),
            "interests": sorted(
                folded for item in (offer.get("interests") or []) if (folded := fold_text(item))
            ),
        }
    return canonical_hash(payload)


def commercial_hash(offer: dict, kind: str) -> str:
    """Hash of commercial quote terms & availability (independent of property/product identity)."""
    payload = {
        "kind": kind,
        "currency": offer.get("currency"),
        "base_price": offer.get("base_price"),
        "taxes": offer.get("taxes"),
        "mandatory_fees": offer.get("mandatory_fees"),
        "total_price": offer.get("total_price"),
        "tax_inclusive": offer.get("tax_inclusive"),
        "fee_basis": offer.get("fee_basis"),
        "meal": offer.get("meal"),
        "cancellation": offer.get("cancellation"),
        "refundable": offer.get("refundable"),
        "payment": offer.get("payment"),
        "available": offer.get("available"),
        "verified_at": offer.get("verified_at"),
        "valid_from": offer.get("valid_from"),
        "valid_until": offer.get("valid_until"),
        "reliability": offer.get("reliability"),
        "quality": offer.get("quality"),
    }
    return canonical_hash(payload)


def offer_payload_hash(offer: dict) -> str:
    """Full canonical hash of a normalized offer dict (for exact unchanged-record detection)."""
    return canonical_hash(offer)
