import { useCallback, useEffect, useRef, useState } from "react";
import { Link as RouterLink, useNavigate, useParams } from "react-router";

import { Alert, Box, Button, Chip, Link, Paper, Typography } from "@mui/material";

import { ApiError, errorMessage } from "../api/client";
import { roomsApi, type Member, type Room } from "../api/rooms";
import { ChatLayout } from "../components/ChatLayout";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { usePageTitle } from "../components/usePageTitle";
import { ChatView } from "../messages/ChatView";
import { useRealtime } from "../realtime/RealtimeContext";
import { InviteForm } from "../rooms/InviteForm";
import { ManageRoomDialog } from "../rooms/ManageRoomDialog";
import { ContactsSidebar } from "../contacts/ContactsSidebar";
import { MembersPanel } from "../rooms/MembersPanel";
import { useRooms } from "../rooms/RoomsContext";
import { RoomsSidebar } from "../rooms/RoomsSidebar";

const REMOVED_TEXT = {
  left: "You left this room.",
  banned: "You were removed from this room by an admin and cannot rejoin unless they unban you.",
  deleted: "This room was deleted.",
} as const;

type Removed = keyof typeof REMOVED_TEXT;

/** One room: header, messages, members with presence, and the room's actions (2.4.x). */
export function RoomPage({ meId }: { meId: number }) {
  const params = useParams();
  const roomId = Number(params.id);
  return Number.isInteger(roomId) && roomId > 0 ? (
    // A fresh component per room, so no state leaks from one room into the next.
    <RoomView key={roomId} roomId={roomId} meId={meId} />
  ) : (
    <NotFound />
  );
}

function NotFound({ text = "This room does not exist or you have no access to it." }: { text?: string }) {
  usePageTitle("Room not available");
  return (
    <ChatLayout>
      <Paper sx={{ p: 3 }}>
        <Typography variant="h5" component="h1" gutterBottom>
          Room not available
        </Typography>
        <Alert severity="info" role="alert">
          {text}
        </Alert>
        <Link component={RouterLink} to="/rooms" sx={{ display: "inline-block", mt: 2 }}>
          Browse public rooms
        </Link>
      </Paper>
    </ChatLayout>
  );
}

function RoomView({ roomId, meId }: { roomId: number; meId: number }) {
  const navigate = useNavigate();
  const { subscribe } = useRealtime();
  const { reload: reloadRooms } = useRooms();
  const [room, setRoom] = useState<Room | null>(null);
  const [members, setMembers] = useState<Member[]>([]);
  const [missing, setMissing] = useState(false);
  const [removed, setRemoved] = useState<Removed | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const [managing, setManaging] = useState(false);
  const [inviting, setInviting] = useState(false);
  const [confirmLeave, setConfirmLeave] = useState(false);
  usePageTitle(room ? `# ${room.name}` : null);

  // Loads are numbered; only a load that started after the removal may clear its notice (an older answer
  // could still show the old membership).
  const loadSeq = useRef(0);
  const removedAtSeq = useRef(0);

  const load = useCallback(async () => {
    const seq = ++loadSeq.current;
    try {
      const next = await roomsApi.get(roomId);
      setRoom(next);
      // Back in the room (unbanned and rejoined, e.g. from another tab): the "removed" notice no longer applies.
      if (next.my_role !== null && seq > removedAtSeq.current) setRemoved(null);
      setMembers(next.my_role ? await roomsApi.members(roomId) : []);
    } catch (err) {
      if (err instanceof ApiError && (err.status === 404 || err.status === 403)) setMissing(true);
      else setError(errorMessage(err));
    }
  }, [roomId]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch; state changes after the request
    void load();
    return subscribe((frame) => {
      if (frame.type === "ready" || (frame.type === "room_changed" && frame.room_id === roomId)) {
        setVersion((v) => v + 1);
        void load();
      } else if (frame.type === "room_removed" && frame.room_id === roomId) {
        setManaging(false);
        removedAtSeq.current = loadSeq.current;
        setRemoved(frame.reason);
      }
    });
  }, [roomId, load, subscribe]);

  async function join() {
    setError(null);
    try {
      await roomsApi.join(roomId);
      await Promise.all([load(), reloadRooms()]);
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  async function leave() {
    await roomsApi.leave(roomId);
    await reloadRooms();
    void navigate("/");
  }

  if (removed) return <NotFound text={REMOVED_TEXT[removed]} />;
  if (missing) return <NotFound />;
  if (!room) {
    return (
      <ChatLayout aside={<RoomsSidebar compact currentId={roomId} />}>
        <Typography role="status">{error ?? "Loading room…"}</Typography>
      </ChatLayout>
    );
  }

  const isMember = room.my_role !== null;
  const isAdmin = room.my_role === "owner" || room.my_role === "admin";
  const aside = (
    <>
      <RoomsSidebar compact currentId={roomId} />
      {isMember && <MembersPanel room={room} members={members} meId={meId} />}
      <ContactsSidebar />
    </>
  );

  return (
    <ChatLayout aside={aside}>
      <Paper sx={{ p: 2, mb: 2 }}>
        <Box sx={{ display: "flex", alignItems: "center", gap: 1, flexWrap: "wrap" }}>
          <Typography variant="h5" component="h1" sx={{ flexGrow: 1, overflowWrap: "anywhere" }}>
            # {room.name}
          </Typography>
          <Chip size="small" label={room.visibility === "public" ? "Public" : "Private"} />
        </Box>
        {room.description && (
          <Typography color="text.secondary" sx={{ whiteSpace: "pre-line", mt: 0.5 }}>
            {room.description}
          </Typography>
        )}
        <Box sx={{ display: "flex", gap: 1, mt: 1.5, flexWrap: "wrap" }}>
          {!isMember && (
            <Button variant="contained" onClick={() => void join()}>
              Join room
            </Button>
          )}
          {isMember && room.visibility === "private" && (
            <Button variant="outlined" onClick={() => setInviting((v) => !v)} aria-expanded={inviting}>
              Invite user
            </Button>
          )}
          {isAdmin && (
            <Button variant="outlined" onClick={() => setManaging(true)}>
              Manage room
            </Button>
          )}
          {isMember && room.my_role !== "owner" && (
            <Button color="error" onClick={() => setConfirmLeave(true)}>
              Leave room
            </Button>
          )}
        </Box>
        {inviting && <InviteForm roomId={roomId} />}
        {error && (
          <Alert severity="error" role="alert" sx={{ mt: 2 }}>
            {error}
          </Alert>
        )}
      </Paper>
      {isMember ? (
        <ChatView target={{ kind: "room", roomId }} meId={meId} canModerate={isAdmin} />
      ) : (
        <Paper sx={{ p: 3, minHeight: 240, display: "flex", alignItems: "center", justifyContent: "center" }}>
          <Typography color="text.secondary">
            {`${room.member_count} member${room.member_count === 1 ? "" : "s"}. Join the room to read and send messages.`}
          </Typography>
        </Paper>
      )}
      {isAdmin && (
        <ManageRoomDialog
          open={managing}
          onClose={() => setManaging(false)}
          room={room}
          members={members}
          meId={meId}
          version={version}
        />
      )}
      <ConfirmDialog
        open={confirmLeave}
        title={`Leave # ${room.name}?`}
        text={room.visibility === "private" ? "You will need a new invitation to come back." : "You can join again from the catalog."}
        confirmLabel="Leave"
        onConfirm={leave}
        onClose={() => setConfirmLeave(false)}
      />
    </ChatLayout>
  );
}
