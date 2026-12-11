# Frontend (React + TypeScript + Vite + MUI)

The why and the gotchas.

- Call the API with relative paths (`/api/...`, `/ws`). nginx (Docker) and Vite's dev proxy both route
  them to the backend, so the app is one origin and cookies are first-party. Never hard-code hosts.
- TypeScript is strict with `noUncheckedIndexedAccess`; no `any`. Validate JSON from the network
  (type guards) instead of casting.
- Accessibility is a requirement: label every control, keep keyboard use complete, visible focus,
  `role="status"`/`aria-live` for things that change on their own (incoming messages, presence).
- Vitest runs with `globals: false`: import `describe/it/expect/vi` from `vitest`, and call `cleanup()`
  in `afterEach` (Testing Library cannot auto-register it without globals).
- nginx config lives in `nginx.conf`. A `location` with its own `add_header` drops the server-level
  headers, so such blocks `include` `security-headers.conf` again. Edit headers only in that file.
- File downloads (`/api/attachments/...`) carry two CSP headers: nginx's and the backend's stricter
  `default-src 'none'; sandbox`. Browsers enforce both, so the stricter one wins; that is intended.
- Pages are lazy-loaded (`React.lazy` in `App.tsx`), and `vite.config.ts` splits `mui` and `vendor` chunks.
  Unit tests wait up to 3 s in `findBy*` (`src/test/setup.ts`) because the first lazy import is slow in jsdom.
- Wide vs narrow layout is `useMediaQuery(theme.breakpoints.down("md"))`. jsdom has no `matchMedia`, so
  unit tests see the wide layout; stub `matchMedia` to test the narrow one (see `layout.test.tsx`).
- Focus rings come from the theme (`main.tsx`): keep them when restyling buttons, links or inputs.
- End-to-end tests use Playwright in Docker (`mcr.microsoft.com/playwright:<ver>-noble`) against
  `http://web/` on the compose network; see the Commands section in the root CLAUDE.md.
- `src/test/setup.ts` installs `FakeWebSocket` (`src/test/fakeWebSocket.ts`) globally, so no test opens a
  real socket. Drive it with `FakeWebSocket.latest().serverSend(...)` / `serverClose(code)` inside `act`.
- To test a reconnect in a real browser, route the socket with Playwright's `page.routeWebSocket` (close it, refuse
  new ones, then let them through); see `e2e/s02c-reconnect.mjs`. The send limit is 120 messages a minute.
- The CSP has no `'unsafe-eval'`, so Playwright's `page.waitForFunction` fails against the real app. In
  e2e scripts poll with `page.evaluate` from Node instead.
- Server pushes about rooms are refetch hints. Listen with `useRealtime().subscribe(listener)` and refetch
  through the API; also refetch on `ready` (sent after every reconnect), because hints sent while the socket
  was down are lost.
- Unread (`src/unread/`): a chat is "read" only while `ChatView` is mounted *and* the tab is visible
  (`document.visibilityState`). Tests that need a hidden tab spy on that getter. Inside a room the rooms list is
  a collapsed accordion, so its links are not in the accessibility tree; assert on the Rooms header total.
- The code is not Prettier-formatted (lines run to about 120 columns; ESLint does not format). Never run Prettier
  on a file: it rewraps everything and hides the real diff.
- `useChatMessages` passes every fetched page through `freshen`: a page fetched before a deletion or edit that
  arrived by frame must not bring the old copy back. Edits win by `edited_at`, deletions by remembered id.
  The remembered edits are cleared when a reload starts: frames lost while offline make them possibly stale.
- `ChatView` keeps the reader's place itself (`keepPlace`): at the bottom it follows new messages; scrolled up it
  remembers the first visible messages' offsets (after every scroll and layout) and restores them after any
  change to the list, and on resize of the list (late images). Browser `overflow-anchor` is off so the two never
  fight. e2e `s02f-anchor.mjs` checks it in a real browser (runs only when named).
