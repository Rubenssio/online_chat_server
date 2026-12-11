import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useNavigate } from "react-router";

import {
  Alert,
  Box,
  Button,
  Dialog,
  DialogContent,
  DialogTitle,
  IconButton,
  Tab,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Tabs,
  TextField,
  Typography,
} from "@mui/material";

import { errorMessage } from "../api/client";
import { roomsApi, type Ban, type Member, type Room } from "../api/rooms";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { PresenceIndicator } from "../components/PresenceIndicator";
import { useRealtime } from "../realtime/RealtimeContext";
import { InviteForm } from "./InviteForm";
import { RoomForm, roomFieldsError, type RoomFields } from "./RoomForm";
import { useRooms } from "./RoomsContext";

type TabKey = "members" | "admins" | "bans" | "invitations" | "settings";
type Confirm = { title: string; text: string; label: string; run: () => Promise<void> };

type Props = {
  open: boolean;
  onClose: () => void;
  room: Room;
  members: Member[];
  meId: number;
  /** Changes whenever the server says the room changed, so open tabs refetch. */
  version: number;
};

/** Manage Room modal (4.5, wireframe): members, admins, banned users, invitations, settings. */
export function ManageRoomDialog({ open, onClose, room, members, meId, version }: Props) {
  const [tab, setTab] = useState<TabKey>("members");
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  const [error, setError] = useState<string | null>(null);
  const isOwner = room.my_role === "owner";

  /** Runs an action; shows the server's error in the dialog. The room view refreshes on room_changed. */
  const act = useCallback(async (action: () => Promise<unknown>) => {
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(errorMessage(err));
    }
  }, []);

  function ask(title: string, text: string, label: string, run: () => Promise<unknown>) {
    setConfirm({
      title,
      text,
      label,
      run: async () => {
        await run();
      },
    });
  }

  const shared = { room, members, meId, act, ask };
  return (
    <Dialog open={open} onClose={onClose} aria-labelledby="manage-room-title" fullWidth maxWidth="md">
      <DialogTitle id="manage-room-title" sx={{ pr: 6 }}>
        Manage room: # {room.name}
        <IconButton aria-label="Close" onClick={onClose} sx={{ position: "absolute", right: 8, top: 8 }}>
          <span aria-hidden="true">×</span>
        </IconButton>
      </DialogTitle>
      <DialogContent>
        <Tabs value={tab} onChange={(_, value: TabKey) => setTab(value)} aria-label="Manage room sections" variant="scrollable">
          <Tab value="members" label="Members" id="tab-members" />
          <Tab value="admins" label="Admins" id="tab-admins" />
          <Tab value="bans" label="Banned users" id="tab-bans" />
          <Tab value="invitations" label="Invitations" id="tab-invitations" />
          {isOwner && <Tab value="settings" label="Settings" id="tab-settings" />}
        </Tabs>
        {error && (
          <Alert severity="error" role="alert" sx={{ mt: 2 }} onClose={() => setError(null)}>
            {error}
          </Alert>
        )}
        {/* One panel, rendered for the selected tab only; so tabs carry no aria-controls to missing panels. */}
        <Box role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`} sx={{ pt: 2 }}>
          {tab === "members" && <MembersTab {...shared} />}
          {tab === "admins" && <AdminsTab {...shared} />}
          {tab === "bans" && <BansTab {...shared} version={version} />}
          {tab === "invitations" &&
            (room.visibility === "private" ? (
              <InviteForm roomId={room.id} />
            ) : (
              <Typography>Public rooms need no invitations: anyone can join from the catalog.</Typography>
            ))}
          {tab === "settings" && isOwner && <SettingsTab room={room} ask={ask} onDeleted={onClose} />}
        </Box>
      </DialogContent>
      {confirm && (
        <ConfirmDialog
          open
          title={confirm.title}
          text={confirm.text}
          confirmLabel={confirm.label}
          onConfirm={confirm.run}
          onClose={() => setConfirm(null)}
        />
      )}
    </Dialog>
  );
}

type TabProps = {
  room: Room;
  members: Member[];
  meId: number;
  act: (action: () => Promise<unknown>) => Promise<void>;
  ask: (title: string, text: string, label: string, run: () => Promise<unknown>) => void;
};

/** What the caller may do to `target` (docs/api.md M03; the server checks again). */
function permissions(room: Room, target: Member, meId: number) {
  const iAmAdmin = room.my_role === "owner" || room.my_role === "admin";
  const isSelf = target.id === meId;
  const canRemove = iAmAdmin && !isSelf && target.role !== "owner" && (room.my_role === "owner" || target.role === "member");
  return {
    makeAdmin: iAmAdmin && target.role === "member",
    removeAdmin: iAmAdmin && target.role === "admin",
    ban: canRemove,
    remove: canRemove,
  };
}

const ROLE_TEXT = { owner: "Owner", admin: "Admin", member: "Member" } as const;

function MembersTab({ room, members, meId, act, ask }: TabProps) {
  const { statusOf } = useRealtime();
  const [filter, setFilter] = useState("");
  const shown = members.filter((m) => m.username.toLowerCase().includes(filter.trim().toLowerCase()));
  return (
    <>
      <TextField label="Search member" size="small" value={filter} onChange={(e) => setFilter(e.target.value)} sx={{ mb: 1 }} />
      <TableContainer>
        <Table size="small" aria-label="Members">
          <TableHead>
            <TableRow>
              <TableCell>Username</TableCell>
              <TableCell>Status</TableCell>
              <TableCell>Role</TableCell>
              <TableCell>Actions</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {shown.map((member) => {
              const can = permissions(room, member, meId);
              const none = !can.makeAdmin && !can.removeAdmin && !can.ban && !can.remove;
              return (
                <TableRow key={member.id}>
                  <TableCell>{member.username}</TableCell>
                  <TableCell>
                    <PresenceIndicator status={statusOf(member.id)} />
                  </TableCell>
                  <TableCell>{ROLE_TEXT[member.role]}</TableCell>
                  <TableCell>
                    <Box sx={{ display: "flex", gap: 1, flexWrap: "wrap" }}>
                      {none && <span aria-label="No actions">–</span>}
                      {can.makeAdmin && (
                        <Button size="small" onClick={() => void act(() => roomsApi.makeAdmin(room.id, member.id))} aria-label={`Make admin (${member.username})`}>
                          Make admin
                        </Button>
                      )}
                      {can.removeAdmin && (
                        <Button size="small" onClick={() => void act(() => roomsApi.removeAdmin(room.id, member.id))} aria-label={`Remove admin status from ${member.username}`}>
                          Remove admin
                        </Button>
                      )}
                      {can.ban && (
                        <Button
                          size="small"
                          color="error"
                          aria-label={`Ban ${member.username}`}
                          onClick={() =>
                            ask(`Ban ${member.username}?`, `${member.username} will be removed from # ${room.name} and cannot rejoin until unbanned.`, "Ban", () => roomsApi.ban(room.id, member.id))
                          }
                        >
                          Ban
                        </Button>
                      )}
                      {can.remove && (
                        <Button
                          size="small"
                          color="error"
                          aria-label={`Remove from room (${member.username})`}
                          onClick={() =>
                            ask(
                              `Remove ${member.username}?`,
                              `Removing a member is a ban: ${member.username} cannot rejoin # ${room.name} until removed from the ban list.`,
                              "Remove",
                              () => roomsApi.removeMember(room.id, member.id),
                            )
                          }
                        >
                          Remove from room
                        </Button>
                      )}
                    </Box>
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </TableContainer>
    </>
  );
}

