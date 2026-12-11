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
  | `POST /api/auth/account/delete` | 10 per 60 s |

  Every request counts, successful or not. More limits, per account and per user, are in section M10.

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
The old password stops working, the new one works. All sessions stay valid. Unused reset tokens of the
user stop working (M10).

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
| `4429` | Too many open sockets for this user (M10). The client retries with backoff. |
| `1009` | A frame larger than 64 KiB. |

When a session ends (`POST /api/auth/logout`, `DELETE /api/sessions/{id}`, `POST /api/auth/password/reset`,
`POST /api/auth/account/delete`), every open socket of that session (or, for a reset or a deletion, of that user) is closed with `4401` before the HTTP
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

## M05 Contacts and personal dialogs

All routes are *auth*. `UserRef` as in M03. Order of checks: `401`, then `422` (body and query validation),
then the route's checks in the order listed.

### Concepts
- **Friendship** is symmetric: a pair of users is either friends or not (2.3.1).
- **Friend request** goes from one user to another, with optional text (2.3.2). It becomes a friendship only
  when the recipient accepts (2.3.3). At most one pending request exists per pair: if B already has a pending
  request to A and A sends one to B, the two users become friends at once (both asked).
- **User ban** is one-directional: A bans B (2.3.5). While either side has banned the other, the pair is
  *blocked*: no friend requests either way, no new personal messages, and their dialog is frozen. A ban ends
  the friendship and deletes pending requests between them, both ways. Unbanning does not restore the
  friendship. A ban also stops new room invitations from the banned user to the banning user (the banning user
  may still invite the banned one); invitations sent before the ban are not affected.
- **Dialog**: the personal chat of two users (2.5.1), on the same message model as rooms. It is addressed by
  the other participant's user id (the *peer*). It needs no creation: the first message creates it.
  Each side reads the whole history at any time, also after unfriending or a ban (frozen history stays
  visible). Writing (send, edit, delete) needs the pair to be friends and not blocked (2.3.5, 2.3.6).
  Dialogs have no admins: only a message's author may edit or delete it.

### Objects
- `Friend`: `{"user": UserRef, "since": str}` (`since` = when the friendship started).
- `FriendRequest`: `{"user": UserRef, "text": str, "created_at": str}`. `user` is the other side: the sender
  in `incoming`, the recipient in `outgoing`. `text` is `""` when none was given.
- `UserBan`: `{"user": UserRef, "created_at": str}` (a user the caller has banned).
- `Dialog`: `{"peer": UserRef, "state": "active" | "not_friends" | "blocked", "last_message_id": int | null}`.
  `state`: `blocked` if either side has banned the other, else `not_friends` if they are not friends, else
  `active`. Only `active` dialogs accept writes. `last_message_id`: id of the newest message, `null` if none.
- `Message`: as in M04. For a dialog message `room_id` is `null`.

### Field rules
- `username` (friend request target): matched case-insensitively; at most 64 characters, else `422`.
- `text` (friend request): optional, default `""`; trimmed first, then at most 500 characters; no control
  characters (Unicode Cc) other than `\n`; else `422`.
- `user_id` in bodies: integer >= 1, else `422`. Path ids: integer >= 1, else `422`.

### Friends and requests
#### `GET /api/friends`
`200` with `[Friend]`, ordered by username case-insensitively.

#### `DELETE /api/friends/{user_id}`
`204`. Ends the friendship for both sides (2.3.4). Their dialog stays readable (`not_friends`).
Errors: `404 friend_not_found`.

#### `GET /api/friend-requests`
`200` with `{"incoming": [FriendRequest], "outgoing": [FriendRequest]}`, each newest first.

#### `POST /api/friend-requests`
Body `{"username", "text"?}`. Sends a request (by username from anywhere in the UI, also from a room's member
list, 2.3.2). Errors, in this order: `404 user_not_found`, `409 cannot_target_self`, `403 blocked` (either side
has banned the other), `409 already_friends`.
- `201 {"status": "pending"}`: the request now exists (sending again while it is pending is a no-op that
  keeps the original text and time).
- `201 {"status": "friends"}`: the target had a pending request to the caller; both are now friends and that
  request is gone.

