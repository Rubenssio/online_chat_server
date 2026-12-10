import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router";

import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle } from "@mui/material";

import { errorMessage } from "../api/client";
import { roomsApi } from "../api/rooms";
import { useRooms } from "./RoomsContext";
import { RoomForm, roomFieldsError, type RoomFields } from "./RoomForm";

const EMPTY: RoomFields = { name: "", description: "", visibility: "public" };

/** "Create room" (2.4.1, 2.4.2): the creator becomes the owner and lands in the new room. */
export function CreateRoomDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { reload } = useRooms();
  const navigate = useNavigate();
  const [fields, setFields] = useState<RoomFields>(EMPTY);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function close() {
    setFields(EMPTY);
    setError(null);
    onClose();
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const problem = roomFieldsError(fields);
    if (problem) {
      setError(problem);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const room = await roomsApi.create({
        name: fields.name.trim(),
        description: fields.description.trim(),
        visibility: fields.visibility,
      });
      await reload();
      close();
      void navigate(`/rooms/${room.id}`);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onClose={close} aria-labelledby="create-room-title" fullWidth maxWidth="sm">
      <form onSubmit={(e) => void submit(e)} noValidate>
        <DialogTitle id="create-room-title">Create room</DialogTitle>
        <DialogContent>
          {error && (
            <Alert severity="error" role="alert" sx={{ mb: 1 }}>
              {error}
            </Alert>
          )}
          <RoomForm fields={fields} onChange={setFields} />
        </DialogContent>
        <DialogActions>
          <Button onClick={close}>Cancel</Button>
          <Button type="submit" variant="contained" disabled={busy}>
            Create
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}
