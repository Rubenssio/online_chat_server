import { useState } from "react";

import {
  Alert,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogContentText,
  DialogTitle,
  TextField,
} from "@mui/material";

import { errorMessage } from "../api/client";
import { useAuth } from "../auth/AuthContext";

type Props = { open: boolean; onClose: () => void };

/** "Delete account" (2.1.5): says what goes and asks for the password; on success the user is signed out. */
export function DeleteAccountDialog({ open, onClose }: Props) {
  const { deleteAccount } = useAuth();
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function close() {
    if (busy) return; // the deletion is under way; its result decides what happens next
    setPassword("");
    setError(null);
    onClose();
  }

  async function submit() {
    setError(null);
    if (!password) {
      setError("Enter your password to confirm.");
      return;
    }
    setBusy(true);
    try {
      // Signed out now: the route guard takes the user to the sign-in page, which says what happened.
      await deleteAccount(password);
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onClose={close} aria-labelledby="delete-account-title">
      <form
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <DialogTitle id="delete-account-title">Delete account</DialogTitle>
        <DialogContent>
          <DialogContentText component="div">
            This cannot be undone. Deleting your account:
            <ul>
              <li>deletes the rooms you own, with all their messages and files;</li>
              <li>removes you from all other rooms (your messages there stay, shown as from a deleted user);</li>
              <li>removes your contacts, friend requests and personal dialogs;</li>
              <li>signs you out everywhere.</li>
            </ul>
          </DialogContentText>
          <TextField
            label="Password"
            type="password"
            autoComplete="current-password"
            required
            fullWidth
            autoFocus
            margin="dense"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
          {error && (
            <Alert severity="error" role="alert" sx={{ mt: 2 }}>
              {error}
            </Alert>
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={close} disabled={busy}>
            Cancel
          </Button>
          <Button type="submit" color="error" variant="contained" disabled={busy}>
            Delete my account
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}
