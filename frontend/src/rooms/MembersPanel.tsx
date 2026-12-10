import { useState } from "react";

import { Alert, Box, Button, List, ListItem, Paper, Typography } from "@mui/material";

import { errorMessage } from "../api/client";
import { contactsApi } from "../api/contacts";
import type { Member, Room } from "../api/rooms";
import { PresenceIndicator } from "../components/PresenceIndicator";
import { useContacts } from "../contacts/ContactsContext";
import { useRealtime } from "../realtime/RealtimeContext";

const ROLE_LABEL = { owner: "owner", admin: "admin", member: "" } as const;

/**
 * Room info and members with their presence (4.1.1, wireframe right column). Each member who is not yet a
 * friend has an "Add friend" button (friend request from the room's user list, 2.3.2).
 */
export function MembersPanel({ room, members, meId }: { room: Room; members: Member[]; meId: number }) {
  const { statusOf } = useRealtime();
  const { friends, requests, reload } = useContacts();
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const admins = members.filter((m) => m.role !== "member");
  const known = new Set([
    meId,
    ...(friends ?? []).map((f) => f.user.id),
    ...(requests?.outgoing ?? []).map((r) => r.user.id),
  ]);

  async function addFriend(member: Member) {
    setResult(null);
    try {
      const { status } = await contactsApi.sendRequest(member.username, "");
      setResult({
        ok: true,
        text: status === "friends" ? `You and ${member.username} are now friends.` : `Friend request sent to ${member.username}.`,
      });
      await reload();
    } catch (err) {
      setResult({ ok: false, text: errorMessage(err) });
    }
  }

  return (
    <Paper component="section" aria-labelledby="members-heading" sx={{ p: 2 }}>
      <Typography variant="subtitle1" component="h2" sx={{ fontWeight: 600 }}>
        Room info
      </Typography>
      <Typography variant="body2">{room.visibility === "public" ? "Public room" : "Private room"}</Typography>
      <Typography variant="body2">Owner: {room.owner.username}</Typography>
      <Typography variant="body2" sx={{ mb: 1 }}>
        Admins: {admins.map((m) => m.username).join(", ")}
      </Typography>
      <Typography variant="subtitle1" component="h2" id="members-heading" sx={{ fontWeight: 600 }}>
        Members ({members.length})
      </Typography>
      {result && (
        <Alert severity={result.ok ? "success" : "error"} role={result.ok ? "status" : "alert"} sx={{ my: 1 }} onClose={() => setResult(null)}>
          {result.text}
        </Alert>
      )}
      <List dense disablePadding aria-labelledby="members-heading">
        {members.map((member) => (
          <ListItem key={member.id} disableGutters sx={{ gap: 1 }} data-member={member.username}>
            <Box component="span" sx={{ flexGrow: 1, overflow: "hidden", textOverflow: "ellipsis" }}>
              {member.username}
              {ROLE_LABEL[member.role] && (
                <Typography component="span" variant="caption" color="text.secondary">
                  {" "}
                  ({ROLE_LABEL[member.role]})
                </Typography>
              )}
            </Box>
            <PresenceIndicator status={statusOf(member.id)} />
            {friends !== null && !known.has(member.id) && (
              <Button
                size="small"
                sx={{ minWidth: 0, px: 0.75, py: 0, fontSize: "0.75rem" }}
                aria-label={`Add ${member.username} as a friend`}
                onClick={() => void addFriend(member)}
              >
                Add friend
              </Button>
            )}
          </ListItem>
        ))}
      </List>
    </Paper>
  );
}
