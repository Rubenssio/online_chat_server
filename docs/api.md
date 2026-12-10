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

## M02 Realtime and presence (WebSocket)

One WebSocket per browser tab at `/ws` (same origin as the UI; nginx proxies it). All frames are JSON text
objects with a `"type"` field. Unknown fields are ignored.

### Handshake
- Auth: the `chat_session` cookie, checked the same way as for HTTP (missing, unknown or expired session
  fails). Opening a socket counts as using the session (refreshes its last-used time).
- Origin: browsers always send `Origin` on WebSocket handshakes and do not apply CORS to them, so the server
  checks it (cross-site WebSocket hijacking). Allowed: no `Origin` header at all (non-browser clients),
  an `Origin` whose host and port equal the request's `Host` header, or the origin of `PUBLIC_URL`.
- Failures: the server accepts the socket, sends nothing, and closes it at once with
  `4403` (origin not allowed; checked first) or `4401` (not authenticated).
- On success the first frame is `ready` (below).

### Close codes sent by the server
| Code | Meaning |
|---|---|
| `4401` | Not authenticated, or the session ended: signed out, revoked on the sessions screen, or all sessions ended by a password reset. The client should treat the user as signed out and not reconnect. |
| `4403` | `Origin` not allowed. |
| `1009` | A frame larger than 64 KiB. |

When a session ends (`POST /api/auth/logout`, `DELETE /api/sessions/{id}`, `POST /api/auth/password/reset`),
every open socket of that session (or, for a reset, of that user) is closed with `4401` before the HTTP
response is sent. Sockets of other sessions are not affected.

### Client -> server
| Frame | Meaning |
|---|---|
| `{"type": "activity"}` | The user interacted with this tab (pointer, key, wheel, touch, focus). Clients send it on interaction, at most once every 5 seconds per tab. |
| `{"type": "ping"}` | Answered with `{"type": "pong"}`. |

Anything else (not JSON, not an object, unknown `type`) is answered with
`{"type": "error", "detail": "bad_message"}`; the socket stays open.

### Server -> client
- `{"type": "ready", "user_id": int, "presence": [{"user_id": int, "status": "online" | "afk"}, ...]}`:
  first frame after a successful handshake. `user_id` is the signed-in user. `presence` lists every user
  who is not offline at that moment, the user themself included (so it is never empty). A user not in the
  list is offline.
