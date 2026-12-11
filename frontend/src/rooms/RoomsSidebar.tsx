import { useState } from "react";
import { Link as RouterLink } from "react-router";

import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Badge,
  Box,
  Button,
  Link,
  List,
  ListItem,
  ListItemButton,
  ListItemText,
  Typography,
} from "@mui/material";

import type { Room } from "../api/rooms";
import { UnreadBadge } from "../unread/UnreadBadge";
import { useUnread } from "../unread/UnreadContext";
import { CreateRoomDialog } from "./CreateRoomDialog";
import { useRooms } from "./RoomsContext";

function RoomGroup({ title, rooms, currentId }: { title: string; rooms: Room[]; currentId?: number }) {
  const { countOf } = useUnread();
  return (
    <Box component="section" aria-label={title} sx={{ mb: 1 }}>
      <Typography variant="overline" component="h3">
        {title}
      </Typography>
      {rooms.length === 0 ? (
        <Typography variant="body2" color="text.secondary" sx={{ pl: 1 }}>
          None yet.
        </Typography>
      ) : (
        <List dense disablePadding>
          {rooms.map((room) => (
            <ListItem key={room.id} disablePadding>
              <ListItemButton
                component={RouterLink}
                to={`/rooms/${room.id}`}
                selected={room.id === currentId}
                aria-current={room.id === currentId ? "page" : undefined}
              >
                <ListItemText primary={`# ${room.name}`} />
                <UnreadBadge count={countOf({ kind: "room", roomId: room.id })} />
              </ListItemButton>
            </ListItem>
          ))}
        </List>
      )}
    </Box>
  );
}

/**
 * The user's rooms on the right (4.1.1). Inside a room it starts collapsed (`compact`), accordion style,
 * so the member list below gets the space.
 */
export function RoomsSidebar({ compact = false, currentId }: { compact?: boolean; currentId?: number }) {
  const { rooms, invitations } = useRooms();
  const { roomsTotal } = useUnread();
  const [expanded, setExpanded] = useState(!compact);
  const [creating, setCreating] = useState(false);
  const publicRooms = rooms?.filter((r) => r.visibility === "public") ?? [];
  const privateRooms = rooms?.filter((r) => r.visibility === "private") ?? [];
  const pending = invitations?.length ?? 0;

  return (
    <>
      {/* MUI wraps the summary button in an h3; make that the h2 so heading levels stay in order. */}
      <Accordion
        expanded={expanded}
        onChange={(_, open) => setExpanded(open)}
        disableGutters
        slotProps={{ heading: { component: "h2" } }}
      >
        <AccordionSummary aria-controls="rooms-panel" id="rooms-header" expandIcon={<span aria-hidden="true">▾</span>}>
          <Typography component="span" variant="subtitle1" sx={{ fontWeight: 600 }}>
            Rooms
          </Typography>
          {/* Still visible when the list is collapsed inside a room (4.1.1). */}
          <UnreadBadge count={roomsTotal} />
        </AccordionSummary>
        <AccordionDetails id="rooms-panel">
          {rooms === null ? (
            <Typography variant="body2" role="status">
              Loading rooms…
            </Typography>
          ) : (
            <>
              <RoomGroup title="Public rooms" rooms={publicRooms} currentId={currentId} />
              <RoomGroup title="Private rooms" rooms={privateRooms} currentId={currentId} />
            </>
          )}
          {pending > 0 && (
            <Box sx={{ mb: 1 }}>
              <Link component={RouterLink} to="/rooms/private" aria-label={`Invitations: ${pending} pending`}>
                <Badge badgeContent={pending} color="primary" sx={{ pr: 1.5 }}>
                  Invitations
                </Badge>
              </Link>
            </Box>
          )}
          <Box sx={{ display: "flex", gap: 1, flexWrap: "wrap" }}>
            <Button variant="contained" size="small" onClick={() => setCreating(true)}>
              Create room
            </Button>
            <Button size="small" component={RouterLink} to="/rooms">
              Browse public rooms
            </Button>
          </Box>
        </AccordionDetails>
      </Accordion>
      <CreateRoomDialog open={creating} onClose={() => setCreating(false)} />
    </>
  );
}
