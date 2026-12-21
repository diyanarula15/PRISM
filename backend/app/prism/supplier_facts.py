"""Normalize static details from anonymized sightseeing search responses."""

import html
import re

from app.prism.normalize import clean_text, fold_text
from app.prism.static_facts import extract_static_facts

# Narrow allowlist of the two public photo paths in the feed. No credentials,
# query strings, alternate ports or redirects through arbitrary user URLs.
_IMAGE = re.compile(r"https://(?:cdn\.getyourguide\.com/img|media-cdn\.tripadvisor\.com/media)/"
                    r"(?:[a-zA-Z0-9_-][a-zA-Z0-9_.-]*/)*[a-zA-Z0-9_-]+\.(?:jpe?g|png|webp)")
_DURATION = re.compile(r"(?:(\d{1,5})\s*(?:h|hrs?|hours?)\s*)?(?:(\d{1,5})\s*(?:mins?|minutes?))?", re.I)

# Keep the full supplier taxonomy alongside a small set of shared listing facets.
_CATEGORY = {
    "museum_visit": r"museums?|galleries|exhibitions",
    "theme_park": r"theme (?:amusement )?parks?|disney parks?",
    "family_activity": r"family|theme parks?|theme amusement parks?|children|kids|water parks?|zoos?|aquariums?",
    "food_experience": r"food|culinary|tastings?|dining|dinner|wine|cooking|gastronomy",
    "heritage": r"history|historical|heritage|unesco|archaeology|castles?|palaces?",
    "day_trip": r"day trips?|full day tours?|shore excursions?",
    "adventure": r"adventure|sports?|4wd|atv|safaris?|sandboarding|dune bashing|ziplining",
    "nature_excursion": r"nature|wildlife|safaris?|marine life|national parks?|outdoor activities",
    "evening_entertainment": r"night|nightlife|shows?|musicals|concerts?|theater|theatre",
    "cultural_tour": r"cultural|culture|architecture|landmarks|art|religious",
    "shopping": r"shopping|malls?|souks?|markets?|bazaars?",
    "wellness": r"wellness|spas?|massage|yoga",
}
_CATEGORIES = [(key, re.compile(rf"\b(?:{values})\b")) for key, values in _CATEGORY.items()]

_TRANSFER = re.compile(r"\b(?:pick ?up(?! (?:your tickets?|tickets?|some|souvenirs?|a map))|transfers?|picked up|hotel transportation)\b")
_GUIDE = re.compile(r"\b(?:guided|guides?)\b")
_MEAL = re.compile(r"\b(?:breakfast|lunch|dinner|brunch|meals?)\b")
_NEGATIVE = re.compile(r"\b(?:no|without|not included|not provided|excludes?|excluded|own expense|own cost|self guided|unguided)\b")
# Keep phrases like “BBQ dinner without transfers” and “pickup at no extra
# cost” from treating one qualification as a denial of the entire package.
_CLAUSES = re.compile(r"\b(?=without |no |excluding |excludes? )")
_CONDITIONAL = re.compile(
    r"\b(?:optional|(?:extra|additional) (?:fee|cost|charge)|if|depending on|depending upon|as selected"
    r"|upgrade|available separately|can be purchased|surcharge|upon request|on request|with or without)\b"
)


def _text(value):
    # The client also renders these as text nodes, never raw markup.
    text = html.unescape(clean_text(value) or "")
    text = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", text, flags=re.I | re.S)
    text = re.sub(r"<(?:br\s*/?|/p)>", "\n", text, flags=re.I)
    return re.sub(r"<[^>]*>|[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text).strip()


def _lines(value):
    return [label for part in re.split(r"[\r\n|•]+", _text(value)) if (label := part.strip(" -\t"))]


def _duration(text):
    # A 90–150 minute tour cannot satisfy an "up to two hours" request.
    parts = re.split(r"\s*[-–—]\s*", text)
    if len(parts) > 2:
        return None
    minutes = []
    for part in parts:
        match = _DURATION.fullmatch(part)
        if not match:
            return None
        h, m = match.groups()
        total = 60 * int(h or 0) + int(m or 0)
        if not total:
            return None
        minutes.append(total)
    return max(minutes)


def _evidence(pattern, included, excluded, prose):
    """Give structured supplier fields precedence over title or promotional copy."""
    def relevant(line):
        if pattern is _GUIDE and re.search(r"\b(?:audio|tips?|gratuities|guidebook|guide book)\b", line):
            return False
        if pattern is _MEAL and re.search(r"\b(?:lunch break|time for lunch|dinner time|before dinner|after dinner)\b", line):
            return False
        return pattern.search(line)

    def evidence(lines):
        return [clause for line in lines if relevant(line)
                for clause in _CLAUSES.split(line.replace("with or without", "optional")) if relevant(clause)]

    if any(relevant(line) for line in excluded):
        return False, []
    claims = evidence(included) or evidence(prose)
    if any(_CONDITIONAL.search(line) for line in claims):
        return None, []
    if any(_NEGATIVE.search(line) for line in claims):
        return False, []
    return (True if claims else None), claims


def facts(row: dict) -> dict:
    """Return only stated, filterable details. Refundability alone gives no free-cancellation guarantee."""
    summary = _text(row.get("TourSummary"))
    description = _text(row.get("TourDescription"))
    highlights = _lines(row.get("Highlights"))
    inclusions = _lines(row.get("Inclusions"))
    exclusions = _lines(row.get("Exclusions"))
    included, excluded = list(map(fold_text, inclusions)), list(map(fold_text, exclusions))
    # Supplier B has no inclusion fields. Keep negation and optionality local to
    # the sentence containing the claim, rather than scanning an entire itinerary.
    prose = list(map(fold_text, [_text(row.get("SightseeingName")), *highlights, *re.split(r"[.!?\n]+", summary)]))
    types = [s.strip() for s in row.get("SightseeingTypes") or [] if clean_text(s)]
    labels = list(map(fold_text, types))
    guide_claims = prose + (["guided tours"] if "guided tours" in labels else [])
    guided, guide_lines = _evidence(_GUIDE, included, excluded, guide_claims)
    transfer, _ = _evidence(_TRANSFER, included, excluded, prose)
    meal, meal_lines = _evidence(_MEAL, included, excluded, prose)
    # Reuse the PRISM affirmative guide-language parser. A restaurant name,
    # a driver or an audio recording does not establish a guide's languages.
    languages = set()
    for line in guide_lines:
        line = re.sub(r"\b(?:professional|local|expert|licensed|private|certified|live)\b", "", line)
        line = line.replace("driver guide", "guide")
        line = re.sub(r"\bguided tours in\b", "guided tour in", line)
        languages.update(extract_static_facts({"name": line})["languages"])
    meals = sorted(set(_MEAL.findall(" ".join(meal_lines))) - {"meal", "meals"})
    taxonomy = " | ".join(labels)
    categories = [key for key, pattern in _CATEGORIES if pattern.search(taxonomy)]
    images = list(dict.fromkeys(url for url in row.get("ImageList") or []
                                if isinstance(url, str) and _IMAGE.fullmatch(url)))[:4]
    duration = next((_text(d.get("TotalDuration")) for d in row.get("DurationDescription") or []
                     if isinstance(d, dict) and d.get("TotalDuration")), "")
    return {
        "duration_minutes": _duration(duration), "duration_text": duration,
        "guided": guided, "transfer": transfer, "meal": meal, "meals": meals, "languages": sorted(languages),
        "categories": categories, "types": types, "images": images,
        "summary": summary, "description": description, "highlights": highlights,
        "inclusions": inclusions, "exclusions": exclusions,
    }
