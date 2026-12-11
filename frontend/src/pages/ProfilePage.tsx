import { useState } from "react";

import { Alert, Button, Paper, Stack, TextField, Typography } from "@mui/material";

import { apiRequest, errorMessage } from "../api/client";
import type { User } from "../api/types";
import { DeleteAccountDialog } from "../components/DeleteAccountDialog";
import { FormPage } from "../components/FormPage";
import { validatePassword } from "./validation";
import { ChatLayout } from "../components/ChatLayout";
import { usePageTitle } from "../components/usePageTitle";
import { useXmppInfo } from "../xmpp/useXmppInfo";

/** Account details (username is immutable, 2.1.2), password change (2.1.4) and account removal (2.1.5). */
export function ProfilePage({ user }: { user: User }) {
  usePageTitle("Profile");
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const xmpp = useXmppInfo(user.id);

  async function submit() {
    setError(null);
    setDone(false);
    if (!current) {
      setError("Enter your current password.");
      return;
    }
    const invalid = validatePassword(next) ?? (next === confirm ? undefined : "Passwords do not match.");
    if (invalid) {
      setError(invalid);
      return;
    }
    setBusy(true);
    try {
      await apiRequest("POST", "/api/auth/password/change", { current_password: current, new_password: next });
      setDone(true);
      setCurrent("");
      setNext("");
      setConfirm("");
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <ChatLayout>
      <Paper sx={{ p: 3, maxWidth: 440, mx: "auto" }}>
        <Typography variant="h5" component="h1" gutterBottom>
          Profile
        </Typography>
        <Typography>
          Username: <strong>{user.username}</strong> (cannot be changed)
        </Typography>
        <Typography>Email: {user.email}</Typography>
      </Paper>
      {xmpp && (
        <Paper component="section" aria-labelledby="jabber-heading" sx={{ p: 3, maxWidth: 440, mx: "auto", mt: 2 }}>
          <Typography id="jabber-heading" variant="h6" component="h2" gutterBottom>
            Jabber (XMPP)
          </Typography>
          <Typography>
            Jabber ID: <strong>{xmpp.jid}</strong>
          </Typography>
          <Typography>
            Server: {xmpp.client_host}, port {xmpp.client_port}
          </Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
            Sign in from any Jabber client with this ID and your chat password. Jabber conversations are separate
            from the chats on this site.
          </Typography>
        </Paper>
      )}
      <FormPage title="Change password" heading="h2" onSubmit={() => void submit()} error={error}>
        <Stack spacing={2}>
          {done && (
            <Alert severity="success" role="status">
              Password changed.
            </Alert>
          )}
          <TextField
            label="Current password"
            type="password"
            autoComplete="current-password"
            required
            value={current}
            onChange={(e) => setCurrent(e.target.value)}
          />
          <TextField
            label="New password"
            type="password"
            autoComplete="new-password"
            required
            value={next}
            onChange={(e) => setNext(e.target.value)}
            helperText="At least 8 characters."
          />
          <TextField
            label="Confirm new password"
            type="password"
            autoComplete="new-password"
            required
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
          />
          <Button type="submit" variant="contained" disabled={busy}>
            Change password
          </Button>
        </Stack>
      </FormPage>
      <Paper sx={{ p: 3, maxWidth: 440, mx: "auto", my: 4 }} component="section" aria-labelledby="danger-title">
        <Typography variant="h6" component="h2" id="danger-title" gutterBottom>
          Delete account
        </Typography>
        <Typography gutterBottom>
          Removes your account and the rooms you own. Messages you wrote in other rooms stay.
        </Typography>
        <Button color="error" variant="outlined" onClick={() => setDeleting(true)}>
          Delete account…
        </Button>
      </Paper>
      <DeleteAccountDialog open={deleting} onClose={() => setDeleting(false)} />
    </ChatLayout>
  );
}
