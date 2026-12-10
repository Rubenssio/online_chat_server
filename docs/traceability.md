# Traceability: requirement ID -> tests

Every requirement ID in `docs/requirements.md` needs at least one test. Milestones add rows here.

| Requirement | Tests | Milestone |
|---|---|---|
| 7 (buildable with `docker compose up`) | CI job `compose` in `.github/workflows/ci.yml`; `backend/tests/test_health.py`; `frontend/src/components/HealthStatus.test.tsx` | M00 |
| 2.1.1 Registration | `backend/tests/test_m01_auth.py` (`test_2_1_1_*`); `frontend/src/pages/auth.test.tsx` (register); e2e `frontend/e2e/m01-accounts.mjs` | M01 |
| 2.1.2 Registration rules | `test_m01_auth.py` (`test_2_1_2_*`: unique email/username, immutable username, no verification); `auth.test.tsx`; e2e | M01 |
| 2.1.3 Authentication | `test_m01_auth.py` (`test_2_1_3_*`: sign in, sign out current only, persistent cookie, CSRF, rate limit); `auth.test.tsx` (sign in); e2e | M01 |
| 2.1.4 Password management | `backend/tests/test_m01_password.py` (`test_2_1_4_*`: change, forgot, reset); `test_m01_internals.py::test_2_1_4_passwords_are_stored_as_argon2_hashes`; `auth.test.tsx`; e2e (reset through Mailpit) | M01 |
| 2.2.4 Active sessions | `backend/tests/test_m01_sessions.py` (`test_2_2_4_*`); `test_m01_internals.py::test_2_2_4_browser_label`; `auth.test.tsx` (sessions); e2e | M01 |
| 3.5 Session behavior | `test_m01_internals.py::test_3_5_session_expires_only_after_ttl_without_use`; `test_m01_sessions.py::test_3_5_*`; `test_m01_auth.py` persistent-cookie tests | M01 |
