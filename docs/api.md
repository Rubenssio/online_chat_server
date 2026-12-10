# HTTP API contract

All routes are under `/api`. Bodies are JSON. Milestones append sections here.

## Conventions

- **Errors**: `{"detail": "<code>"}` with a stable snake_case code. Request validation errors are FastAPI's
  standard `422` (`detail` is a list).
- **Auth**: an opaque session token in the cookie `chat_session` (`HttpOnly`, `SameSite=Lax`, `Path=/`,
  `Secure` when the setting `COOKIE_SECURE=true`). Endpoints marked *auth* return `401 {"detail":
  "not_authenticated"}` without a valid session.
- **CSRF**: every `POST`, `PUT`, `PATCH` and `DELETE` under `/api` must carry the header
  `X-CSRF-Protection: 1`, otherwise `403 {"detail": "csrf_check_failed"}`. This check runs before
  anything else, including authentication and validation. Browsers cannot send a custom header cross-site
  without a CORS preflight, which the API never allows.
- **Rate limits** (per client IP, fixed window, in memory): when exceeded, `429 {"detail": "rate_limited"}`
  with a `Retry-After` header (seconds).

  | Endpoint | Limit |
  |---|---|
  | `POST /api/auth/register` | 10 per 60 s |
  | `POST /api/auth/login` | 10 per 60 s |
  | `POST /api/auth/password/forgot` | 5 per 15 min |
  | `POST /api/auth/password/reset` | 10 per 60 s |
  | `POST /api/auth/password/change` | 10 per 60 s |

  Every request counts, successful or not.

## M01 Accounts and sessions

`User` object: `{"id": int, "email": str, "username": str, "created_at": str (ISO 8601)}`.

Field rules:
- `email`: trimmed and lowercased; at most 254 characters; one `@` with a non-empty local part and a
  domain containing a dot; no whitespace. Unique (case-insensitive, since it is lowercased).
- `username`: 3 to 32 characters from `A-Z a-z 0-9 _ . -`. Unique case-insensitively (`Alice` and
  `alice` cannot both exist); stored and shown as typed. Immutable: no endpoint changes it.
- `password`: 8 to 128 characters. Stored only as an argon2 hash.

### `POST /api/auth/register`
Body `{"email", "username", "password"}`. `201` with `User`, and signs the new user in (sets the cookie,
persistent). Errors: `409 email_taken`, `409 username_taken`, `422` invalid fields.

### `POST /api/auth/login`
Body `{"email", "password", "remember": bool = true}`. `200` with `User`, sets the cookie.
`remember=true`: cookie has `Max-Age` (session lifetime, 30 days). `remember=false`: cookie without
`Max-Age`/`Expires` (ends when the browser closes). Email is matched case-insensitively.
Errors: `401 invalid_credentials` (same for unknown email and wrong password).
Each login creates a new, separate session.

### `POST /api/auth/logout` *auth*
`204`. Deletes the current session only and clears the cookie. Other sessions of the user stay valid.

### `GET /api/auth/me` *auth*
`200` with `User`.

### `POST /api/auth/password/change` *auth*
Body `{"current_password", "new_password"}`. `204`. Errors: `400 invalid_current_password`, `422`.
The old password stops working, the new one works. All sessions stay valid.

### `POST /api/auth/password/forgot`
Body `{"email"}`. Always `202 {"dev_mailbox_url": str | null}`, whether or not the email is registered
(no account enumeration). `dev_mailbox_url` is the setting `DEV_MAILBOX_URL` (default
`http://localhost:8025`, empty = `null`), shown by the UI as "where to find the mail".
For a registered email, sends one mail to that address whose text body contains the link
`{PUBLIC_URL}/reset-password?token=<token>` (`PUBLIC_URL` default `http://localhost:3080`).
The token is valid for 1 hour and for one use. The database stores only its hash.

### `POST /api/auth/password/reset`
Body `{"token", "new_password"}`. `204`. Sets the new password and signs out **all** sessions of that
user (account recovery assumes the account may be compromised). Errors: `400 invalid_or_expired_token`
(unknown, used or expired token), `422`.

### `GET /api/sessions` *auth*
`200` with a list of the user's active sessions, newest first:
`{"id": int, "browser": str, "user_agent": str, "ip": str | null, "created_at": str, "last_seen_at": str,
"current": bool}`. `browser` is a short label such as `"Chrome on Windows"`, `"Firefox on Linux"`,
`"Safari on macOS"`, or `"Unknown browser"`. `current` is true for the session making the request.

### `DELETE /api/sessions/{id}` *auth*
`204`. Revokes that session: its cookie stops working at once. Revoking the current session also clears
the cookie. `404 session_not_found` if it does not exist or belongs to another user.

### Session lifetime
A session expires 30 days after it was last used (`SESSION_TTL_DAYS`). There is no inactivity logout
shorter than that (3.5). For `remember=true` sessions the cookie is re-sent with a fresh `Max-Age` when the
server refreshes the last-used time (at most once a minute), so the browser's expiry slides too.
