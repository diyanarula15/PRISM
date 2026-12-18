# Independent verification work allocation

This audit verifies source and behavior afresh; prior implementation reports are not test evidence.

- Data/API auditor owns `audit/DATABASE_AUDIT.md`, `audit/API_AUDIT.md`, `backend/tests/test_audit_data.py`, and focused fixes in `backend/app/db.py`, `backend/app/repositories/*`, `backend/app/routes/prism.py`, `backend/app/prism/schemas.py`, `backend/app/prism/inventory.py`. No changes to production data or confirmation requests. Disposable databases only.
- Algorithm auditor owns `audit/ALGORITHM_AUDIT.md`, `audit/matching_evaluation.json`, `audit/algorithm_measurements.json`, `backend/tests/test_audit_algorithms.py`, `scripts/audit_algorithms.py`, and focused fixes in `backend/app/prism/matching.py`, `backend/app/prism/planning.py`, or original optimizer modules if proven defective. No data/API/frontend edits.
- Frontend auditor owns `audit/DEMO_READINESS.md`, `audit/KNOWN_LIMITATIONS.md`, `frontend/src/features/prism/*`, `scripts/prism_browser_smoke.mjs`, and `scripts/audit_browser.mjs`. No backend, app-shell or other audit-report edits.
- Integrator owns `audit/IMPLEMENTATION_AUDIT.md`, `audit/ARCHITECTURE.md`, `audit/TEST_RESULTS.md`, root integration, test execution logs, security/dependency checks and other audit artifacts.

Interfaces remain those in `docs/PRISM_CONTRACT.md`. Fix verified defects only. Coordinate contract changes through the integrator. Report every executed command and outcome, including failures and environment limits. Measure timings and labeled accuracy from reproducible inputs, never invent numbers. New tests must challenge behavior, not copy implementation assertions.
