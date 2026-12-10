import type { ReactNode } from "react";

import { Box } from "@mui/material";

import { ContactsSidebar } from "../contacts/ContactsSidebar";
import { RoomsSidebar } from "../rooms/RoomsSidebar";

/**
 * Signed-in layout (4.1): the page in the centre, rooms and contacts on the right.
 * `aside` replaces the default sidebar, e.g. the room view adds its member list below a compact room list.
 */
export function ChatLayout({ children, aside }: { children: ReactNode; aside?: ReactNode }) {
  return (
    <Box
      sx={{
        display: "grid",
        gridTemplateColumns: { xs: "1fr", md: "minmax(0, 1fr) 300px" },
        gap: 2,
        mt: 2,
        alignItems: "start",
      }}
    >
      <Box sx={{ minWidth: 0 }}>{children}</Box>
      <Box component="aside" aria-label="Rooms, contacts and members" sx={{ display: "flex", flexDirection: "column", gap: 2 }}>
        {aside ?? (
          <>
            <RoomsSidebar />
            <ContactsSidebar />
          </>
        )}
      </Box>
    </Box>
  );
}
