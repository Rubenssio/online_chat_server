import { useState, type FormEvent } from "react";

import { Alert, Box, Button, TextField } from "@mui/material";

import { errorMessage } from "../api/client";
import { roomsApi } from "../api/rooms";

/** "Invite by username" (2.4.9, wireframe Invitations tab). */
export function InviteForm({ roomId }: { roomId: number }) {
  const [username, setUsername] = useState("");
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const name = username.trim();
    if (!name) {
      setResult({ ok: false, text: "Enter a username." });
      return;
    }
    setBusy(true);
    setResult(null);
    try {
      await roomsApi.invite(roomId, name);
      setResult({ ok: true, text: `Invitation sent to ${name}.` });
      setUsername("");
    } catch (err) {
      setResult({ ok: false, text: errorMessage(err) });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Box component="form" onSubmit={(e) => void submit(e)} noValidate sx={{ mt: 1 }}>
      <Box sx={{ display: "flex", gap: 1 }}>
        <TextField
          label="Invite by username"
          size="small"
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          sx={{ flexGrow: 1 }}
          autoComplete="off"
        />
        <Button type="submit" variant="contained" disabled={busy}>
          Send invite
        </Button>
      </Box>
      <Box role="status" aria-live="polite" sx={{ mt: 1 }}>
        {result && <Alert severity={result.ok ? "success" : "error"}>{result.text}</Alert>}
      </Box>
    </Box>
  );
}