#### `POST /api/friend-requests/{user_id}/accept`
Accepts the incoming request from `user_id`. `204`; the two are friends and the request is gone.
Errors: `404 request_not_found`.

#### `DELETE /api/friend-requests/{user_id}`
`204`. Declines the incoming request from `user_id`, or cancels the caller's outgoing request to `user_id`
(whichever exists). Errors: `404 request_not_found`.

### User bans
#### `GET /api/user-bans`
`200` with `[UserBan]`: users the caller has banned, newest first.

#### `POST /api/user-bans`
Body `{"user_id"}`. `204`. Bans that user: ends the friendship and deletes pending requests between them, both
ways. Banning an already banned user is a no-op `204` (the original time stays).
Errors, in this order: `409 cannot_target_self`, `404 user_not_found`.

#### `DELETE /api/user-bans/{user_id}`
`204`. Removes the caller's ban of that user. They are not friends again. Errors: `404 ban_not_found`.

### Dialogs
In the routes below `{user_id}` is the peer. Checks first: `409 cannot_target_self` (peer is the caller),
then `404 user_not_found` (no such user).

#### `GET /api/dialogs`
`200` with `[Dialog]`: every dialog of the caller that has at least one message, newest activity first
(`last_message_id` descending). A dialog whose messages were all deleted is not listed.
Message ids come from one sequence shared by rooms and dialogs.

#### `GET /api/dialogs/{user_id}`
`200` with `Dialog` (also when no message exists yet: `last_message_id` is `null`).

#### `GET /api/dialogs/{user_id}/messages?before=&limit=`
`200` with `{"items": [Message], "has_more": bool}`, exactly like room history in M04 (same paging, same
validation). Allowed in every state (frozen history stays visible, 2.3.5). An empty page if no message exists.

#### `POST /api/dialogs/{user_id}/messages`
Body `{"text", "reply_to_id"?}` (field rules of M04). `201` with `Message`. Errors after the peer checks, in
this order: `403 blocked`, `403 not_friends`, `404 reply_not_found` (no message with that id in this dialog).

#### `PATCH /api/dialogs/{user_id}/messages/{message_id}`
Body `{"text"}`. `200` with `Message`. Errors after the peer checks, in this order: `403 blocked`,
`403 not_friends`, `404 message_not_found` (no such message in this dialog), `403 not_author`.

#### `DELETE /api/dialogs/{user_id}/messages/{message_id}`
`204`. Only the author may delete (no admins in dialogs). Errors as for `PATCH`.

### Room invitations (change to M03)
`POST /api/rooms/{id}/invitations` also fails with `403 blocked` when the invitee has banned the caller
(checked after `404 user_not_found`, before `409 already_member`).

### Consistency
A ban and a message send between the same two users cannot interleave: once a ban has committed, no message
from either of them to the other can commit (3.6). Friend requests, acceptance, removal and bans of one pair
are serialized, so concurrent requests cannot leave a friendship next to a ban.

