# Personalizing Wanderline trip options

The standard comparison picks winners for total price, travel time and hotel stars. A single city can win all three even when the budget covers a longer route. **Personalize** on the trip results page runs another search over the destination's available routes. The trip dates, travelers, departure, budget and original objective come from the displayed results. Changes to the form in the background do not change that trip.

For a six-night Japan trip, try **Backpacking**, **2 cities**, **Kiyomizu-dera** and **Value**. Every result must include Kyoto and a scheduled visit to Kiyomizu-dera. **Explore trip** saves the chosen itinerary. **Back to all options** restores the search and its choices. To return to the ordinary comparison, open **Personalize**, choose **Reset to defaults**, then **Find trips**.

## Search rules

| Choice | Effect |
|---|---|
| Balanced | Favors roughly one city per three nights. With all other controls at their defaults the ordinary comparison runs. |
| Backpacking | Prefers the most cities possible, then lower total cost. Optional second visits must be free. |
| Relaxed | Prefers fewer cities and skips optional extra visits. |
| Exact city count | Overrides the style's city count preference. The upper bound uses the destination's city count and minimum nights per city. Flights and transfers may narrow it further. |
| Must-visit | One catalog attraction in the destination. The planner checks possible dates, opening times and transfer conflicts, then fills the remaining days and includes admission in the total. |
| Value | Favors low total cost for that pace. Paid optional second visits are omitted. No hotel star minimum applies. |
| Hostels only | Every stay must have the word “Hostel” in the property name. The catalog has no hostel type field. This does not guarantee a dorm bed. |
| Comfort | Every property must have a known rating of at least four hotel stars. |

The planner compares up to three distinct ordered routes within budget. It prefers same-day airport pickup where available and retries unrestricted transfers if the first pass finds no match. Balanced trips can add visits within the remaining budget. A minimum-cost search restricts extra visits to free ones. Every offered itinerary passes the initial package validator. The comparison applies to this search only. A later deliberate itinerary edit can change those choices.

## API and state

`POST /api/package-options` takes the existing fields plus an optional `preferences` object, for example

```json
{
  "departure": "BLR", "country": "Japan", "start_date": "2027-04-10",
  "nights": 6, "adults": 2, "child_ages": [], "budget": 350000,
  "preferences": {
    "style": "BACKPACKING", "city_count": 2,
    "must_visit_id": "ATT-KYO-001", "stay": "VALUE"
  }
}
```

Styles are `BALANCED`, `BACKPACKING` and `RELAXED`. Stays are `ANY`, `VALUE`, `HOSTEL` and `COMFORT`. A null city count or attraction ID leaves that choice open. The default object and omitted preferences share a cache entry. Successful searches return `personalization` with `max_cities`, `hostel_cities`, `attractions` and the normalized `applied` choices or null. Each search gets a fresh ID even on cache hits.

Invalid choices and unmatched requirements return HTTP 422 with `INVALID_PREFERENCES` or `NO_PREFERENCE_MATCH`. An interrupted comparison with no validated option returns HTTP 503 with `SEARCH_INCOMPLETE`. Partial results disclose the limit. Failed refinements keep the prior cards and the draft. Closing the dialog cancels the browser request. Late responses cannot replace a newer trip. Preferences stay with the search and no traveler profile is stored.

The focused regression cases live in `backend/tests/test_trip_personalization.py`, `frontend/src/features/package-options/PackageOptions.test.jsx` and `frontend/src/features/quick-request/ItineraryConcierge.test.jsx`.
