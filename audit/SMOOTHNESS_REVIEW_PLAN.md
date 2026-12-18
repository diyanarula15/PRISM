# Follow-up reliability and flow review

Review the current source rather than relying on earlier test totals. Fix reproducible defects, preserve existing UI/backend semantics, and add regressions for meaningful failures. Existing worktree changes and user data must remain intact. All persistence tests use disposable databases; no real purchases, external messages or dependency metadata submissions.

## Exclusive ownership

- Legacy frontend auditor: `frontend/src/state/*`, `frontend/src/features/*` except `prism/`, `DateField.jsx` and its test, `format.js`, and `NavActions.jsx`; legacy feature subfolders (atlas, price-landscape, package-options, reservations, quick-request, saved-trips); frontend service modules except `apiClient.js`; `audit/SMOOTHNESS_LEGACY_FRONTEND.md`.
- Backend auditor: `backend/app/*` excluding `app/prism/*` and `routes/prism.py`; new `backend/tests/test_followup_backend.py` and focused existing backend tests excluding PRISM-specific tests; `audit/SMOOTHNESS_BACKEND.md`.
- PRISM/motion auditor: `frontend/src/features/prism/*`, `frontend/src/scene/*`, `audit/SMOOTHNESS_PRISM_MOTION.md`.
- Integrator: application shell/Hud/navigation, DateField/format/apiClient shared modules, `backend/app/prism/*`, `routes/prism.py`, PRISM backend tests, browser scripts and final consolidated report.

Shared API/type interfaces in `docs/PRISM_CONTRACT.md` and `docs/RIPPLE_MOTION_CONTRACT.md` stay stable. Coordinate cross-owner changes before editing. Each agent tests independently with local fixtures/mocks, reports exact failures/fixes/results and leaves final browser integration to the integrator. No speculative redesign, new service or authentication system.
