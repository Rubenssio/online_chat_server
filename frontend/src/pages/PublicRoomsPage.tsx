import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useNavigate } from "react-router";

import {
  Alert,
  Box,
  Button,
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from "@mui/material";

import { errorMessage } from "../api/client";
import { roomsApi, type Room } from "../api/rooms";
import { ChatLayout } from "../components/ChatLayout";
import { useRooms } from "../rooms/RoomsContext";
import { usePageTitle } from "../components/usePageTitle";

const PAGE = 50;

/** Public room catalog with search (2.4.3); join any public room unless banned. */
export function PublicRoomsPage() {
  usePageTitle("Public rooms");
  const navigate = useNavigate();
  const { reload } = useRooms();
  const [query, setQuery] = useState("");
  const [applied, setApplied] = useState("");
  const [items, setItems] = useState<Room[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (q: string, offset: number) => {
    setError(null);
    try {
      const page = await roomsApi.catalog(q, offset, PAGE);
      setItems((previous) => (offset === 0 || previous === null ? page.items : [...previous, ...page.items]));
      setTotal(page.total);
    } catch (err) {
      setError(errorMessage(err));
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch; state changes after the request
    void load(applied, 0);
  }, [applied, load]);

  function search(event: FormEvent) {
    event.preventDefault();
    setApplied(query.trim());
  }

  async function join(room: Room) {
    setError(null);
    try {
      await roomsApi.join(room.id);
      await reload();
      void navigate(`/rooms/${room.id}`);
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  return (
    <ChatLayout>
      <Paper sx={{ p: 3 }}>
        <Typography variant="h5" component="h1" gutterBottom>
          Public rooms
        </Typography>
        <Box component="form" role="search" onSubmit={search} sx={{ display: "flex", gap: 1, mb: 2 }}>
          <TextField
            label="Search rooms"
            size="small"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            slotProps={{ htmlInput: { maxLength: 100 } }}
            sx={{ flexGrow: 1 }}
          />
          <Button type="submit" variant="outlined">
            Search
          </Button>
        </Box>
        {error && (
          <Alert severity="error" role="alert" sx={{ mb: 2 }}>
            {error}
          </Alert>
        )}
        <Typography variant="body2" role="status" aria-live="polite" sx={{ mb: 1 }}>
          {items === null ? "Loading…" : `${total} room${total === 1 ? "" : "s"} found`}
        </Typography>
        {items && items.length > 0 && (
          <TableContainer>
            <Table size="small" aria-label="Public rooms">
              <TableHead>
                <TableRow>
                  <TableCell>Room</TableCell>
                  <TableCell>Description</TableCell>
                  <TableCell align="right">Members</TableCell>
                  <TableCell align="right">Action</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {items.map((room) => (
                  <TableRow key={room.id}>
                    <TableCell sx={{ fontWeight: 600 }}># {room.name}</TableCell>
                    <TableCell sx={{ whiteSpace: "pre-line" }}>{room.description}</TableCell>
                    <TableCell align="right">{room.member_count}</TableCell>
                    <TableCell align="right">
                      {room.my_role ? (
                        <Button size="small" onClick={() => void navigate(`/rooms/${room.id}`)} aria-label={`Open ${room.name}`}>
                          Open
                        </Button>
                      ) : (
                        <Button
                          size="small"
                          variant="contained"
                          onClick={() => void join(room)}
                          aria-label={`Join ${room.name}`}
                        >
                          Join
                        </Button>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        )}
        {items && items.length < total && (
          <Button sx={{ mt: 2 }} onClick={() => void load(applied, items.length)}>
            Show more
          </Button>
        )}
      </Paper>
    </ChatLayout>
  );
}