### WebSocket frames (server -> client)
- `{"type": "contacts_changed"}`: a refetch hint, sent to both users after any change to their friend
  requests, friendship or bans (one user's ban list included). No data; the client refetches friends,
  requests, bans and dialog state. Goes to every open socket of both users; it may also be sent after a
  request that changed nothing (a repeated request or ban).
- Dialog messages use the M04 frames, sent to every open socket of both participants (the author's own tabs
  included), with an extra `peer_id`: the other participant *from the recipient's point of view*.
  - `{"type": "message_created", "message": Message, "peer_id": int}` (`message.room_id` is `null`)
  - `{"type": "message_updated", "message": Message, "peer_id": int}`
  - `{"type": "message_deleted", "room_id": null, "peer_id": int, "message_id": int}`
  Room frames are unchanged (no `peer_id`).

## M06 Attachments

All routes are *auth*. Order of checks: `401`, then `422` (form and path validation), then the route's checks
in the order listed. Uploads are `multipart/form-data` (the CSRF header rule applies as to every `POST`).

### Concepts
- A message may carry **one attachment** (a file or an image) next to its text (2.6.1). A message with an
  attachment may have empty text. Attachments work the same in rooms and dialogs (2.5.1).
- The attachment is created together with its message by one upload request; there is no separate "upload
  first, send later" step, so no unattached files exist.
- **Image**: a file whose content (not its name or declared type) is PNG, JPEG, GIF or WebP. Everything else
  is a **file** and is always offered as a download, never displayed by the browser.
- Limits (3.4): a file at most 20 MiB (20971520 bytes), an image at most 3 MiB (3145728 bytes). An image over
  3 MiB is refused, not stored as a file. Empty (0-byte) uploads are refused.
- **Access** (2.6.4, 2.6.5, 2.4.8): an attachment can be downloaded only by users who can read its chat now:
  current members of the room, or either participant of the dialog (also when the dialog is frozen). Losing
  room membership (leave, removal, ban) removes access at once, also for the uploader. The file stays stored.
- **Deletion**: deleting the message deletes its file. Deleting a room deletes all its files (2.4.6).

### Objects
- `Attachment`: `{"id": int, "filename": str, "size": int, "content_type": str, "is_image": bool,
  "comment": str}`. `filename` is the original file name (2.6.3) as described below. `size` in bytes.
  `content_type` is `image/png`, `image/jpeg`, `image/gif` or `image/webp` for images, else
  `application/octet-stream`. `comment` is `""` when none was given.
- `Message` (M04) gains `"attachment": Attachment | null`. Every endpoint and frame that returns a `Message`
  includes it (history pages, send, edit, `message_created`, `message_updated`).
- `ReplyRef` (M04) gains `"attachment_name": str | null`: the replied-to message's attachment file name, so a
  quote of a message without text can still be shown.

### Field rules (form fields)
- `file`: required, one file part. Missing: `422`.
- `text`: optional, default `""`. Same rules as M04 message text, except that it may be empty: a value that is
  empty or only whitespace is stored as `""`. Over 3072 bytes or with control characters: `422`.
- `comment`: optional, default `""`. Line endings `\r\n` and `\r` become `\n` (browsers send form text with
  `\r\n`), then trimmed; at most 500 characters; no control characters (Unicode Cc)
  other than `\n`; else `422`.
- `reply_to_id`: optional integer >= 1, else `422`.
- File name: taken from the part's `filename`. Anything up to the last `/` or `\` is dropped (some browsers
  send a path), control characters are removed, surrounding whitespace is trimmed, and the result is cut to
  255 characters. If nothing is left it becomes `file`. Otherwise kept exactly (any Unicode).

### `POST /api/rooms/{id}/attachments` (member)
Form fields above. `201` with `Message` (with `attachment`). Errors after validation, in this order:
`404 room_not_found`, `403 not_a_member` (as in M04), `422 empty_file`, `413 file_too_large`,
`413 image_too_large`, `404 reply_not_found`. The message is pushed with `message_created` like any message.

### `POST /api/dialogs/{user_id}/attachments`
Form fields above. `201` with `Message`. Errors after validation, in this order: `409 cannot_target_self`,
`404 user_not_found`, `403 blocked`, `403 not_friends`, `422 empty_file`, `413 file_too_large`,
`413 image_too_large`, `404 reply_not_found`.

### `GET /api/attachments/{id}`
`200` with the file's bytes. Headers:
- `Content-Type`: the attachment's `content_type`.
- `Content-Disposition`: `inline` for images, `attachment` for files, with the original file name
  (`filename*=UTF-8''...` when it is not plain ASCII).
- `Content-Security-Policy: default-src 'none'; sandbox`, `X-Content-Type-Options: nosniff`.
- `Cache-Control: private, no-cache` (a browser must ask again, so lost access takes effect).
Errors: `404 attachment_not_found` when the attachment does not exist *or* the caller may not read its chat
(the same answer, so ids do not reveal anything).

### Editing and deleting
- `PATCH` of a message (M04, M05) changes only its text and keeps the attachment; the text rule of M04 applies
  (it cannot be set to empty).
- `DELETE` of a message (M04, M05) also deletes its attachment and the stored file.

## M07 Unread indicators

All routes are *auth*. Order of checks: `401`, then `422` (body and path validation), then the route's checks
in the order listed.

