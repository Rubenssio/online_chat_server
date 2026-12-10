# 0003. Frontend: React, TypeScript, Vite, MUI, served by nginx on one origin

Status: accepted (2026-12-10, owner decision)

## Context
The UI is a classic three-column chat with modal admin dialogs and must be accessible. Cookie auth
works best when the UI and the API share one origin (no CORS, `SameSite` cookies just work).

## Decision
React with strict TypeScript, built by Vite, components from Material UI (good ARIA defaults).
Vitest and Testing Library for unit tests; Playwright (Node image, in Docker) for end-to-end tests.
In Docker, nginx serves the built SPA and proxies `/api/` and `/ws` to the backend. The app is one URL:
http://localhost:3080. In local dev, Vite's dev server proxies the same paths.

## Consequences
- No CORS configuration; cookies are first-party.
- nginx sets security headers (CSP, nosniff, frame denial) for static files; the backend sets the basic
  ones itself as well, and nginx hides the backend copies to avoid duplicates.
- Upload size limit must be set in nginx (`client_max_body_size`) as well as in the backend.
