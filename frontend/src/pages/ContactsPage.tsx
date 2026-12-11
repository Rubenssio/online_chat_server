import { useState, type FormEvent } from "react";
import { Link as RouterLink } from "react-router";

import { Alert, Box, Button, List, ListItem, Paper, Stack, TextField, Typography } from "@mui/material";

import { errorMessage } from "../api/client";
import { contactsApi } from "../api/contacts";
import type { UserRef } from "../api/rooms";
import { ChatLayout } from "../components/ChatLayout";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { PresenceIndicator } from "../components/PresenceIndicator";
import { useContacts } from "../contacts/ContactsContext";
import { useRealtime } from "../realtime/RealtimeContext";
import { usePageTitle } from "../components/usePageTitle";

const MAX_REQUEST_TEXT = 500;

function AddFriendForm() {
  const { reload } = useContacts();
  const [username, setUsername] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const name = username.trim();
    if (!name || busy) return;
    setBusy(true);
    setResult(null);
    try {
      const { status } = await contactsApi.sendRequest(name, text);
      setResult({
        ok: true,
        text: status === "friends" ? `You and ${name} are now friends.` : `Friend request sent to ${name}.`,
      });
      setUsername("");
      setText("");
      await reload();
    } catch (err) {
      setResult({ ok: false, text: errorMessage(err) });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Box component="form" onSubmit={(e) => void submit(e)} aria-labelledby="add-friend-heading" noValidate>
      <Typography id="add-friend-heading" variant="h6" component="h2" gutterBottom>
        Add a friend
      </Typography>
      <Stack spacing={1.5}>
        <TextField
          label="Username"
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          size="small"
          required
          slotProps={{ htmlInput: { maxLength: 64 } }}
        />
        <TextField
          label="Message (optional)"
          value={text}
          onChange={(e) => setText(e.target.value)}
          size="small"
          multiline
          minRows={2}
          slotProps={{ htmlInput: { maxLength: MAX_REQUEST_TEXT } }}
          helperText={`${text.length}/${MAX_REQUEST_TEXT}`}
        />
        <Box>
          <Button type="submit" variant="contained" disabled={!username.trim() || busy}>
            Send friend request
          </Button>
        </Box>
        {result && (
          <Alert severity={result.ok ? "success" : "error"} role={result.ok ? "status" : "alert"}>
            {result.text}
          </Alert>
        )}
      </Stack>
    </Box>
  );
}

type Pending = { kind: "remove" | "ban"; user: UserRef };

