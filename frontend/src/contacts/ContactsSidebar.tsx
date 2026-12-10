import { Link as RouterLink } from "react-router";

import { Badge, Box, Button, Link, List, ListItem, ListItemButton, ListItemText, Paper, Typography } from "@mui/material";

import type { UserRef } from "../api/rooms";
import { PresenceIndicator } from "../components/PresenceIndicator";
import { useRealtime } from "../realtime/RealtimeContext";
import { UnreadBadge } from "../unread/UnreadBadge";
import { useUnread } from "../unread/UnreadContext";
import { useContacts } from "./ContactsContext";

function PeerLink({ user, currentPeerId, note }: { user: UserRef; currentPeerId?: number; note?: string }) {
  const { statusOf } = useRealtime();
  const { countOf } = useUnread();
  const current = user.id === currentPeerId;
  return (
    <ListItem disablePadding>
      <ListItemButton
        component={RouterLink}
        to={`/dialogs/${user.id}`}
        selected={current}
        aria-current={current ? "page" : undefined}
        sx={{ gap: 1 }}
      >
        <PresenceIndicator status={statusOf(user.id)} hideLabel />
        <ListItemText primary={user.username} secondary={note} />
        <UnreadBadge count={countOf({ kind: "dialog", peerId: user.id })} />
      </ListItemButton>
    </ListItem>
  );
}

/**
 * Contacts on the right, below the rooms (4.1.1, wireframe CONTACTS): friends with presence, then dialogs
 * with people who are no longer friends (their history stays readable), and a link to pending requests.
 */
export function ContactsSidebar({ currentPeerId }: { currentPeerId?: number }) {
  const { friends, requests, dialogs } = useContacts();
  const friendIds = new Set(friends?.map((f) => f.user.id));
  const others = dialogs?.filter((d) => !friendIds.has(d.peer.id)) ?? [];
  const incoming = requests?.incoming.length ?? 0;

  return (
    <Paper component="section" aria-labelledby="contacts-heading" sx={{ p: 2 }}>
      <Typography id="contacts-heading" component="h2" variant="subtitle1" sx={{ fontWeight: 600 }}>
        Contacts
      </Typography>
      {friends === null ? (
        <Typography variant="body2" color="text.secondary">
          Loading contacts…
        </Typography>
      ) : friends.length === 0 ? (
        <Typography variant="body2" color="text.secondary">
          No friends yet.
        </Typography>
      ) : (
        <List dense disablePadding aria-label="Friends">
          {friends.map((f) => (
            <PeerLink key={f.user.id} user={f.user} currentPeerId={currentPeerId} />
          ))}
        </List>
      )}
      {others.length > 0 && (
        <>
          <Typography variant="overline" component="h3">
            Other dialogs
          </Typography>
          <List dense disablePadding aria-label="Other dialogs">
            {others.map((d) => (
              <PeerLink
                key={d.peer.id}
                user={d.peer}
                currentPeerId={currentPeerId}
                note={d.state === "blocked" ? "blocked" : "not a friend"}
              />
            ))}
          </List>
        </>
      )}
      <Box sx={{ display: "flex", gap: 1, alignItems: "center", flexWrap: "wrap", mt: 1 }}>
        {incoming > 0 && (
          <Link component={RouterLink} to="/contacts" aria-label={`Friend requests: ${incoming} pending`}>
            <Badge badgeContent={incoming} color="primary" sx={{ pr: 1.5 }}>
              Friend requests
            </Badge>
          </Link>
        )}
        <Button size="small" component={RouterLink} to="/contacts">
          Manage contacts
        </Button>
      </Box>
    </Paper>
  );
}
