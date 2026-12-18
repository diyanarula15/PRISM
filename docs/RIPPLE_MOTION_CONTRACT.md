# Ripple motion integration contract

Extend the existing PRISM frontend only; preserve backend computation and existing styles.

File ownership: change-set agent owns `frontend/src/features/prism/rippleChanges.js` and `rippleChanges.test.js`; motion agent owns `RippleMotion.jsx`, `RippleMotion.css`, `RippleMotion.test.jsx`; intro agent owns `scene/choreography.js` and `choreography.test.js`. Integrator owns existing store, drawer, plan, demo, renderer/lifecycle, integration tests and docs. No overlapping edits.

`buildRippleChangeSet(before, after, preferences = {})` returns `{changes: RippleChange[], metrics: {[metricKey]: RippleChange}, hotelChanged:boolean, activityIds:string[], affectedCount:number, summary:string}`. Change is `{key,category,previousValue,nextValue,delta?:number,direction:'increase'|'decrease'|'changed',affectedEntityIds:string[],severity:'info'|'positive'|'warning'}`. Metric keys accommodation/activities/transport/total/travel_minutes/fit_score and optional budget_remaining/mandatory_fees. Integer INR, 0.01 score tolerance; null never becomes zero. Detect stable offer/room/rate/terms, activity inclusion/removal, schedule day/start/end/order, per-activity travel/cost, availability and feasibility/violations. No array-position comparison. Summary deterministic and concise. Count distinct changed visible parts (hotel, metrics, each activity and feasibility), never hardcoded.

Motion component exports from `RippleMotion.jsx`:
- `RippleWave({origin:{x,y}|null, runId})`: fixed, non-interactive concentric accent rings; cleans up, reduced-motion no expanding rings.
- `AnimatedMetric({from,to,format,runId,animate=true,delay=0})`: animate finite numeric changes with requestAnimationFrame, cancel stale work, exact final backend value, static null or reduced-motion values. Return inline span with tabular numerals.
- `RippleImpact({before,after,changes,origin,runId})`: use `changes` as returned above; compact changed metric tiles using existing `prismFormat.js` formats; arrow, previous/updated/delta, meaningful labels and concise summary. Keep unchanged values out. Use actual changes only; no success animation for identical state. Render rings via RippleWave. Feasibility/conflicts stay visible. No new library/colors.

Integrator starts preview motion only after backend response; applies remain feasible-only. On Apply it keeps a transient motion snapshot and reuses the same set to highlight only changed main itinerary components and animate affected totals. Reset/navigation/superseding selections cancel overlays and counters. Deeper exact table/explanations stay available in details. A selector/DOM anchor derives origins from actual clicked controls, not screen constants. All effects finish under two seconds and respect reduced motion.
