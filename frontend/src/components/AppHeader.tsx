import { useState } from "react";
import { Link as RouterLink, useNavigate } from "react-router";

import { AppBar, Box, Button, Toolbar, Typography } from "@mui/material";

import { errorMessage } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { useRealtime } from "../realtime/RealtimeContext";
import { PresenceIndicator } from "./PresenceIndicator";

/** Top menu (Appendix A): logo and sign-in links when signed out, account links when signed in. */
export function AppHeader() {
  const { state, signOut } = useAuth();
  const { statusOf } = useRealtime();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);

  async function handleSignOut() {
    setError(null);
    try {
      await signOut();
      void navigate("/signin");
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  return (
    <AppBar position="static" component="header">
      <Toolbar component="nav" aria-label="Main" sx={{ gap: 1 }}>
        <Typography
          variant="h6"
          component={RouterLink}
          to="/"
          sx={{ color: "inherit", textDecoration: "none", flexGrow: 1 }}
        >
          Online Chat
        </Typography>
        {state.status === "anonymous" && (
          <>
            <Button color="inherit" component={RouterLink} to="/signin">
              Sign in
            </Button>
            <Button color="inherit" component={RouterLink} to="/register">
              Register
            </Button>
          </>
        )}
        {state.status === "signedIn" && (
          <>
            <Box
              component="span"
              role="status"
              aria-live="polite"
              aria-label="Your status"
              sx={{ mr: 1, px: 1.25, py: 0.25, borderRadius: 4, bgcolor: "background.paper", color: "text.primary" }}
            >
              <PresenceIndicator status={statusOf(state.user.id)} />
            </Box>
            <Button color="inherit" component={RouterLink} to="/rooms">
              Public Rooms
            </Button>
            <Button color="inherit" component={RouterLink} to="/rooms/private">
              Private Rooms
            </Button>
            <Button color="inherit" component={RouterLink} to="/contacts">
              Contacts
            </Button>
            <Button color="inherit" component={RouterLink} to="/sessions">
              Sessions
            </Button>
            <Button color="inherit" component={RouterLink} to="/profile">
              Profile ({state.user.username})
            </Button>
            <Button color="inherit" onClick={() => void handleSignOut()}>
              Sign out
            </Button>
          </>
        )}
      </Toolbar>
      {error && (
        <Box role="alert" sx={{ px: 2, pb: 1 }}>
          {error}
        </Box>
      )}
    </AppBar>
  );
}
