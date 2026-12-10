import { Box, List, ListItem, Paper, Typography } from "@mui/material";

import type { Member, Room } from "../api/rooms";
import { PresenceIndicator } from "../components/PresenceIndicator";
import { useRealtime } from "../realtime/RealtimeContext";

const ROLE_LABEL = { owner: "owner", admin: "admin", member: "" } as const;

/** Room info and members with their presence (4.1.1, wireframe right column). */
export function MembersPanel({ room, members }: { room: Room; members: Member[] }) {
  const { statusOf } = useRealtime();
  const admins = members.filter((m) => m.role !== "member");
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
          </ListItem>
        ))}
      </List>
    </Paper>
  );
}
