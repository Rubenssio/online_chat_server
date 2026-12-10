# Traceability: requirement ID -> tests

Every requirement ID in `docs/requirements.md` needs at least one test. Milestones add rows here.

| Requirement | Tests | Milestone |
|---|---|---|
| 7 (buildable with `docker compose up`) | CI job `compose` in `.github/workflows/ci.yml`; `backend/tests/test_health.py`; `frontend/src/components/HealthStatus.test.tsx` | M00 |
