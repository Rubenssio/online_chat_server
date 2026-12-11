import { useState, type MouseEvent } from "react";
import { Link as RouterLink, useLocation, useNavigate } from "react-router";

import { AppBar, Box, Button, Divider, ListSubheader, Menu, MenuItem, Toolbar, Typography, useMediaQuery, useTheme } from "@mui/material";

import { errorMessage } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { useRealtime } from "../realtime/RealtimeContext";
import { useXmppInfo } from "../xmpp/useXmppInfo";
import { DeleteAccountDialog } from "./DeleteAccountDialog";
import { PresenceIndicator } from "./PresenceIndicator";

const LINKS = [
  { to: "/rooms", label: "Public Rooms" },
  { to: "/rooms/private", label: "Private Rooms" },
  { to: "/contacts", label: "Contacts" },
  { to: "/sessions", label: "Sessions" },
] as const;
// Shown to site admins only (S01, requirement 6).
const ADMIN_LINKS = [{ to: "/admin/jabber", label: "Jabber" }] as const;

/** Visible only when focused: the first Tab stop on every page jumps past the menu (keyboard use, 4.x). */
function SkipLink() {
  return (
    <Box
      component="a"
      href="#main"
      onClick={(event: MouseEvent) => {
        // Move focus explicitly: a hash link alone does not move it into a non-input element everywhere.
        event.preventDefault();
        document.getElementById("main")?.focus();
      }}
      sx={{
        position: "absolute",
        left: 8,
        top: -48,
        zIndex: (theme) => theme.zIndex.tooltip,
        bgcolor: "background.paper",
        color: "primary.main",
        px: 2,
        py: 1,
        borderRadius: 1,
        "&:focus": { top: 8, outline: 2, outlineColor: "primary.main" },
      }}
    >
      Skip to main content
    </Box>
  );
}

/**
 * Top menu (4.1, Appendix A): logo and sign-in links when signed out; when signed in the page links, a
 * "Profile ▼" menu and Sign out. On narrow screens everything folds into one "Open menu" button.
 */
export function AppHeader() {
  const { state, signOut } = useAuth();
  const { statusOf } = useRealtime();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const theme = useTheme();
  const narrow = useMediaQuery(theme.breakpoints.down("md"), { noSsr: true });
  const [error, setError] = useState<string | null>(null);
  const [profileAnchor, setProfileAnchor] = useState<HTMLElement | null>(null);
  const [mainAnchor, setMainAnchor] = useState<HTMLElement | null>(null);
  const [deleting, setDeleting] = useState(false);
  const xmpp = useXmppInfo(state.status === "signedIn" ? state.user.id : null);
  const links = xmpp?.is_admin ? [...LINKS, ...ADMIN_LINKS] : LINKS;

  async function handleSignOut() {
    setError(null);
    setMainAnchor(null);
    try {
      await signOut();
      void navigate("/signin");
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  function closeMenus() {
    setProfileAnchor(null);
    setMainAnchor(null);
  }

  function startDelete() {
    closeMenus();
    setDeleting(true);
  }

  const current = (to: string) => (pathname === to ? "page" : undefined);

  return (
    <AppBar position="static" component="header">
      <SkipLink />
      <Toolbar component="nav" aria-label="Main" sx={{ gap: 1 }}>
        <Typography
          variant="h6"
          component={RouterLink}
          to="/"
          sx={{ color: "inherit", textDecoration: "none", flexGrow: 1, whiteSpace: "nowrap" }}
        >
          Online Chat
        </Typography>
        {state.status === "anonymous" && (
          <>
            <Button color="inherit" component={RouterLink} to="/signin" aria-current={current("/signin")}>
              Sign in
            </Button>
            <Button color="inherit" component={RouterLink} to="/register" aria-current={current("/register")}>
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
              sx={{ mr: 1, px: 1.25, py: 0.25, borderRadius: 4, bgcolor: "background.paper", color: "text.primary", whiteSpace: "nowrap" }}
            >
              <PresenceIndicator status={statusOf(state.user.id)} />
            </Box>
            {narrow ? (
              <>
                <Button
                  color="inherit"
                  aria-label="Open menu"
                  aria-haspopup="menu"
                  aria-expanded={mainAnchor !== null}
                  aria-controls={mainAnchor ? "main-menu" : undefined}
                  onClick={(event) => setMainAnchor(event.currentTarget)}
                >
                  <span aria-hidden="true">☰</span>&nbsp;Menu
                </Button>
                <Menu
                  id="main-menu"
                  anchorEl={mainAnchor}
                  open={mainAnchor !== null}
                  onClose={closeMenus}
                  slotProps={{ list: { "aria-label": "Main menu" } }}
                >
                  <ListSubheader sx={{ lineHeight: 2.5 }}>Signed in as {state.user.username}</ListSubheader>
                  {links.map((link) => (
                    <MenuItem key={link.to} component={RouterLink} to={link.to} onClick={closeMenus} aria-current={current(link.to)}>
                      {link.label}
                    </MenuItem>
                  ))}
                  <MenuItem component={RouterLink} to="/profile" onClick={closeMenus} aria-current={current("/profile")}>
                    Profile
                  </MenuItem>
                  <MenuItem onClick={startDelete}>Delete account</MenuItem>
                  <Divider />
                  <MenuItem onClick={() => void handleSignOut()}>Sign out</MenuItem>
                </Menu>
              </>
            ) : (
              <>
                {links.map((link) => (
                  <Button
                    key={link.to}
                    color="inherit"
                    component={RouterLink}
                    to={link.to}
                    aria-current={current(link.to)}
                    sx={{ whiteSpace: "nowrap", "&[aria-current=page]": { textDecoration: "underline", textUnderlineOffset: 6 } }}
                  >
                    {link.label}
                  </Button>
                ))}
                <Button
                  color="inherit"
                  aria-haspopup="menu"
                  aria-expanded={profileAnchor !== null}
                  aria-controls={profileAnchor ? "profile-menu" : undefined}
                  onClick={(event) => setProfileAnchor(event.currentTarget)}
                >
                  Profile&nbsp;<span aria-hidden="true">▾</span>
                </Button>
                <Menu
                  id="profile-menu"
                  anchorEl={profileAnchor}
                  open={profileAnchor !== null}
                  onClose={closeMenus}
                  slotProps={{ list: { "aria-label": "Profile menu" } }}
                >
                  <ListSubheader sx={{ lineHeight: 2.5 }}>Signed in as {state.user.username}</ListSubheader>
                  <MenuItem component={RouterLink} to="/profile" onClick={closeMenus} aria-current={current("/profile")}>
                    Profile
                  </MenuItem>
                  <MenuItem onClick={startDelete}>Delete account</MenuItem>
                </Menu>
                <Button color="inherit" onClick={() => void handleSignOut()} sx={{ whiteSpace: "nowrap" }}>
                  Sign out
                </Button>
              </>
            )}
            <DeleteAccountDialog open={deleting} onClose={() => setDeleting(false)} />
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
