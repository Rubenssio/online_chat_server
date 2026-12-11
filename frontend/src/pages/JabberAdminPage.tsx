import { useCallback, useEffect, useRef, useState } from "react";

import {
  Alert,
  Box,
  Button,
  Chip,
  Paper,
  Stack,
  Tab,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Tabs,
  Typography,
} from "@mui/material";

import { ApiError, errorMessage } from "../api/client";
import { fetchXmppStatus, type XmppStatus } from "../api/xmpp";
import { ChatLayout } from "../components/ChatLayout";
import { usePageTitle } from "../components/usePageTitle";
import { rates, type Rate } from "../xmpp/rates";

const REFRESH_MS = 5000;

function formatTime(iso: string | null): string {
  if (!iso) return "unknown";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}

function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

function Connections({ status }: { status: XmppStatus }) {
  return (
    <Stack spacing={3}>
      <Box>
        <Typography variant="h6" component="h2" gutterBottom>
          Jabber clients ({status.clients.length})
        </Typography>
        {status.clients.length === 0 ? (
          <Typography>No Jabber clients are connected.</Typography>
        ) : (
          <TableContainer>
            <Table size="small" aria-label="Connected Jabber clients">
              <TableHead>
                <TableRow>
                  <TableCell>JID / resource</TableCell>
                  <TableCell>IP address</TableCell>
                  <TableCell>Encrypted</TableCell>
                  <TableCell>Connected since</TableCell>
                  <TableCell>State</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {status.clients.map((c) => (
                  <TableRow key={c.jid}>
                    <TableCell sx={{ wordBreak: "break-all" }}>{c.jid}</TableCell>
                    <TableCell>{c.ip ?? "unknown"}</TableCell>
                    <TableCell>{c.secure ? "TLS" : "No"}</TableCell>
                    <TableCell>{formatTime(c.connected_at)}</TableCell>
                    <TableCell>{c.idle ? "Idle" : "Active"}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        )}
      </Box>
      <Box>
        <Typography variant="h6" component="h2" gutterBottom>
          Server-to-server connections ({status.servers.length})
        </Typography>
        {status.servers.length === 0 ? (
          <Typography>No connections with other servers.</Typography>
        ) : (
          <TableContainer>
            <Table size="small" aria-label="Server-to-server connections">
              <TableHead>
                <TableRow>
                  <TableCell>Peer server</TableCell>
                  <TableCell>Direction</TableCell>
                  <TableCell>Encrypted</TableCell>
                  <TableCell>Authenticated</TableCell>
                  <TableCell>Connected since</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {status.servers.map((s) => (
                  <TableRow key={`${s.remote}-${s.direction}`}>
                    <TableCell>{s.remote}</TableCell>
                    <TableCell>{s.direction === "in" ? "Incoming" : "Outgoing"}</TableCell>
                    <TableCell>{s.secure ? "TLS" : "No"}</TableCell>
                    <TableCell>{s.authenticated ? "Yes" : "Pending"}</TableCell>
                    <TableCell>{formatTime(s.connected_at)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        )}
      </Box>
    </Stack>
  );
}

function Federation({ status, rate }: { status: XmppStatus; rate: Map<string, Rate> }) {
  const total = status.traffic.reduce(
    (acc, t) => ({ in: acc.in + t.messages_in, out: acc.out + t.messages_out }),
    { in: 0, out: 0 },
  );
  return (
    <Box>
      <Typography variant="h6" component="h2" gutterBottom>
        Federation traffic
      </Typography>
      <Typography sx={{ mb: 2 }}>
        Counted since the Jabber server started ({formatTime(status.started_at)}). Messages received from other
        servers: {total.in}; sent to other servers: {total.out}.
      </Typography>
      {status.traffic.length === 0 ? (
        <Typography>No traffic with other servers yet.</Typography>
      ) : (
        <TableContainer>
          <Table size="small" aria-label="Federation traffic per peer server">
            <TableHead>
              <TableRow>
                <TableCell>Peer server</TableCell>
                <TableCell align="right">Messages in</TableCell>
                <TableCell align="right">Messages out</TableCell>
                <TableCell align="right">Per second in / out</TableCell>
                <TableCell align="right">Stanzas in / out</TableCell>
                <TableCell align="right">Data in / out</TableCell>
                <TableCell align="right">Connections in / out</TableCell>
                <TableCell>Last activity</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {status.traffic.map((t) => {
                const r = rate.get(t.remote);
                return (
                  <TableRow key={t.remote}>
                    <TableCell sx={{ whiteSpace: "nowrap" }}>{t.remote}</TableCell>
                    <TableCell align="right">{t.messages_in}</TableCell>
                    <TableCell align="right">{t.messages_out}</TableCell>
                    <TableCell align="right">
                      {r ? `${r.messagesIn.toFixed(1)} / ${r.messagesOut.toFixed(1)}` : "–"}
                    </TableCell>
                    <TableCell align="right">
                      {t.stanzas_in} / {t.stanzas_out}
                    </TableCell>
                    <TableCell align="right">
                      {formatBytes(t.bytes_in)} / {formatBytes(t.bytes_out)}
                    </TableCell>
                    <TableCell align="right">
                      {t.connections_in} / {t.connections_out}
                    </TableCell>
                    <TableCell>{formatTime(t.last_activity)}</TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </TableContainer>
      )}
    </Box>
  );
}

/** Jabber admin screens (requirement 6): connection dashboard and federation traffic. Site admins only. */
export function JabberAdminPage() {
  usePageTitle("Jabber admin");
  const [tab, setTab] = useState<"connections" | "federation">("connections");
  const [status, setStatus] = useState<XmppStatus | null>(null);
  const [rate, setRate] = useState<Map<string, Rate>>(new Map());
  const [error, setError] = useState<string | null>(null);
  const [forbidden, setForbidden] = useState(false);
  const [ended, setEnded] = useState(false);
  const [auto, setAuto] = useState(true);
  const previous = useRef<XmppStatus | null>(null);
  // Requests are numbered; an answer older than the last one applied is dropped, so a slow auto-refresh
  // cannot replace the snapshot of a later "Refresh now".
  const sent = useRef(0);
  const applied = useRef(0);

  const load = useCallback(async () => {
    const seq = ++sent.current;
    try {
      const next = await fetchXmppStatus();
      if (seq < applied.current) return;
      applied.current = seq;
      setRate(rates(previous.current, next));
      previous.current = next;
      setStatus(next);
      setError(null);
      setEnded(false); // "Refresh now" worked again (signed in anew in another tab): resume polling

    } catch (err) {
      if (seq < applied.current) return;
      applied.current = seq;
      if (err instanceof ApiError && err.status === 403) setForbidden(true);
      else {
        // 401: the session has ended; polling would only repeat the error until the app signs out.
        if (err instanceof ApiError && err.status === 401) setEnded(true);
        setError(errorMessage(err));
      }
    }
  }, []);

  useEffect(() => {
    // Fetch on mount; the state updates happen after the request, not synchronously.
    void load();
  }, [load]);

  useEffect(() => {
    if (!auto || forbidden || ended) return;
    const timer = window.setInterval(() => void load(), REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [auto, ended, forbidden, load]);

  if (forbidden) {
    return (
      <ChatLayout>
        <Paper sx={{ p: 3 }}>
          <Typography variant="h5" component="h1" gutterBottom>
            Jabber admin
          </Typography>
          <Alert severity="warning">Only site admins can see this page.</Alert>
        </Paper>
      </ChatLayout>
    );
  }

  return (
    <ChatLayout>
      <Paper sx={{ p: 3 }}>
        <Stack direction="row" spacing={2} sx={{ alignItems: "center", flexWrap: "wrap", mb: 1 }}>
          <Typography variant="h5" component="h1" sx={{ flexGrow: 1 }}>
            Jabber admin {status && <Chip size="small" label={status.domain} sx={{ ml: 1 }} />}
          </Typography>
          <Button variant="outlined" size="small" onClick={() => void load()}>
            Refresh now
          </Button>
          <Button variant="text" size="small" onClick={() => setAuto((a) => !a)} disabled={ended}>
            {auto ? "Pause auto-refresh" : "Resume auto-refresh"}
          </Button>
        </Stack>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          {ended
            ? "Auto-refresh stopped."
            : auto
              ? `Refreshes every ${REFRESH_MS / 1000} seconds.`
              : "Auto-refresh is paused."}{" "}
          {status && `Last update: ${formatTime(status.now)}.`}
        </Typography>
        {error && (
          <Alert severity="error" role="alert" sx={{ mb: 2 }}>
            {error}
          </Alert>
        )}
        <Tabs value={tab} onChange={(_, value: "connections" | "federation") => setTab(value)} aria-label="Jabber admin views" sx={{ mb: 2 }}>
          <Tab value="connections" label="Connections" id="jabber-tab-connections" aria-controls="jabber-panel" />
          <Tab value="federation" label="Federation" id="jabber-tab-federation" aria-controls="jabber-panel" />
        </Tabs>
        <Box role="tabpanel" id="jabber-panel" aria-labelledby={`jabber-tab-${tab}`}>
          {status === null && !error && <Typography>Loading…</Typography>}
          {status && tab === "connections" && <Connections status={status} />}
          {status && tab === "federation" && <Federation status={status} rate={rate} />}
        </Box>
      </Paper>
    </ChatLayout>
  );
}
