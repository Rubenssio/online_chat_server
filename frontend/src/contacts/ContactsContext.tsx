import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { contactsApi, type Dialog, type Friend, type FriendRequests, type UserBan } from "../api/contacts";
import { useAuth } from "../auth/AuthContext";
import { useRealtime } from "../realtime/RealtimeContext";

type ContactsValue = {
  /** null until loaded. */
  friends: Friend[] | null;
  requests: FriendRequests | null;
  /** Users the signed-in user has banned. */
  bans: UserBan[] | null;
  /** Dialogs with at least one message, newest activity first. */
  dialogs: Dialog[] | null;
  reload: () => Promise<void>;
};

const ContactsContext = createContext<ContactsValue | null>(null);

/** A listed dialog got a message: update its `last_message_id` and keep newest activity first. */
function withNewMessage(dialogs: Dialog[], peerId: number, messageId: number): Dialog[] {
  const updated = dialogs.map((d) =>
    d.peer.id === peerId && (d.last_message_id ?? 0) < messageId ? { ...d, last_message_id: messageId } : d,
  );
  return updated.sort((a, b) => (b.last_message_id ?? 0) - (a.last_message_id ?? 0));
}

/**
 * The signed-in user's contacts for the sidebar and the Contacts page. Refetched on `contacts_changed` hints,
 * after every (re)connect, and (dialogs only) when a dialog message arrives from someone not listed yet; a
 * message in a listed dialog updates that dialog in place.
 */
export function ContactsProvider({ children }: { children: ReactNode }) {
  const { state } = useAuth();
  const { subscribe } = useRealtime();
  const userId = state.status === "signedIn" ? state.user.id : null;
  const [friends, setFriends] = useState<Friend[] | null>(null);
  const [requests, setRequests] = useState<FriendRequests | null>(null);
  const [bans, setBans] = useState<UserBan[] | null>(null);
  const [dialogs, setDialogs] = useState<Dialog[] | null>(null);

  // Peers with a listed dialog: a message from them needs no refetch (read inside the frame listener).
  const listed = useRef(new Set<number>());
  useEffect(() => {
    listed.current = new Set(dialogs?.map((d) => d.peer.id));
  }, [dialogs]);

  // Each list keeps what it had on failure; the next hint or reconnect tries again.
  const loadDialogs = useCallback(async () => {
    try {
      setDialogs(await contactsApi.dialogs());
    } catch {
      /* keep */
    }
  }, []);
  const reload = useCallback(async () => {
    await Promise.all([
      contactsApi.friends().then(setFriends, () => undefined),
      contactsApi.requests().then(setRequests, () => undefined),
      contactsApi.bans().then(setBans, () => undefined),
      loadDialogs(),
    ]);
  }, [loadDialogs]);

  useEffect(() => {
    if (userId === null) return;
    // Fetch on sign-in; state updates happen after the requests.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void reload();
    const unsubscribe = subscribe((frame) => {
      if (frame.type === "ready" || frame.type === "contacts_changed") void reload();
      else if (frame.type === "message_created" && frame.peer_id !== null) {
        const peerId = frame.peer_id;
        if (!listed.current.has(peerId)) void loadDialogs();
        else setDialogs((previous) => previous && withNewMessage(previous, peerId, frame.message.id));
      }
    });
    return () => {
      unsubscribe();
      setFriends(null);
      setRequests(null);
      setBans(null);
      setDialogs(null);
    };
  }, [userId, subscribe, reload, loadDialogs]);

  const value = useMemo(
    () => ({ friends, requests, bans, dialogs, reload }),
    [friends, requests, bans, dialogs, reload],
  );
  return <ContactsContext.Provider value={value}>{children}</ContactsContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components -- hook belongs with its provider
export function useContacts(): ContactsValue {
  const value = useContext(ContactsContext);
  if (!value) throw new Error("useContacts must be used inside ContactsProvider");
  return value;
}
