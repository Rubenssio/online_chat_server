import { useState } from "react";
import { Link as RouterLink, useNavigate } from "react-router";

import { Alert, Button, Checkbox, FormControlLabel, Link, Stack, TextField } from "@mui/material";

import { errorMessage } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { FormPage } from "../components/FormPage";
import { usePageTitle } from "../components/usePageTitle";

export function SignInPage() {
  usePageTitle("Sign in");
  const { state, signIn } = useAuth();
  const notice = state.status === "anonymous" ? state.notice : undefined;
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [remember, setRemember] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit() {
    setError(null);
    if (!email.trim() || !password) {
      setError("Enter your email and password.");
      return;
    }
    setBusy(true);
    try {
      await signIn(email, password, remember);
      void navigate("/");
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <FormPage title="Sign in" onSubmit={() => void submit()} error={error}>
      <Stack spacing={2}>
        {notice && (
          <Alert severity="info" role="status">
            {notice}
          </Alert>
        )}
        <TextField
          label="Email"
          type="email"
          autoComplete="email"
          required
          autoFocus
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
        <TextField
          label="Password"
          type="password"
          autoComplete="current-password"
          required
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
        <FormControlLabel
          control={<Checkbox checked={remember} onChange={(e) => setRemember(e.target.checked)} />}
          label="Keep me signed in"
        />
        <Button type="submit" variant="contained" disabled={busy}>
          Sign in
        </Button>
        <Link component={RouterLink} to="/forgot-password">
          Forgot password?
        </Link>
        <Link component={RouterLink} to="/register">
          No account? Register
        </Link>
      </Stack>
    </FormPage>
  );
}