function AdminsTab({ room, members, meId, act }: TabProps) {
  const admins = members.filter((m) => m.role !== "member");
  return (
    <>
      <Typography sx={{ mb: 1 }}>Current admins: {admins.map((m) => m.username).join(", ")}</Typography>
      <Box component="ul" sx={{ pl: 2 }}>
        {admins.map((admin) => (
          <Box component="li" key={admin.id} sx={{ mb: 1 }}>
            {admin.username}
            {admin.role === "owner" ? (
              <Typography component="span" color="text.secondary">
                {" "}
                = owner (cannot lose admin rights)
              </Typography>
            ) : (
              <Button
                size="small"
                sx={{ ml: 1 }}
                onClick={() => void act(() => roomsApi.removeAdmin(room.id, admin.id))}
                aria-label={
                  admin.id === meId ? `Step down: remove admin status from ${admin.username}` : `Remove admin status from ${admin.username}`
                }
              >
                {admin.id === meId ? "Step down" : "Remove admin"}
              </Button>
            )}
          </Box>
        ))}
      </Box>
      <Typography variant="body2" color="text.secondary">
        Make a member an admin from the Members tab.
      </Typography>
    </>
  );
}

function formatTime(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}

function BansTab({ room, act, version }: TabProps & { version: number }) {
  const [bans, setBans] = useState<Ban[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setBans(await roomsApi.bans(room.id));
    } catch (err) {
      setError(errorMessage(err));
    }
  }, [room.id]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch; state changes after the request
    void load();
  }, [load, version]);

  if (error) return <Alert severity="error">{error}</Alert>;
  if (bans === null) return <Typography role="status">Loading…</Typography>;
  if (bans.length === 0) return <Typography>Nobody is banned from this room.</Typography>;
  return (
    <TableContainer>
      <Table size="small" aria-label="Banned users">
        <TableHead>
          <TableRow>
            <TableCell>Username</TableCell>
            <TableCell>Banned by</TableCell>
            <TableCell>Date/time</TableCell>
            <TableCell>Actions</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {bans.map((ban) => (
            <TableRow key={ban.user.id}>
              <TableCell>{ban.user.username}</TableCell>
              <TableCell>{ban.banned_by?.username ?? "(deleted user)"}</TableCell>
              <TableCell>{formatTime(ban.created_at)}</TableCell>
              <TableCell>
                <Button
                  size="small"
                  aria-label={`Unban ${ban.user.username}`}
                  onClick={() =>
                    void act(async () => {
                      await roomsApi.unban(room.id, ban.user.id);
                      await load();
                    })
                  }
                >
                  Unban
                </Button>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
}

function SettingsTab({ room, ask, onDeleted }: { room: Room; ask: TabProps["ask"]; onDeleted: () => void }) {
  const navigate = useNavigate();
  const { reload } = useRooms();
  const [fields, setFields] = useState<RoomFields>({
    name: room.name,
    description: room.description,
    visibility: room.visibility,
  });
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);

  async function save(event: FormEvent) {
    event.preventDefault();
    const problem = roomFieldsError(fields);
    if (problem) {
      setResult({ ok: false, text: problem });
      return;
    }
    try {
      await roomsApi.update(room.id, {
        name: fields.name.trim(),
        description: fields.description.trim(),
        visibility: fields.visibility,
      });
      setResult({ ok: true, text: "Changes saved." });
    } catch (err) {
      setResult({ ok: false, text: errorMessage(err) });
    }
  }

  return (
    <Box component="form" onSubmit={(e) => void save(e)} noValidate>
      <RoomForm fields={fields} onChange={setFields} />
      <Box role="status" aria-live="polite" sx={{ mt: 1 }}>
        {result && <Alert severity={result.ok ? "success" : "error"}>{result.text}</Alert>}
      </Box>
      <Box sx={{ display: "flex", justifyContent: "space-between", mt: 2 }}>
        <Button type="submit" variant="contained">
          Save changes
        </Button>
        <Button
          color="error"
          variant="outlined"
          onClick={() =>
            ask(
              `Delete # ${room.name}?`,
              "The room, all its messages and all its files and images are deleted permanently. This cannot be undone.",
              "Delete room",
              async () => {
                await roomsApi.remove(room.id);
                onDeleted();
                await reload();
                void navigate("/");
              },
            )
          }
        >
          Delete room
        </Button>
      </Box>
    </Box>
  );
}
