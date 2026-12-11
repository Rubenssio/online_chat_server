import { useState } from "react";
import { Link as RouterLink, useSearchParams } from "react-router";

import { Alert, Button, Link, Stack, TextField } from "@mui/material";

import { apiRequest, errorMessage } from "../api/client";
import { FormPage } from "../components/FormPage";
import { validatePassword } from "./validation";
import { usePageTitle } from "../components/usePageTitle";

/** Opened from the link in the reset mail: /reset-password?token=... */
export function ResetPasswordPage() {
  usePageTitle("Reset password");
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(token ? null : "This reset link is incomplete.");
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);

  async function submit() {
    setError(null);
    const invalid = validatePassword(password) ?? (password === confirm ? undefined : "Passwords do not match.");
    if (invalid) {
      setError(invalid);
      return;
    }
    setBusy(true);
    try {
      await apiRequest("POST", "/api/auth/password/reset", { token, new_password: password });
      setDone(true);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <FormPage title="Choose a new password" onSubmit={() => void submit()} error={error}>
      <Stack spacing={2}>
        {done ? (
          <Alert severity="success" role="status">
            Your password was changed and all your sessions were signed out.{" "}
            <Link component={RouterLink} to="/signin">
              Sign in
            </Link>{" "}
            with the new password.
          </Alert>
        ) : (
          <>
            <TextField
              label="New password"
              type="password"
              autoComplete="new-password"
              required
              autoFocus
              value={password}
              onChange={(e) => setPassword(e.target.value)}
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
            <Button type="submit" variant="contained" disabled={busy || !token}>
              Set new password
            </Button>
          </>
        )}
      </Stack>
    </FormPage>
  );
}
