import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { roomsApi, type Invitation, type Room } from "../api/rooms";
import { useAuth } from "../auth/AuthContext";
import { useRealtime } from "../realtime/RealtimeContext";

type RoomsValue = {
  /** Rooms the user is a member of; null until loaded. */
  rooms: Room[] | null;
  /** Pending invitations to private rooms; null until loaded. */
  invitations: Invitation[] | null;
  reload: () => Promise<void>;
};

const RoomsContext = createContext<RoomsValue | null>(null);

/**
 * The signed-in user's rooms and invitations for the sidebar. Refetched when the server hints that they
 * changed (room_changed, room_removed, invitations_changed) and after every (re)connect, since frames
 * sent while the socket was down are lost.
 */
export function RoomsProvider({ children }: { children: ReactNode }) {
  const { state } = useAuth();
  const { subscribe } = useRealtime();
  const userId = state.status === "signedIn" ? state.user.id : null;
  const [rooms, setRooms] = useState<Room[] | null>(null);
  const [invitations, setInvitations] = useState<Invitation[] | null>(null);

  const loadRooms = useCallback(async () => {
    try {
      setRooms(await roomsApi.mine());
    } catch {
      // Keep what we had; the next hint or reconnect tries again.
    }
  }, []);
  const loadInvitations = useCallback(async () => {
    try {
      setInvitations(await roomsApi.invitations());
    } catch {
      // As above.
    }
  }, []);
  const reload = useCallback(async () => {
    await Promise.all([loadRooms(), loadInvitations()]);
  }, [loadRooms, loadInvitations]);

  useEffect(() => {
    if (userId === null) return;
    // Fetch on sign-in; state updates happen after the requests.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void reload();
    const unsubscribe = subscribe((frame) => {
      if (frame.type === "ready") void reload();
      else if (frame.type === "room_changed" || frame.type === "room_removed") void loadRooms();
      else if (frame.type === "invitations_changed") void loadInvitations();
    });
    return () => {
      unsubscribe();
      setRooms(null);
      setInvitations(null);
    };
  }, [userId, subscribe, reload, loadRooms, loadInvitations]);

  const value = useMemo(() => ({ rooms, invitations, reload }), [rooms, invitations, reload]);
  return <RoomsContext.Provider value={value}>{children}</RoomsContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components -- hook belongs with its provider
export function useRooms(): RoomsValue {
  const value = useContext(RoomsContext);
  if (!value) throw new Error("useRooms must be used inside RoomsProvider");
  return value;
}
