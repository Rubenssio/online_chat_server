import { useState } from "react";
import { Link as RouterLink, useNavigate } from "react-router";

import { Alert, Box, Button, Link, List, ListItem, ListItemText, Paper, Typography } from "@mui/material";

import { errorMessage } from "../api/client";
import { roomsApi, type Invitation } from "../api/rooms";
import { ChatLayout } from "../components/ChatLayout";
import { useRooms } from "../rooms/RoomsContext";
import { usePageTitle } from "../components/usePageTitle";

/** Private rooms (2.4.4, 2.4.9): pending invitations to accept or decline, and the user's private rooms. */
export function PrivateRoomsPage() {
  usePageTitle("Private rooms");
  const navigate = useNavigate();
  const { rooms, invitations, reload } = useRooms();
  const [error, setError] = useState<string | null>(null);
  const privateRooms = rooms?.filter((r) => r.visibility === "private") ?? [];

  async function accept(invitation: Invitation) {
    setError(null);
    try {
      await roomsApi.join(invitation.room.id);
      await reload();
      void navigate(`/rooms/${invitation.room.id}`);
    } catch (err) {
      setError(errorMessage(err));
      await reload();
    }
  }

  async function decline(invitation: Invitation) {
    setError(null);
    try {
      await roomsApi.decline(invitation.room.id);
    } catch (err) {
      setError(errorMessage(err));
    }
    await reload();
  }

  return (
    <ChatLayout>
      <Paper sx={{ p: 3 }}>
        <Typography variant="h5" component="h1" gutterBottom>
          Private rooms
        </Typography>
        <Typography sx={{ mb: 2 }}>Private rooms are not listed in the catalog. You join them by invitation.</Typography>
        {error && (
          <Alert severity="error" role="alert" sx={{ mb: 2 }}>
            {error}
          </Alert>
        )}
        <Typography variant="h6" component="h2">
          Invitations
        </Typography>
        <Box role="status" aria-live="polite">
          {invitations !== null && invitations.length === 0 && (
            <Typography color="text.secondary">No pending invitations.</Typography>
          )}
        </Box>
        <List aria-label="Invitations">
          {invitations?.map((inv) => (
            <ListItem
              key={inv.room.id}
              divider
              secondaryAction={
                <Box sx={{ display: "flex", gap: 1 }}>
                  <Button variant="contained" size="small" onClick={() => void accept(inv)} aria-label={`Accept invitation to ${inv.room.name}`}>
                    Accept
                  </Button>
                  <Button size="small" onClick={() => void decline(inv)} aria-label={`Decline invitation to ${inv.room.name}`}>
                    Decline
                  </Button>
                </Box>
              }
            >
              <ListItemText
                primary={`# ${inv.room.name}`}
                secondary={`Invited by ${inv.invited_by?.username ?? "a deleted user"}${inv.room.description ? ` · ${inv.room.description}` : ""}`}
                sx={{ pr: 22 }}
              />
            </ListItem>
          ))}
        </List>
        <Typography variant="h6" component="h2" sx={{ mt: 2 }}>
          Your private rooms
        </Typography>
        {rooms !== null && privateRooms.length === 0 && (
          <Typography color="text.secondary">You are not in any private room.</Typography>
        )}
        <List>
          {privateRooms.map((room) => (
            <ListItem key={room.id} divider>
              <Link component={RouterLink} to={`/rooms/${room.id}`}>
                # {room.name}
              </Link>
            </ListItem>
          ))}
        </List>
      </Paper>
    </ChatLayout>
  );
}