- `{"type": "presence", "user_id": int, "status": "online" | "afk" | "offline"}`: a user's status changed.
  Sent to every open socket of every signed-in user (the user's own other tabs included), only when the
  status actually changes. The socket whose opening caused a change does not get this frame; its `ready`
  already shows the new state.

### Presence rules (2.2.1-2.2.3)
- A socket (tab) is *active* when it opened or sent `activity` within the last `PRESENCE_AFK_SECONDS`
  (setting, default 60); otherwise it is *idle*.
- A user is `online` if at least one of their sockets is active, `afk` if they have sockets and all are
  idle, `offline` if they have no open socket.
- The change to `afk` is sent within 1 second after the last active socket crosses the limit. `activity` on
  any socket of an `afk` user makes them `online` at once. Closing the last socket makes them `offline` at
  once. A socket that dies without closing is detected by protocol pings within about 40 seconds.
- Presence is visible to every signed-in user: it is shown in room member lists and contact lists, and
  public rooms already show their members to anyone.

## M03 Rooms

### Objects
- `UserRef`: `{"id": int, "username": str}`.
- `Room`: `{"id": int, "name": str, "description": str, "visibility": "public" | "private",
  "owner": UserRef, "member_count": int, "created_at": str, "my_role": "owner" | "admin" | "member" | null}`.
  `my_role` is the caller's role, `null` when the caller is not a member.
- `Member`: `{"id": int, "username": str, "role": "owner" | "admin" | "member", "joined_at": str}`
  (`id` is the user id).
- `Ban`: `{"user": UserRef, "banned_by": UserRef | null, "created_at": str}` (`banned_by` is `null` if that
  account no longer exists).
- `Invitation`: `{"room": {"id", "name", "description"}, "invited_by": UserRef | null, "created_at": str}`.

### Field rules
- `name`: trimmed; 3 to 64 characters; no control or invisible format characters (Unicode Cc, Cf). Unique case-insensitively (`General` and
  `general` cannot both exist); stored and shown as typed.
- `description`: trimmed; at most 500 characters; may be empty (default `""`).
- `visibility`: `"public"` (default) or `"private"`.

### Roles and permissions
Every room has exactly one owner, who is always a member and always an admin (2.4.7). Roles are `owner`,
`admin`, `member`. All routes below are *auth*. Checks, in this order:
1. Room exists and is visible to the caller, else `404 room_not_found`. A public room is visible to every
   signed-in user. A private room is visible only to its members; to anyone else it does not exist (404),
   except to a user with a pending invitation, who may `join` it.
2. Caller's role is sufficient, else `403 not_a_member` (caller is not a member at all), `403 not_admin`
   or `403 not_owner` (member without the needed role).
3. Route-specific checks, in the order listed under each route.

A user with a pending invitation still gets `404` from `GET /api/rooms/{id}`; the invitation itself shows
the room's name and description. Lengths count characters, not bytes. Name order is case-insensitive.

| Action | Who |
|---|---|
| View room, catalog entry | public: anyone; private: members |
| List members | members |
| Invite (private rooms only) | members |
| Make admin, remove admin status (not from the owner) | admins |
| Remove member / ban a non-admin, view bans, unban | admins |
| Remove or ban an admin | owner |
| Edit name, description, visibility; delete room | owner |

Removing a member is a ban (2.4.8): the user leaves the room and cannot rejoin until unbanned.
Losing membership (leave, removal, ban) also removes admin status. Membership, bans, invitations and roles
change in one transaction per request, with the room row locked, so concurrent requests cannot leave a
banned member or a member-less owner.

### `POST /api/rooms`
Body `{"name", "description"?, "visibility"?}`. `201` with `Room`; the caller is the owner (`my_role:
"owner"`, `member_count: 1`). Errors: `409 room_name_taken`, `422`.

### `GET /api/rooms?q=&limit=&offset=`
Public catalog (2.4.3): `200` with `{"items": [Room], "total": int}`. Only public rooms, never private ones.
`q` (optional, at most 100 characters): case-insensitive substring match on name or description
(`%` and `_` are literal). Order: `member_count` descending, then name. `limit` 1-100 (default 50),
`offset` >= 0 (default 0). `total` counts all matches.

### `GET /api/rooms/mine`
`200` with `[Room]`: every room the caller is a member of (public and private), ordered by name
case-insensitively.

### `GET /api/rooms/{id}`
`200` with `Room`. Visibility rules above.

### `PATCH /api/rooms/{id}` (owner)
Body: any of `{"name", "description", "visibility"}`. `200` with `Room`. Errors: `409 room_name_taken`,
`403 not_owner`, `422`. Changing only the case of the room's own name is allowed. Making a room private keeps its members; making it public keeps pending invitations
(they work like a join).

### `DELETE /api/rooms/{id}` (owner)
`204`. Deletes the room with its memberships, bans and invitations (messages and files too, from M04/M06).

### `POST /api/rooms/{id}/join`
`200` with `Room`. Public room: joins unless banned (`403 banned_from_room`). Private room: joins only with
a pending invitation, which is used up; without one the room is not visible (`404 room_not_found`). A banned
user cannot hold an invitation. Joining a room one is already a member of is a no-op `200`.

### `POST /api/rooms/{id}/leave` (member)
`204`. Errors: `409 owner_cannot_leave` (2.4.5: the owner can only delete the room), `403 not_a_member`.

### `GET /api/rooms/{id}/members` (member)
`200` with `[Member]`: owner first, then admins, then members, each group by username case-insensitively.

### `DELETE /api/rooms/{id}/members/{user_id}` (admin; owner for an admin target)
`204`. Removes the member and bans them (`banned_by` = caller). Errors, in this order:
`409 cannot_target_self` (use leave), `403 cannot_target_owner`, `404 member_not_found`, `403 not_owner`
(caller is an admin, target is an admin).

### `GET /api/rooms/{id}/bans` (admin)
`200` with `[Ban]`, newest first.

### `POST /api/rooms/{id}/bans` (admin; owner for an admin target)
Body `{"user_id": int}`. `204`. Bans any existing user, member or not; a member is removed from the room;
a pending invitation is deleted. Banning a banned user is a no-op `204` (the original `banned_by` stays).
Errors, in this order: `409 cannot_target_self`, `403 cannot_target_owner`, `404 user_not_found`, `403 not_owner`.

### `DELETE /api/rooms/{id}/bans/{user_id}` (admin)
`204`. Unbans; the user may join again (public) or be invited again (private). They are not re-added.
Errors: `404 ban_not_found`.

### `PUT /api/rooms/{id}/admins/{user_id}` (admin)
`204`. Makes a member an admin; no-op if already one. Errors: `404 member_not_found`.

### `DELETE /api/rooms/{id}/admins/{user_id}` (admin)
`204`. Removes admin status; no-op if the member is not an admin. An admin may remove their own status.
Errors: `404 member_not_found`, `403 cannot_target_owner`.

### `POST /api/rooms/{id}/invitations` (member, private room)
Body `{"username"}` (matched case-insensitively; at most 64 characters, else `422`). `204`; inviting an already-invited user is a no-op.
Errors: `409 room_not_private`, `404 user_not_found`, `409 already_member`, `409 user_banned`.

### `GET /api/invitations`
`200` with `[Invitation]`: the caller's pending invitations, newest first.

### `DELETE /api/invitations/{room_id}`
`204`. Declines the caller's invitation to that room. Errors: `404 invitation_not_found`.
Accepting is `POST /api/rooms/{id}/join`.

### WebSocket frames (server -> client)
Hints to refetch; they carry no room data, so nothing leaks to a socket whose user lost access.
- `{"type": "room_changed", "room_id": int}`: sent to every member of the room (after the change) when its
  members, roles, bans or settings change.
- `{"type": "room_removed", "room_id": int, "reason": "left" | "banned" | "deleted"}`: sent to every user
  who lost membership: to the leaver's own tabs, to a removed or banned member, to all members of a deleted
  room. The client drops the room from its lists and leaves the room view.
- `{"type": "invitations_changed"}`: sent to a user when they get an invitation or one of theirs goes away
  (joined, declined, banned, room deleted).

## M04 Room messaging

### Objects
- `Message`: `{"id": int, "room_id": int, "author": UserRef | null, "text": str, "created_at": str,
  "edited_at": str | null, "reply_to": ReplyRef | null}`. `author` is `null` if that account no longer
  exists. `edited_at` is set on the first edit and updated on every later one (the UI shows "edited").
- `ReplyRef`: `{"id": int, "author": UserRef | null, "text": str}`: the replied-to message as it is now
  (its current text after edits). `reply_to` is `null` for a message that is not a reply, and also when the
  replied-to message has been deleted.

Message ids increase over time. Chronological order is id order, everywhere.

### Field rules
- `text`: line endings `\r\n` and `\r` are turned into `\n`; then it must contain at least one
  non-whitespace character and be at most 3072 bytes in UTF-8 (3 KB, 2.5.2). Multiline text and any Unicode
  (emoji, including zero-width joiner sequences) are allowed; control characters (Unicode Cc) other than
  `\n` and `\t` are not. Stored and returned exactly as sent after the line-ending change (not trimmed).
  Violations: `422`.
  "Whitespace" is Unicode whitespace (`str.isspace`); invisible format characters such as U+200B are not
  whitespace, so they count as content.
- `reply_to_id`: optional `int` or `null`.

### Permissions and check order
All routes are *auth* (`401` comes first). Request bodies and query parameters are validated next (`422`), then the room checks of M03 in the same
order: `404 room_not_found` (missing, or private and caller not a member), `403 not_a_member` (reading and
writing need membership, also in public rooms), then the route's own checks. A user who loses membership
(leave, removal, ban, room deletion) loses access to the room's messages at once (2.4.8).

| Action | Who |
|---|---|
| Read history, send, reply | members |
| Edit a message | its author, while a member |
| Delete a message | its author while a member, or any room admin (owner included), for any message in the room |

### `GET /api/rooms/{id}/messages?before=&limit=` (member)
`200` with `{"items": [Message], "has_more": bool}`. `items` are in chronological order (oldest first).
Without `before`: the newest `limit` messages. With `before` (a message id, need not exist): the newest
`limit` messages with `id < before`. `has_more` is true when older messages exist beyond the returned ones.
`before` must be at least 1 and `limit` 1-100 (default 50), else `422`. Members see the whole history of
the room, including messages from before they joined. Keyset paging: stays fast with any amount of history (3.2, 3.3).

### `POST /api/rooms/{id}/messages` (member)
Body `{"text", "reply_to_id"?}`. `201` with `Message`. Errors after the room checks:
`404 reply_not_found` (no message with that id in this room).

### `PATCH /api/rooms/{id}/messages/{message_id}` (author)
Body `{"text"}`. `200` with `Message` (`edited_at` set, also when the text is unchanged). Errors after the room checks, in this order:
`404 message_not_found` (no such message in this room), `403 not_author`.

### `DELETE /api/rooms/{id}/messages/{message_id}` (author or admin)
`204`. Deletes the message permanently. Replies to it stay; their `reply_to` becomes `null`. Errors after
the room checks, in this order: `404 message_not_found`, `403 not_author` (caller is neither the author nor
an admin).

Deleting a room deletes all its messages (2.4.6).

### WebSocket frames (server -> client)
Sent after the change is committed, to every open socket of every user who is a member of the room at that
moment (the acting user's own tabs included). Unlike the M03 hints these carry data, so they go only to
current members. Users without an open socket get nothing; they load history over HTTP when they next open
the room (2.5.6).
- `{"type": "message_created", "message": Message}`
- `{"type": "message_updated", "message": Message}`: after an edit. Clients also update the quote in loaded
  replies to that message.
- `{"type": "message_deleted", "room_id": int, "message_id": int}`. Clients also drop the quote from
  loaded replies to that message.

Clients may receive frames out of id order (two senders at once) and should place messages by id. A frame
for a message the client already has (its own send) replaces it. Frames sent while a socket was down are
lost; after `ready` the client reloads the newest page.
