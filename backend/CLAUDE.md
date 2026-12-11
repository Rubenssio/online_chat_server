# Backend (FastAPI)

The why and the gotchas. Structure is in `docs/architecture.md`.

- All HTTP routes live under `/api` (prefix set in `app/main.py`). nginx proxies `/api/` unchanged.
- Settings come only from env vars via `app.config.get_settings()` (cached). Every setting needs a dev
  default that works inside Compose; add it to `.env.example` too.
- Use the `get_session` dependency for DB access; never create engines in request code.
- New models: put them in `app/models/` and import the module in `app/models/__init__.py`, or Alembic's
  autogenerate will not see them. Generate migrations inside Docker (the sandbox cannot reach the db):
  `docker compose -f <abs>/compose.yaml --profile test run --rm backend-test alembic revision --autogenerate -m "..."`.
  Review the generated file; autogenerate misses some things (server defaults, enum changes).
- Alembic's `env.py` calls `asyncio.run`; inside async tests call `command.upgrade` via `asyncio.to_thread`.
- Tests use a real PostgreSQL database `<db>_test`, created on first run by `tests/conftest.py`, which also
  overrides `DATABASE_URL` before the app is imported. Do not import `app.*` at the top of conftest above
  that override.
- Errors: never log secrets, tokens, passwords or cookies.
- pyright runs in strict mode. Prefer precise types over `# pyright: ignore`; if one is needed, say why.
- One uvicorn process only (ADR 0004). Do not add `--workers`.
- WebSocket tests: open sockets with `tests.helpers.open_ws(app, client)` inside the test body. The httpx-ws
  transport runs an anyio task group that must be entered and exited in the same task, so it cannot live
  in a pytest fixture (teardown fails with "exit cancel scope in a different task").
- Realtime hub (`app/realtime.py`): keep state changes and the frames they send synchronous (no `await`
  between them); that is what keeps frame order consistent. Never `await` a client socket from a hub
  method; queue with `Connection.send`.
- Anything that ends a session must also call `app.state.realtime.end_sessions(...)` / `end_user(...)`.
- Rooms (`app/api/rooms.py`): any request that changes membership, roles, bans or invitations must load the
  room with `load_room(..., lock=True)` (row lock) before checking anything, or concurrent requests can break
  the ban/membership rules. Send WebSocket hints only after `commit()`, and never put room data in them.
- Contacts and dialogs: anything that changes the relation of two users must call
  `lock_pair(db, x, y)` (exclusive) before reading anything; dialog writes call `lock_pair(..., shared=True)`
  and check the pair state after it. Pairs are stored smaller id first (`ordered(x, y)`).
- Messages: every query on `messages` must be confined to one chat (`Message.room_id == ...` or
  `Message.dialog_id == ...`); the helpers in `app/api/messages.py` take that condition as `chat`.
- Attachments: anything that deletes messages (message, room, account deletion) must collect the
  `Attachment.storage_key`s *before* the delete and call `FileStore.delete(keys)` *after* the commit. Never
  build a file path from user input; only `FileStore.path(key)`.
- Uploads: `UploadFile` arrives fully spooled; copy it with `FileStore.save` (thread pool), never read it all
  into memory. Tests set `UPLOAD_DIR` to a temp directory in `conftest.py`.
- SQLAlchemy does not correlate through a subquery used in FROM (`select ... from (select ... limit n)`): the
  inner select silently adds the outer table to its FROM (a cross join). Use `.correlate_except(Model)` and
  check the compiled SQL (see `unread_count` in `app/api/unread.py`).
- Anything that adds a room member must set `last_read_id` to the room's newest message id (M07), or the
  whole history counts as unread for them.
- Account deletion (M08): any request that inserts a row referring to *another* user (contacts, dialog sends,
  invitations, room bans) must call `hold_users(db, ...)` after its room/pair lock and before the insert, and
  answer `404 user_not_found` when it returns False. Otherwise a concurrent account deletion turns the insert
  into a foreign-key 500. Lock order: room rows, pair lock, user rows.
  Rows that refer to the caller and make them a member or owner (join, room creation) hold the caller's own
  row the same way and answer `401 not_authenticated`; account deletion rereads the rooms after locking the
  user row and starts over if the list grew (S02h).
- Jabber (S01, ADR 0006): `/internal/xmpp/*` is for Prosody only. Keep it outside `/api` (nginx must not
  proxy it) and keep the secret check as a router dependency, so it runs before body validation.
  Prosody's JSON encoder writes an empty list as `{}`; normalize before validating its answers.
- Rate limits (M10): per-IP limits are a route dependency (`rate_limit(...)`); per-user and per-account limits
  call `ratelimit.enforce(limiter, RULE, key)` as the first line of the endpoint body, so requests that fail
  auth or validation do not count. Tests that create many rooms, requests or messages as one user must stay
  under those limits (spread the work over several users).
