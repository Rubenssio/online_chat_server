import { useState } from "react";
import { Link as RouterLink, useNavigate } from "react-router";

import { Button, Link, Stack, TextField } from "@mui/material";

import { errorMessage } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { FormPage } from "../components/FormPage";
import { validateEmail, validatePassword, validateUsername } from "./validation";
import { usePageTitle } from "../components/usePageTitle";

type Errors = Partial<Record<"email" | "username" | "password" | "confirm", string>>;

export function RegisterPage() {
  usePageTitle("Register");
  const { register } = useAuth();
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit() {
    setError(null);
    const next: Errors = {
      email: validateEmail(email),
      username: validateUsername(username),
      password: validatePassword(password),
      confirm: password === confirm ? undefined : "Passwords do not match.",
    };
    setErrors(next);
    if (Object.values(next).some(Boolean)) return;
    setBusy(true);
    try {
      await register(email, username, password);
      void navigate("/");
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <FormPage title="Register" onSubmit={() => void submit()} error={error}>
      <Stack spacing={2}>
        <TextField
          label="Email"
          type="email"
          autoComplete="email"
          required
          autoFocus
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          error={Boolean(errors.email)}
          helperText={errors.email}
        />
        <TextField
          label="Username"
          autoComplete="username"
          required
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          error={Boolean(errors.username)}
          helperText={errors.username ?? "3-32 characters: letters, digits, _ . -  It cannot be changed later."}
        />
        <TextField
          label="Password"
          type="password"
          autoComplete="new-password"
          required
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          error={Boolean(errors.password)}
          helperText={errors.password ?? "At least 8 characters."}
        />
        <TextField
          label="Confirm password"
          type="password"
          autoComplete="new-password"
          required
          value={confirm}
          onChange={(e) => setConfirm(e.target.value)}
          error={Boolean(errors.confirm)}
          helperText={errors.confirm}
        />
        <Button type="submit" variant="contained" disabled={busy}>
          Create account
        </Button>
        <Link component={RouterLink} to="/signin">
          Already registered? Sign in
        </Link>
      </Stack>
    </FormPage>
  );
}