/** Contacts (2.3): add by username, answer requests, the friend list with presence, bans. */
export function ContactsPage() {
  usePageTitle("Contacts");
  const { friends, requests, bans, reload } = useContacts();
  const { statusOf } = useRealtime();
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);

  async function act(action: () => Promise<unknown>) {
    setError(null);
    try {
      await action();
      await reload();
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  return (
    <ChatLayout>
      <Paper sx={{ p: 3 }}>
        <Typography variant="h5" component="h1" gutterBottom>
          Contacts
        </Typography>
        {error && (
          <Alert severity="error" role="alert" sx={{ mb: 2 }}>
            {error}
          </Alert>
        )}
        <AddFriendForm />

        <Box component="section" aria-labelledby="incoming-heading" sx={{ mt: 3 }}>
          <Typography id="incoming-heading" variant="h6" component="h2">
            Incoming requests
          </Typography>
          {!requests?.incoming.length ? (
            <Typography color="text.secondary">No pending requests.</Typography>
          ) : (
            <List aria-labelledby="incoming-heading">
              {requests.incoming.map((r) => (
                <ListItem key={r.user.id} disableGutters sx={{ gap: 1, flexWrap: "wrap" }}>
                  <Box sx={{ flexGrow: 1, minWidth: 0 }}>
                    <Typography sx={{ fontWeight: 600 }}>{r.user.username}</Typography>
                    {r.text && (
                      <Typography variant="body2" color="text.secondary" sx={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
                        {r.text}
                      </Typography>
                    )}
                  </Box>
                  <Button
                    size="small"
                    variant="contained"
                    aria-label={`Accept friend request from ${r.user.username}`}
                    onClick={() => void act(() => contactsApi.accept(r.user.id))}
                  >
                    Accept
                  </Button>
                  <Button
                    size="small"
                    aria-label={`Decline friend request from ${r.user.username}`}
                    onClick={() => void act(() => contactsApi.dropRequest(r.user.id))}
                  >
                    Decline
                  </Button>
                </ListItem>
              ))}
            </List>
          )}
        </Box>

        {!!requests?.outgoing.length && (
          <Box component="section" aria-labelledby="outgoing-heading" sx={{ mt: 3 }}>
            <Typography id="outgoing-heading" variant="h6" component="h2">
              Sent requests
            </Typography>
            <List aria-labelledby="outgoing-heading">
              {requests.outgoing.map((r) => (
                <ListItem key={r.user.id} disableGutters sx={{ gap: 1 }}>
                  <Typography sx={{ flexGrow: 1 }}>{r.user.username} (waiting for confirmation)</Typography>
                  <Button
                    size="small"
                    aria-label={`Cancel friend request to ${r.user.username}`}
                    onClick={() => void act(() => contactsApi.dropRequest(r.user.id))}
                  >
                    Cancel
                  </Button>
                </ListItem>
              ))}
            </List>
          </Box>
        )}

        <Box component="section" aria-labelledby="friends-heading" sx={{ mt: 3 }}>
          <Typography id="friends-heading" variant="h6" component="h2">
            Friends {friends ? `(${friends.length})` : ""}
          </Typography>
          {friends === null ? (
            <Typography role="status">Loading…</Typography>
          ) : friends.length === 0 ? (
            <Typography color="text.secondary">No friends yet. Send a request above or from a room's member list.</Typography>
          ) : (
            <List aria-labelledby="friends-heading">
              {friends.map((f) => (
                <ListItem key={f.user.id} disableGutters sx={{ gap: 1, flexWrap: "wrap" }} data-friend={f.user.username}>
                  <Typography sx={{ fontWeight: 600 }}>{f.user.username}</Typography>
                  <Box sx={{ flexGrow: 1 }}>
                    <PresenceIndicator status={statusOf(f.user.id)} />
                  </Box>
                  <Button size="small" variant="outlined" component={RouterLink} to={`/dialogs/${f.user.id}`} aria-label={`Message ${f.user.username}`}>
                    Message
                  </Button>
                  <Button size="small" aria-label={`Remove ${f.user.username} from friends`} onClick={() => setPending({ kind: "remove", user: f.user })}>
                    Remove
                  </Button>
                  <Button size="small" color="error" aria-label={`Ban ${f.user.username}`} onClick={() => setPending({ kind: "ban", user: f.user })}>
                    Ban
                  </Button>
                </ListItem>
              ))}
            </List>
          )}
        </Box>

        <Box component="section" aria-labelledby="bans-heading" sx={{ mt: 3 }}>
          <Typography id="bans-heading" variant="h6" component="h2">
            Banned users
          </Typography>
          {!bans?.length ? (
            <Typography color="text.secondary">You have not banned anyone.</Typography>
          ) : (
            <List aria-labelledby="bans-heading">
              {bans.map((b) => (
                <ListItem key={b.user.id} disableGutters sx={{ gap: 1 }}>
                  <Typography sx={{ flexGrow: 1 }}>{b.user.username}</Typography>
                  <Button size="small" aria-label={`Unban ${b.user.username}`} onClick={() => void act(() => contactsApi.unban(b.user.id))}>
                    Unban
                  </Button>
                </ListItem>
              ))}
            </List>
          )}
        </Box>
      </Paper>
      <UserActionDialog pending={pending} onClose={() => setPending(null)} onDone={reload} />
    </ChatLayout>
  );
}

/** Confirmation for removing a friend or banning a user; shared with the dialog page. */
export function UserActionDialog({
  pending,
  onClose,
  onDone,
}: {
  pending: Pending | null;
  onClose: () => void;
  onDone: () => Promise<void>;
}) {
  const name = pending?.user.username ?? "";
  return (
    <ConfirmDialog
      open={pending !== null}
      title={pending?.kind === "ban" ? `Ban ${name}?` : `Remove ${name} from friends?`}
      text={
        pending?.kind === "ban"
          ? `${name} will not be able to contact you. Your friendship ends and your personal messages become read-only. You can unban later.`
          : `You will no longer be able to message each other. Your message history stays.`
      }
      confirmLabel={pending?.kind === "ban" ? "Ban" : "Remove"}
      onConfirm={async () => {
        if (!pending) return;
        if (pending.kind === "ban") await contactsApi.ban(pending.user.id);
        else await contactsApi.removeFriend(pending.user.id);
        await onDone();
      }}
      onClose={onClose}
    />
  );
}
