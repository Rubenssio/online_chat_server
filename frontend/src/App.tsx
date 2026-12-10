import type { ReactNode } from "react";
import { Navigate, Route, Routes } from "react-router";

import { Box, CircularProgress, Container, Paper, Typography } from "@mui/material";

import type { User } from "./api/types";
import { useAuth } from "./auth/AuthContext";
import { AppHeader } from "./components/AppHeader";
import { HealthStatus } from "./components/HealthStatus";
import { ForgotPasswordPage } from "./pages/ForgotPasswordPage";
import { ProfilePage } from "./pages/ProfilePage";
import { RegisterPage } from "./pages/RegisterPage";
import { ResetPasswordPage } from "./pages/ResetPasswordPage";
import { SessionsPage } from "./pages/SessionsPage";
import { SignInPage } from "./pages/SignInPage";
import { RealtimeProvider } from "./realtime/RealtimeContext";

function HomePage({ user }: { user: User }) {
  return (
    <Paper sx={{ p: 3, maxWidth: 600, mx: "auto", mt: 4 }}>
      <Typography variant="h5" component="h1" gutterBottom>
        Welcome, {user.username}
      </Typography>
      <Typography sx={{ mb: 2 }}>Rooms, contacts and messages arrive in the next versions.</Typography>
      <HealthStatus />
    </Paper>
  );
}

/** Renders `render(user)` when signed in, otherwise sends the visitor to the sign-in page. */
function RequireUser({ render }: { render: (user: User) => ReactNode }) {
  const { state } = useAuth();
  if (state.status === "signedIn") return render(state.user);
  return <Navigate to="/signin" replace />;
}

/** Pages for visitors only (sign in, register): a signed-in user goes home. */
function GuestOnly({ children }: { children: ReactNode }) {
  const { state } = useAuth();
  if (state.status === "signedIn") return <Navigate to="/" replace />;
  return children;
}

export function App() {
  const { state } = useAuth();
  return (
    <RealtimeProvider>
      <AppHeader />
      <Container component="main" sx={{ pb: 4 }}>
        {state.status === "loading" ? (
          <Box sx={{ display: "flex", justifyContent: "center", mt: 6 }} role="status" aria-live="polite">
            <CircularProgress aria-label="Loading" />
          </Box>
        ) : (
          <Routes>
            <Route path="/" element={<RequireUser render={(user) => <HomePage user={user} />} />} />
            <Route path="/sessions" element={<RequireUser render={() => <SessionsPage />} />} />
            <Route path="/profile" element={<RequireUser render={(user) => <ProfilePage user={user} />} />} />
            <Route
              path="/signin"
              element={
                <GuestOnly>
                  <SignInPage />
                </GuestOnly>
              }
            />
            <Route
              path="/register"
              element={
                <GuestOnly>
                  <RegisterPage />
                </GuestOnly>
              }
            />
            <Route path="/forgot-password" element={<ForgotPasswordPage />} />
            <Route path="/reset-password" element={<ResetPasswordPage />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        )}
      </Container>
    </RealtimeProvider>
  );
}
