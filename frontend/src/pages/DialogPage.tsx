import { useCallback, useEffect, useState } from "react";
import { Link as RouterLink, useParams } from "react-router";

import { Alert, Box, Button, Link, Paper, Typography } from "@mui/material";

import { ApiError, errorMessage } from "../api/client";
import { contactsApi, type Dialog, type DialogState } from "../api/contacts";
import { ChatLayout } from "../components/ChatLayout";
import { PresenceIndicator } from "../components/PresenceIndicator";
import { usePageTitle } from "../components/usePageTitle";
import { RoomsSidebar } from "../rooms/RoomsSidebar";
import { ContactsSidebar } from "../contacts/ContactsSidebar";
import { useContacts } from "../contacts/ContactsContext";
import { ChatView } from "../messages/ChatView";
import { useRealtime } from "../realtime/RealtimeContext";
import { UserActionDialog } from "./ContactsPage";

const READ_ONLY: Record<DialogState, string | null> = {
  active: null,
  not_friends: "You are not friends, so you cannot send messages here. The history stays visible.",
  blocked: "This conversation is frozen because one of you banned the other. The history stays visible.",
};

export function DialogPage({ meId }: { meId: number }) {
  const params = useParams();
  const peerId = Number(params.id);
  return Number.isInteger(peerId) && peerId > 0 && peerId !== meId ? (
    // A fresh component per peer, so no state leaks from one dialog into the next.
    <DialogView key={peerId} peerId={peerId} meId={meId} />
  ) : (
    <Missing />
  );
}

function Missing() {
  usePageTitle("Dialog not available");
  return (
    <ChatLayout>
      <Paper sx={{ p: 3 }}>
        <Typography variant="h5" component="h1" gutterBottom>
          Dialog not available
        </Typography>
        <Alert severity="info" role="alert">
          This user does not exist.
        </Alert>
        <Link component={RouterLink} to="/contacts" sx={{ display: "inline-block", mt: 2 }}>
          Go to contacts
        </Link>
      </Paper>
    </ChatLayout>
  );
}

/** A personal dialog (2.5.1): the same chat as a room, with two fixed participants and no admins. */
function DialogView({ peerId, meId }: { peerId: number; meId: number }) {
  const { subscribe, statusOf } = useRealtime();
  const { bans, requests, reload: reloadContacts } = useContacts();
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const [missing, setMissing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [pending, setPending] = useState<"remove" | "ban" | null>(null);
  usePageTitle(dialog ? dialog.peer.username : null);

  const load = useCallback(async () => {
    try {
      setDialog(await contactsApi.dialog(peerId));
    } catch (err) {
      if (err instanceof ApiError && (err.status === 404 || err.status === 409)) setMissing(true);
      else setError(errorMessage(err));
    }
  }, [peerId]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch; state changes after the request
    void load();
    return subscribe((frame) => {
      if (frame.type === "ready" || frame.type === "contacts_changed") void load();
    });
  }, [load, subscribe]);

  const aside = (
    <>
      <RoomsSidebar compact />
      <ContactsSidebar currentPeerId={peerId} />
    </>
  );
  if (missing) return <Missing />;
  if (!dialog) {
    return (
      <ChatLayout aside={aside}>
        <Typography role="status">{error ?? "Loading dialog…"}</Typography>
      </ChatLayout>
    );
  }

  const peer = dialog.peer;
  const iBanned = bans?.some((b) => b.user.id === peer.id) ?? false;
  const requested = requests?.outgoing.some((r) => r.user.id === peer.id) ?? false;

  async function run(action: () => Promise<unknown>, done?: string) {
    setError(null);
    setNotice(null);
    try {
      await action();
      if (done) setNotice(done);
      await Promise.all([load(), reloadContacts()]);
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  return (
    <ChatLayout aside={aside}>
      <Paper sx={{ p: 2, mb: 2 }}>
        <Box sx={{ display: "flex", alignItems: "center", gap: 1, flexWrap: "wrap" }}>
          <Typography variant="h5" component="h1" sx={{ flexGrow: 1 }}>
            {peer.username}
          </Typography>
          <PresenceIndicator status={statusOf(peer.id)} />
          {dialog.state === "active" && (
            <Button size="small" onClick={() => setPending("remove")}>
              Remove friend
            </Button>
          )}
          {dialog.state === "not_friends" && !requested && (
            <Button
              size="small"
              variant="outlined"
              onClick={() => void run(() => contactsApi.sendRequest(peer.username, ""), "Friend request sent.")}
            >
              Add friend
            </Button>
          )}
          {iBanned ? (
            <Button size="small" onClick={() => void run(() => contactsApi.unban(peer.id))}>
              Unban
            </Button>
          ) : (
            <Button size="small" color="error" onClick={() => setPending("ban")}>
              Ban
            </Button>
          )}
        </Box>
        <Typography variant="body2" color="text.secondary">
          Personal messages
        </Typography>
        {error && (
          <Alert severity="error" role="alert" sx={{ mt: 1 }}>
            {error}
          </Alert>
        )}
        {notice && (
          <Alert severity="success" role="status" sx={{ mt: 1 }}>
            {notice}
          </Alert>
        )}
      </Paper>
      <ChatView
        target={{ kind: "dialog", peerId: peer.id }}
        meId={meId}
        canModerate={false}
        readOnlyNotice={READ_ONLY[dialog.state]}
      />
      <UserActionDialog
        pending={pending ? { kind: pending, user: peer } : null}
        onClose={() => setPending(null)}
        onDone={async () => {
          await Promise.all([load(), reloadContacts()]);
        }}
      />
    </ChatLayout>
  );
}
