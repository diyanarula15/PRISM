# PRISM locked implementation contract

Local opt-in sample mode, mounted into the existing Hud preference/package slots. Existing planner, data and routes remain intact. All amounts are whole INR. No live inventory or reservation claims. Ground holiday only (flights and meals outside inclusions excluded), days minus one hotel nights. Dates priced from deterministic fixtures, not live quotes.

## File ownership

- Inventory agent: `backend/app/prism/inventory.py`, `backend/app/prism/matching.py`, `data/prism/bali.json`, `backend/tests/test_prism_matching.py` only.
- Planning agent: `backend/app/prism/planning.py`, `backend/tests/test_prism_planning.py` only.
- Frontend agent: all `frontend/src/features/prism/*` only.
- Integrator: schemas, API routes, main.py, App.jsx, branding, integration tests, docs and scripts.

## Inventory interface (plain JSON dictionaries)

`load_inventory() -> dict` returns `{hotels: [...], experiences: [...]}` from separate JSON fixture. `hotel_groups(inventory) -> list[dict]`; `experience_groups(inventory) -> list[dict]`. `compare_hotels(a,b) -> {merge:bool, confidence:float, evidence:list[str]}`; `room_compatible(a,b) -> bool`; `classify_experiences(a,b) -> {classification: str, evidence:list[str]}`. Classification strings: `equivalent`, `different_inclusions`, `related`, `different`.

Each hotel listing represents one bookable rate: `id`, `supplier`, `supplier_property_id`, `name`, `aliases:list[str]`, `address`, `lat`, `lng`, `quality:0..5`, `amenities:list[str]`, `room:{name,category,occupancy,bed,size_sqm,amenities}`, `base_price:int|null`, `taxes:int|null`, `mandatory_fees:int|null`, `total_price:int|null` (per room per night), `currency:'INR'`, `meal`, `cancellation:str|null`, `refundable:bool|null`, `payment:str|null`, `available:bool`, `verified_at:str|null`, `reliability:0..1|null`. Unknown total never eligible. Missing info is null, never manufactured.

Each experience listing: `id`, `supplier`, `supplier_product_id`, `name`, `description`, `attraction`, `lat`, `lng`, `duration_minutes:int`, `start_minute:int`, `end_minute:int` (latest finish window), `transfers:bool`, `meal:str|null`, `guide:bool`, `access:str`, `equipment:list[str]`, `interests:list[str]`, `quality:0..5`, `base_price`, `taxes`, `mandatory_fees`, `total_price` (per adult), `currency`, `cancellation`, `refundable`, `payment`, `available`, `verified_at`, `reliability`. Include `day_hint:int` (zero-based day within 4-day baseline); planner may assign to other days during optimization. Optional `catalog_id` links existing inventory; `included_attractions:list[str]` includes primary attraction and other admission coverage, allowing duplicate coverage checks independent of uncertain inclusion equivalence.

Hotel groups: `{id,name,offers:[original listing with room_group_id added],confidence,evidence}`; experience groups: `{id,name,offers:[listing],confidence,evidence,relations:[{offer_id,classification,evidence}]}`. Equivalent core attraction may be shown together, but classify inclusions per offer and never call bundles identical.

## Planning interface

`discover(preferences:dict, inventory:dict) -> dict`
`evaluate(preferences:dict, selection:dict, inventory:dict) -> plan dict`
`ripple(request:dict, inventory:dict) -> dict`

Use typed request defaults from schemas. Selection is `{hotel_offer_id,experience_offer_ids,locked_offer_ids:[]}`. Locks are offer ids, enforced by ripple/reoptimization. Unknown ids or malformed references raise ValueError, never 500.

Plan: `{id,label,selection,hotel:listing,experiences:[listing],schedule:[{day:int,date:str,events:[{offer_id,name,start_minute,end_minute,travel_minutes,transport_cost}]}],metrics:{accommodation,activities,transport,total,travel_minutes,fit_score},feasible:bool,violations:list[str],score_breakdown:dict[str,float],explanations:list[str]}`. Schedule days are one-based. Metrics and corresponding deltas may be null when required data is unavailable; never replace unknown with zero. Hotel occupancy obeyed (may use ceil(adults/occupancy) rooms). Budget and schedule hard constraints; low-fit never makes an infeasible plan bookable. Transport estimates explicitly based on Haversine road uplift, speed, round trips and per-km cost. Missing coordinates must not silently become zero travel. Reuse safe existing time/money helpers where practical; retain existing full flight/constraint optimizer untouched, document ground-demo scope.

Discovery response: `{demo:true,disclaimer:str,preferences:dict,hotel_groups:list,experience_groups:list,plans:[plan],recommended:plan|null,diagnostics:list[str]}`. Only feasible plans in plans, up to three distinct selections, labeled Budget Optimized/Balanced/Experience First. Full candidate enumeration acceptable with documented cap. Ranked offers may have `score`, `score_breakdown`, `explanations` added without mutating fixtures.

Ripple response: `{before:plan,after:plan,delta:{accommodation,activities,transport,total,travel_minutes,fit_score},explanations:list[str],alternatives:[plan]}`. Always show the actual attempted change and its conflicts, do not silently swap requested choice; eligible alternatives preserve locks. Delta = after minus before. Explanations derived from these values.

## HTTP interface

- `GET /api/prism/demo` -> discover(default preferences); reset is fresh fetch, no state persisted.
- `POST /api/prism/discover` body Preferences -> discovery response.
- `POST /api/prism/ripple` body RippleRequest -> ripple response.
- HTTP errors `{message:str}` with 422 for invalid selection/request.

## Frontend exports

`PrismSearch` and `PrismResults` named exports from `frontend/src/features/prism/PrismDemo.jsx`; these share agent-owned state/api modules. App mounts them into existing Hud slots only in `?demo=prism` mode, with nav link to return to original planner. PrismSearch uses existing planner/field/btn classes, PrismResults package/timeline/drawer styles. All supplier/ripple details live in same journey. Opening X-Ray, selecting eligible rate/hotel/activity, previewing actual before/after then applying only feasible updates, resetting, error/retry and loading supported. Locks exposed or clearly handled. No network mock outside tests. Existing `request()` API helper used.

## Verification

Agents use local test mocks for sibling modules (planning can inject plain fixture dictionaries), run own tests and report commands, results, assumptions, limitations. Integrator reviews and runs full suites, build and HTTP/UI end-to-end checks.
