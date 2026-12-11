import { useState } from "react";
import { Link as RouterLink } from "react-router";

import { Alert, Button, Link, Stack, TextField, Typography } from "@mui/material";

import { apiRequest, errorMessage } from "../api/client";
import { isForgotResponse } from "../api/types";
import { FormPage } from "../components/FormPage";
import { validateEmail } from "./validation";
import { usePageTitle } from "../components/usePageTitle";

export function ForgotPasswordPage() {
  usePageTitle("Forgot password");
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState<{ mailbox: string | null } | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit() {
    setError(null);
    const invalid = validateEmail(email);
    if (invalid) {
      setError(invalid);
      return;
    }
    setBusy(true);
    try {
      const body = await apiRequest("POST", "/api/auth/password/forgot", { email });
      setSent({ mailbox: isForgotResponse(body) ? body.dev_mailbox_url : null });
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <FormPage title="Forgot password" onSubmit={() => void submit()} error={error}>
      <Stack spacing={2}>
        {sent ? (
          <Alert severity="success" role="status">
            If an account exists for {email.trim()}, we sent it a link to reset the password. The link
            works once, for one hour.
            {sent.mailbox && (
              <Typography component="p" variant="body2" sx={{ mt: 1 }}>
                Development setup: mail is not delivered to real inboxes. Open the Mailpit inbox at{" "}
                <Link href={sent.mailbox} target="_blank" rel="noreferrer">
                  {sent.mailbox}
                </Link>{" "}
                to find it.
              </Typography>
            )}
          </Alert>
        ) : (
          <>
            <Typography>Enter your email to reset password.</Typography>
            <TextField
              label="Email"
              type="email"
              autoComplete="email"
              required
              autoFocus
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
            <Button type="submit" variant="contained" disabled={busy}>
              Send reset link
            </Button>
          </>
        )}
        <Link component={RouterLink} to="/signin">
          Back to sign in
        </Link>
      </Stack>
    </FormPage>
  );
}
