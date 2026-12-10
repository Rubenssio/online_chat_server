# 0002. Authentication with server-side sessions in an HttpOnly cookie

Status: accepted (2026-12-10, planning session, logged as would-have-asked)

## Context
Requirement 2.2.4 needs a list of active sessions with browser/IP and the ability to log out any one of
them. 2.1.3 and 3.5 need login that survives a browser restart, and sign-out that affects only the
current browser.

## Decision
Sessions are rows in the database. The browser holds an opaque random token in an `HttpOnly`,
`SameSite=Lax` cookie (`Secure` when served over HTTPS); the DB stores only a hash of it. Passwords are
hashed with argon2. No JWT. Cookie auth gets CSRF protection, and auth endpoints get rate limits.

## Consequences
- Revoking a session is a row delete, effective immediately, also for open WebSockets.
- Every authenticated request costs one indexed lookup; fine at 300 users.
- Details (token length, expiry, CSRF scheme) are fixed in M01 and recorded in the decisions log.
