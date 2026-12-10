# Follow-ups

Non-blocking review findings and ideas, to pick up in a later milestone. Newest at the bottom.
Format: `- [Mxx] finding (source: PR #n)`.
- [M10] Disable `/api/docs` and `/api/openapi.json` through a setting before public hosting (source: PR #2).
- [M10] Consider pinning GitHub Actions by commit SHA (source: PR #2).
- [M10] Root CLAUDE.md Commands use this machine's absolute path; fine for the builder, but say so for
  other contributors or use a placeholder (source: PR #2).
- [M09] Move nginx security headers into one `include` file; they are repeated in 3 locations (source: PR #2).
- [M10] Bump GitHub Actions (checkout, setup-node, setup-uv) to releases that run on Node 24; CI warns that Node 20 is deprecated (source: CI on dev).
