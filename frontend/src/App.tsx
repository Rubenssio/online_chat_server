import { Suspense, lazy, type ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router";

import { Box, CircularProgress, Container, Paper, Typography } from "@mui/material";

import type { User } from "./api/types";
import { useAuth } from "./auth/AuthContext";
import { AppHeader } from "./components/AppHeader";
import { ChatLayout } from "./components/ChatLayout";
import { HealthStatus } from "./components/HealthStatus";
import { PageErrorBoundary } from "./components/PageErrorBoundary";
import { usePageTitle } from "./components/usePageTitle";
import { ContactsProvider } from "./contacts/ContactsContext";
import { RegisterPage } from "./pages/RegisterPage";
import { SignInPage } from "./pages/SignInPage";
import { RealtimeProvider } from "./realtime/RealtimeContext";
import { RoomsProvider } from "./rooms/RoomsContext";
import { UnreadProvider } from "./unread/UnreadContext";
import { XmppInfoProvider } from "./xmpp/XmppInfoContext";

// Pages other than sign-in/register load on demand, so the first screen downloads less.
const ContactsPage = lazy(() => import("./pages/ContactsPage").then((m) => ({ default: m.ContactsPage })));
const DialogPage = lazy(() => import("./pages/DialogPage").then((m) => ({ default: m.DialogPage })));
const JabberAdminPage = lazy(() => import("./pages/JabberAdminPage").then((m) => ({ default: m.JabberAdminPage })));
const ForgotPasswordPage = lazy(() => import("./pages/ForgotPasswordPage").then((m) => ({ default: m.ForgotPasswordPage })));
const PrivateRoomsPage = lazy(() => import("./pages/PrivateRoomsPage").then((m) => ({ default: m.PrivateRoomsPage })));
const ProfilePage = lazy(() => import("./pages/ProfilePage").then((m) => ({ default: m.ProfilePage })));
const PublicRoomsPage = lazy(() => import("./pages/PublicRoomsPage").then((m) => ({ default: m.PublicRoomsPage })));
const ResetPasswordPage = lazy(() => import("./pages/ResetPasswordPage").then((m) => ({ default: m.ResetPasswordPage })));
const RoomPage = lazy(() => import("./pages/RoomPage").then((m) => ({ default: m.RoomPage })));
const SessionsPage = lazy(() => import("./pages/SessionsPage").then((m) => ({ default: m.SessionsPage })));

function HomePage({ user }: { user: User }) {
  usePageTitle("Home");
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

function Loading() {
  return (
    <Box sx={{ display: "flex", justifyContent: "center", mt: 6 }} role="status" aria-live="polite">
      <CircularProgress aria-label="Loading" />
    </Box>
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
  // Navigating away from a page that failed to load recovers (see PageErrorBoundary).
  const { pathname } = useLocation();
  return (
    <RealtimeProvider>
      <RoomsProvider>
      <ContactsProvider>
      <UnreadProvider>
      <XmppInfoProvider>
      <AppHeader />
      {/* tabIndex -1: the skip link moves focus here; no outline for a focus the user did not ask to see. */}
      <Container component="main" id="main" tabIndex={-1} maxWidth="xl" sx={{ pb: 4, "&:focus": { outline: "none" } }}>
        {state.status === "loading" ? (
          <Loading />
        ) : (
          <PageErrorBoundary resetKey={pathname}>
            <Suspense fallback={<Loading />}>
              <Routes>
                <Route path="/" element={<RequireUser render={(user) => <HomePage user={user} />} />} />
                <Route path="/rooms" element={<RequireUser render={() => <PublicRoomsPage />} />} />
                <Route path="/rooms/private" element={<RequireUser render={() => <PrivateRoomsPage />} />} />
                <Route path="/rooms/:id" element={<RequireUser render={(user) => <RoomPage meId={user.id} />} />} />
                <Route path="/contacts" element={<RequireUser render={() => <ContactsPage />} />} />
                <Route path="/dialogs/:id" element={<RequireUser render={(user) => <DialogPage meId={user.id} />} />} />
                <Route path="/sessions" element={<RequireUser render={() => <SessionsPage />} />} />
                <Route path="/admin/jabber" element={<RequireUser render={() => <JabberAdminPage />} />} />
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
            </Suspense>
          </PageErrorBoundary>
        )}
      </Container>
      </XmppInfoProvider>
      </UnreadProvider>
      </ContactsProvider>
      </RoomsProvider>
    </RealtimeProvider>
  );
}
