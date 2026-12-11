import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router";

import {
  Alert,
  Button,
  Chip,
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Typography,
} from "@mui/material";

import { apiRequest, errorMessage } from "../api/client";
import { isSessionList, type SessionInfo } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { ChatLayout } from "../components/ChatLayout";
import { usePageTitle } from "../components/usePageTitle";

function formatTime(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}

/** Active sessions with browser and IP; sign out any one of them (2.2.4). */
export function SessionsPage() {
  usePageTitle("Sessions");
  const { markSignedOut } = useAuth();
  const navigate = useNavigate();
  const [sessions, setSessions] = useState<SessionInfo[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const body = await apiRequest("GET", "/api/sessions");
      if (!isSessionList(body)) throw new Error("bad response");
      setSessions(body);
    } catch (err) {
      setError(errorMessage(err));
    }
  }, []);

  useEffect(() => {
    // Fetch on mount; the state updates happen after the request, not synchronously.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  async function revoke(session: SessionInfo) {
    setError(null);
    setNotice(null);
    try {
      await apiRequest("DELETE", `/api/sessions/${session.id}`);
    } catch (err) {
      setError(errorMessage(err));
      return;
    }
    if (session.current) {
      markSignedOut();
      void navigate("/signin");
      return;
    }
    setNotice(`Signed out ${session.browser}.`);
    await load();
  }

  return (
    <ChatLayout>
      <Paper sx={{ p: 3 }}>
        <Typography variant="h5" component="h1" gutterBottom>
          Active sessions
        </Typography>
        <Typography sx={{ mb: 2 }}>
          Every browser where you are signed in. Signing out one session does not affect the others.
        </Typography>
        <div role="status" aria-live="polite">
          {notice && (
            <Alert severity="success" sx={{ mb: 2 }}>
              {notice}
            </Alert>
          )}
        </div>
        {error && (
          <Alert severity="error" role="alert" sx={{ mb: 2 }}>
            {error}
          </Alert>
        )}
        {sessions === null && !error && <Typography>Loading sessions…</Typography>}
        {sessions && (
          <TableContainer>
            <Table aria-label="Active sessions">
              <TableHead>
                <TableRow>
                  <TableCell>Browser</TableCell>
                  <TableCell>IP address</TableCell>
                  <TableCell>Signed in</TableCell>
                  <TableCell>Last active</TableCell>
                  <TableCell>Actions</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {sessions.map((s) => (
                  <TableRow key={s.id}>
                    <TableCell title={s.user_agent}>
                      {s.browser} {s.current && <Chip size="small" color="primary" label="This browser" />}
                    </TableCell>
                    <TableCell>{s.ip ?? "unknown"}</TableCell>
                    <TableCell>{formatTime(s.created_at)}</TableCell>
                    <TableCell>{formatTime(s.last_seen_at)}</TableCell>
                    <TableCell>
                      <Button
                        size="small"
                        variant="outlined"
                        onClick={() => void revoke(s)}
                        aria-label={`Sign out ${s.browser}${s.current ? " (this browser)" : ""}, IP ${s.ip ?? "unknown"}`}
                      >
                        Sign out
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        )}
      </Paper>
    </ChatLayout>
  );
}
