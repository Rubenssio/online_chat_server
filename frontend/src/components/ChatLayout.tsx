import { useState, type ReactNode } from "react";

import { Box, Button, useMediaQuery, useTheme } from "@mui/material";

import { ContactsSidebar } from "../contacts/ContactsSidebar";
import { RoomsSidebar } from "../rooms/RoomsSidebar";

const STORAGE_KEY = "chat.sidebarHidden";
const SIDEBAR_ID = "chat-sidebar";

function readHidden(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEY) === "1";
  } catch {
    return false; // storage disabled: the sidebar simply starts open
  }
}

function writeHidden(hidden: boolean) {
  try {
    if (hidden) localStorage.setItem(STORAGE_KEY, "1");
    else localStorage.removeItem(STORAGE_KEY);
  } catch {
    // storage disabled: the choice lasts until the page is reloaded
  }
}

/**
 * Signed-in layout (4.1): the page in the centre, rooms and contacts on the right (4.1.1). On wide screens
 * the sidebar can be collapsed (Appendix A: "collapsable"); the choice is kept across page loads. On narrow
 * screens it stacks below the page. `aside` replaces the default sidebar, e.g. the room view adds its member
 * list below a compact room list.
 */
export function ChatLayout({ children, aside }: { children: ReactNode; aside?: ReactNode }) {
  const theme = useTheme();
  const narrow = useMediaQuery(theme.breakpoints.down("md"), { noSsr: true });
  const [hiddenChoice, setHiddenChoice] = useState(readHidden);
  const hidden = hiddenChoice && !narrow;

  function toggle() {
    writeHidden(!hiddenChoice);
    setHiddenChoice(!hiddenChoice);
  }

  return (
    <Box sx={{ mt: 2 }}>
      {!narrow && (
        <Box sx={{ display: "flex", justifyContent: "flex-end", mb: 1 }}>
          <Button size="small" onClick={toggle} aria-expanded={!hidden} aria-controls={SIDEBAR_ID}>
            {hidden ? "Show sidebar" : "Hide sidebar"}
          </Button>
        </Box>
      )}
      <Box
        sx={{
          display: "grid",
          gridTemplateColumns: { xs: "1fr", md: hidden ? "1fr" : "minmax(0, 1fr) 300px" },
          gap: 2,
          alignItems: "start",
        }}
      >
        <Box sx={{ minWidth: 0 }}>{children}</Box>
        <Box
          component="aside"
          id={SIDEBAR_ID}
          aria-label="Rooms, contacts and members"
          hidden={hidden}
          sx={{ display: hidden ? "none" : "flex", flexDirection: "column", gap: 2, minWidth: 0 }}
        >
          {aside ?? (
            <>
              <RoomsSidebar />
              <ContactsSidebar />
            </>
          )}
        </Box>
      </Box>
    </Box>
  );
}
