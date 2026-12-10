import type { ReactNode } from "react";
import { Navigate, Route, Routes } from "react-router";

import { Box, CircularProgress, Container, Paper, Typography } from "@mui/material";

import type { User } from "./api/types";
import { useAuth } from "./auth/AuthContext";
import { AppHeader } from "./components/AppHeader";
import { ChatLayout } from "./components/ChatLayout";
import { HealthStatus } from "./components/HealthStatus";
import { ContactsProvider } from "./contacts/ContactsContext";
import { ContactsPage } from "./pages/ContactsPage";
import { DialogPage } from "./pages/DialogPage";
import { ForgotPasswordPage } from "./pages/ForgotPasswordPage";
import { PrivateRoomsPage } from "./pages/PrivateRoomsPage";
import { ProfilePage } from "./pages/ProfilePage";
import { PublicRoomsPage } from "./pages/PublicRoomsPage";
import { RegisterPage } from "./pages/RegisterPage";
import { ResetPasswordPage } from "./pages/ResetPasswordPage";
import { RoomPage } from "./pages/RoomPage";
import { SessionsPage } from "./pages/SessionsPage";
import { SignInPage } from "./pages/SignInPage";
import { RealtimeProvider } from "./realtime/RealtimeContext";
import { RoomsProvider } from "./rooms/RoomsContext";
import { UnreadProvider } from "./unread/UnreadContext";

function HomePage({ user }: { user: User }) {
  return (
    <ChatLayout>
      <Paper sx={{ p: 3 }}>
        <Typography variant="h5" component="h1" gutterBottom>
          Welcome, {user.username}
        </Typography>
        <Typography sx={{ mb: 2 }}>
          Pick a room or a contact on the right, browse the public rooms, or create your own room.
        </Typography>
        <HealthStatus />
      </Paper>
    </ChatLayout>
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
      <RoomsProvider>
      <ContactsProvider>
      <UnreadProvider>
      <AppHeader />
      <Container component="main" maxWidth="xl" sx={{ pb: 4 }}>
        {state.status === "loading" ? (
          <Box sx={{ display: "flex", justifyContent: "center", mt: 6 }} role="status" aria-live="polite">
            <CircularProgress aria-label="Loading" />
          </Box>
        ) : (
          <Routes>
            <Route path="/" element={<RequireUser render={(user) => <HomePage user={user} />} />} />
            <Route path="/rooms" element={<RequireUser render={() => <PublicRoomsPage />} />} />
            <Route path="/rooms/private" element={<RequireUser render={() => <PrivateRoomsPage />} />} />
            <Route path="/rooms/:id" element={<RequireUser render={(user) => <RoomPage meId={user.id} />} />} />
            <Route path="/contacts" element={<RequireUser render={() => <ContactsPage />} />} />
            <Route path="/dialogs/:id" element={<RequireUser render={(user) => <DialogPage meId={user.id} />} />} />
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
      </UnreadProvider>
      </ContactsProvider>
      </RoomsProvider>
    </RealtimeProvider>
  );
}
