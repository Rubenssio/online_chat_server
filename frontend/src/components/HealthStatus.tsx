import { useEffect, useState } from "react";

import { Box, Typography } from "@mui/material";

type Health = { status: string; database: string };
type State = { kind: "loading" } | { kind: "ok"; health: Health } | { kind: "unavailable" };

function isHealth(value: unknown): value is Health {
  return (
    typeof value === "object" &&
    value !== null &&
    typeof (value as Record<string, unknown>).status === "string" &&
    typeof (value as Record<string, unknown>).database === "string"
  );
}

/** Shows whether the backend and its database are reachable, using GET /api/health. */
export function HealthStatus() {
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    let cancelled = false;
    async function check() {
      try {
        const response = await fetch("/api/health");
        const body: unknown = response.ok ? await response.json() : null;
        if (!cancelled) {
          setState(isHealth(body) ? { kind: "ok", health: body } : { kind: "unavailable" });
        }
      } catch {
        if (!cancelled) setState({ kind: "unavailable" });
      }
    }
    void check();
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <Box role="status" aria-live="polite">
      {state.kind === "loading" && <Typography>Checking backend…</Typography>}
      {state.kind === "unavailable" && <Typography color="error">Backend: unavailable</Typography>}
      {state.kind === "ok" && (
        <>
          <Typography>Backend: {state.health.status}</Typography>
          <Typography>Database: {state.health.database}</Typography>
        </>
      )}
    </Box>
  );
}