### Concepts
- Each user has a **read marker** per chat: the id of the newest message they have read there. A message is
  **unread** for a user when its id is above their marker in that chat and someone else wrote it (one's own
  messages are never unread; messages of a deleted account count as someone else's).
- The unread count of a chat is the number of such messages, counted from the database, so messages sent while
  the user was offline are counted when they next open the application (2.5.6, 2.7.1). Counts are capped at
  `100` (meaning "100 or more"); the UI shows `99+` above 99.
- **Rooms**: the marker belongs to the membership. Joining a room (or rejoining after leaving or an unban) sets
  it to the room's newest message, so history from before joining is not unread. Losing membership removes it.
- **Dialogs**: each of the two users has a marker, starting before the first message, so every message from the
  peer is unread until the user opens the dialog. Markers survive unfriending and bans (the frozen history is
  still readable, and so are its unread messages).
- Deleted messages are not counted. Message ids come from one sequence for all chats (M05).
- **Clearing** (2.7.1): the client marks a chat read when the user opens it, and again for each new message
  that arrives while it is open. A marker only moves forward.

### Objects
- `UnreadCounts`: `{"rooms": [{"room_id": int, "count": int}], "dialogs": [{"peer_id": int, "count": int}]}`.
  Only chats with a count above 0 are listed. Rooms are the caller's current rooms; dialogs are the caller's
  dialogs (`peer_id` = the other participant).

### `GET /api/unread`
`200` with `UnreadCounts`.

### `POST /api/rooms/{id}/read` (member)
Body `{"message_id": int}` (>= 1, else `422`; need not exist). Sets the caller's marker in the room to
`message_id`, but never beyond the newest message *of that room* and never backwards (in an empty room it
stays where it is, so the first message will be unread). `200` with `{"count": int}`: the
caller's unread count in that room afterwards. Errors: `404 room_not_found`, `403 not_a_member` (as in M04).

### `POST /api/dialogs/{user_id}/read`
Body as above. Sets the caller's marker in the dialog with `user_id` the same way. `200` with `{"count": int}`.
Allowed in every dialog state (frozen dialogs too). When the two users have no dialog yet, nothing changes and
the count is `0`. Errors: `409 cannot_target_self`, `404 user_not_found`.

### WebSocket frames (server -> client)
- `{"type": "unread", "room_id": int | null, "peer_id": int | null, "count": int}`: sent after every `200` of
  `POST .../read` (also when the marker did not move, or the dialog does not exist yet) to every open socket of
  the calling *user* (all tabs and browsers, the calling tab included), so other tabs clear their indicator too. Exactly one of `room_id` and `peer_id` is set. `count` replaces the client's count for
  that chat.
- New messages need no extra frame: a client counts `message_created` frames from other authors for chats it
  is not showing, and refetches `GET /api/unread` after `ready` (frames sent while it was offline are lost) and
  after a `message_deleted` in a chat whose count is above 0.

## M08 Account deletion and consistency

### `POST /api/auth/account/delete` *auth*
Body `{"password": str}` (at most 128 characters, else `422`). Deletes the caller's account (2.1.5).
`204`, and clears the cookie. Errors, in this order: `401 not_authenticated`, `422`, `400 invalid_password`
(nothing changes). Rate limit: 10 per 60 s per IP, like the other password checks.

Effects, all in one transaction:
- **Account**: the user row is removed. The email and username are free again for a new registration. Every
  session of the user ends (the cookie of every browser stops working) and every open socket of the user is
  closed with `4401`, as after a password reset. Other users see the user go `offline`.
- **Owned rooms** are deleted exactly like `DELETE /api/rooms/{id}` (2.4.6): all their messages, attachments
  and stored files are deleted permanently; members get `room_removed` with `reason: "deleted"`, users with a
  pending invitation get `invitations_changed`.
- **Other rooms**: the membership (and with it any admin role) is removed (2.1.5). The user's messages there
  stay, with `author: null` (shown as "deleted user"); files they uploaded there stay downloadable for the
  room's members (2.6.5). Bans the user placed stay, with `banned_by: null`; invitations they sent stay, with
  `invited_by: null`. Bans *of* the user and invitations *to* the user are removed. Remaining members get
  `room_changed` for each such room.
- **Contacts**: friendships, friend requests (both directions) and user bans (both directions) are removed.
  **Personal dialogs** of the user are deleted with all their messages, attachments and stored files (a
  dialog has exactly two participants and cannot outlive one of them). Each other user affected by any of these
  gets `contacts_changed` (no `message_deleted` frames for the dialog's messages: the client refetches).
- Stored files are removed before the `204` is sent. An invitation the user sent stays usable by its invitee.
- Afterwards the user's id answers like an unknown user: `GET /api/dialogs/{id}` and friend requests by the old
  username give `404 user_not_found`, and the user is no longer listed among any room's members.

### Consistency (3.6)
- A request racing with an account deletion either completes before it (and its effects are then removed by
  the deletion, as above) or fails as if the account were already gone: `404 user_not_found` for contact and
  dialog requests that target the deleted user, `404 room_not_found` for requests on a room it owned. It never
  fails with `500`, and it never leaves a row that refers to the deleted account.
- A request racing with a room deletion or a ban fails with the same error it would get afterwards
  (`404 room_not_found`, `403 not_a_member`, `403 banned_from_room`), and an upload refused this way leaves no
  stored file behind.
- `POST /api/rooms/{id}/invitations` and a user ban between the inviter and the invitee are serialized: once a
  ban by the invitee has committed, no invitation from the banned user to them can commit (`403 blocked`).

## M10 Hardening

### Rate limits per account and per user
Same `429 {"detail": "rate_limited"}` with `Retry-After` as the per-IP limits. Each limit has its own counter;
every request counts, successful or not, including ones that then fail a business rule (`403`, `404`, `409`).
Checked after session authentication and validation (so a `401 not_authenticated` or a `422` does not count,
and a request refused by the limit changes nothing). For sign in, a wrong password (`401 invalid_credentials`)
does count: that is what the per-email limit is for.

| What | Key | Limit |
|---|---|---|
| `POST /api/auth/login` | the email in the body (lowercased) | 20 per 15 min, on top of the per-IP limit |
| Sending a message or an attachment, rooms and dialogs together (`POST /api/rooms/{id}/messages`, `POST /api/rooms/{id}/attachments`, `POST /api/dialogs/{user_id}/messages`, `POST /api/dialogs/{user_id}/attachments`) | the user | 120 per 60 s |
| `POST /api/rooms` | the user | 10 per 60 s |
| `POST /api/friend-requests` | the user | 30 per 60 s |
| `POST /api/rooms/{id}/invitations` | the user | 30 per 60 s |

### Password reset tokens
A successful `POST /api/auth/password/reset` or `POST /api/auth/password/change` makes every other reset token of
that user unusable (`400 invalid_or_expired_token`): an older reset mail cannot be used after the password was
set again.

### WebSocket
- At most 50 open sockets per user. A handshake beyond that is accepted and closed at once with `4429` (too many
  sockets); the sockets already open are not affected. The client retries with its usual backoff.
- An open socket whose session ends by expiry (30 days without use, see "Session lifetime") or is deleted in
  any other way is closed with `4401`. The server re-checks the session of every open socket every 5 minutes, so
  this happens within 5 minutes; sign-out, revocation, password reset and account deletion still close at once.

### API documentation
The generated OpenAPI pages (`/api/docs`, `/api/openapi.json`) are off by default (`404`). Set `API_DOCS=true`
to turn them on in development. `docs/api.md` is the contract either way.


## S01 Jabber (XMPP), stretch, branch `next`

XMPP clients connect to Prosody (ADR 0006), not to these endpoints. The backend serves Prosody's sign-in
checks on an internal path and the admin screens on `/api`.

### Internal endpoints (Prosody only)
Under `/internal/xmpp`, **not** under `/api`: nginx does not proxy them, so they are reachable only on the
compose network. Every request must carry `X-Internal-Secret: <XMPP_INTERNAL_SECRET>` (compared in
constant time); otherwise `403 {"detail": "forbidden"}`, checked before anything else. No CSRF header and
no cookie.

- `POST /internal/xmpp/auth` body `{"username": str, "password": str, "ip": str | null}`. The username is
  the XMPP local part (Prosody lowercases it); it is matched case-insensitively against chat usernames.
  `ip` is the Jabber client's address (at most 64 characters; Prosody always sends it).
  `200 {"user_id": int}` when the password is right; Prosody keeps the id per username and deletes the
  stored Jabber data of a name whose id changed (a deleted account's name registered again).
  `401 invalid_credentials` for an unknown user or a wrong password (same answer, same timing).
  Limits, `429 rate_limited` beyond: 20 attempts per 15 minutes per lowercased username (every attempt
  counts; its own counter, separate from the web sign-in's); and per `ip`, 20 *failed* attempts per
  5 minutes block that address (successful sign-ins do not count, so many users behind one address are
  fine). `422` when a field is missing, not a string, or too long (128; `ip` 64).
- `POST /internal/xmpp/user-exists` body `{"username": str}`. `200 {}` when a chat user with that
  username (case-insensitive) exists, else `404 user_not_found`.
- `POST /internal/xmpp/may-contact` body `{"sender": str, "recipient": str}` (S02a): XMPP local parts,
  matched case-insensitively against chat usernames (each a string of at most 128 characters, else `422`).
  `200 {"allowed": false}` when both are chat users and either has banned the other (user-to-user ban,
  2.3.5), in either direction. Otherwise `200 {"allowed": true}`: no ban, the same user on both sides, or
  either name is not a chat user (nobody to ban; Prosody handles unknown recipients itself). Friendship
  is not required (2.3.6 is not applied over XMPP, ADR 0006). Not rate limited: Prosody asks once per
  stanza between two chat accounts.

The backend also calls Prosody (`POST :5280/chat_admin/end-user {"username", "purge"}`, same secret, best
effort, after the commit): on account deletion it closes the user's Jabber sessions and deletes their Jabber
data; after a password reset, which signs out every browser, it closes the Jabber sessions too. A password
change keeps other sessions (as in M01), Jabber ones included.
After every successful `POST /api/user-bans` (S02a, a repeated ban included) it calls `POST :5280/chat_admin/ban
{"a": banner, "b": banned}` (usernames, best effort, in the background): Prosody removes each user from the
other's Jabber contact list, as the ban ends the friendship. The endpoint calls
`app.state.xmpp_admin.ban(banner_username, banned_username)` with the names as registered; that method
lowercases them, as `end_user` does, and never raises. Unbanning restores nothing on either side.

### `GET /api/xmpp` (auth)
How to connect with a Jabber client:
`{"domain": str, "jid": str, "client_host": str, "client_port": int, "is_admin": bool}`. `jid` is the
lowercased username, `@`, domain. `is_admin` is true when the user is a site admin.

Site admins are the usernames listed in the setting `SITE_ADMINS` (comma separated, case-insensitive;
dev default `admin`). The chat has no other site-wide role; room roles are unrelated.

### `GET /api/admin/xmpp/status` (auth, site admin)
`403 not_admin` for other users. `503 xmpp_unavailable` when the XMPP server cannot be reached or answers
with an error. `200`:
```json
{
  "domain": "chat-a.test", "started_at": "ISO", "now": "ISO",
  "clients": [{"jid": "alice@chat-a.test/phone", "ip": "172.18.0.1" | null, "secure": true,
               "connected_at": "ISO" | null, "idle": false}],
  "servers": [{"direction": "in" | "out", "remote": "chat-b.test", "secure": true,
               "authenticated": true, "connected_at": "ISO" | null}],
  "traffic": [{"remote": "chat-b.test", "stanzas_in": 0, "stanzas_out": 0, "messages_in": 0,
               "messages_out": 0, "bytes_in": 0, "bytes_out": 0, "connections_in": 0,
               "connections_out": 0, "last_activity": "ISO" | null}]
}
```
`clients`: one row per connected client resource. `servers`: server-to-server connections. `traffic`:
counters per remote domain since the XMPP server started. The backend fetches it from Prosody
(`app.state.xmpp_admin.status()`, which returns the dict or raises `app.xmpp.XmppUnavailable`).
