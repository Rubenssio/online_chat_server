import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { errorMessage } from "../api/client";
import { messagesApi, type ChatTarget, type Message, type Outgoing, type ReplyRef } from "../api/messages";
import type { ServerFrame } from "../realtime/protocol";
import { useRealtime } from "../realtime/RealtimeContext";

const PAGE_SIZE = 50;
/** A reconnect reloads at most this many pages (1000 messages); older loaded history beyond it is dropped. */
const MAX_RELOAD_PAGES = 20;

/** Adds or replaces messages by id and keeps the list in id (chronological) order. */
export function mergeMessages(current: Message[], incoming: Message[]): Message[] {
  const byId = new Map(current.map((m) => [m.id, m]));
  for (const m of incoming) byId.set(m.id, m);
  return [...byId.values()].sort((a, b) => a.id - b.id);
}

/** When a message was last edited, comparable; a message never edited is older than any edit. */
function editedTime(message: Message): number {
  return message.edited_at === null ? Number.NEGATIVE_INFINITY : Date.parse(message.edited_at);
}

/** The quote a reply shows of `original` (2.5.3). */
function quoteOf(original: Message): ReplyRef {
  const { id, author, text, attachment } = original;
  return { id, author, text, attachment_name: attachment?.filename ?? null };
}

/** Replies show the original as it is now: refresh or drop their quote when it changes. */
function updateQuotes(messages: Message[], id: number, replacement: Message | null): Message[] {
  return messages.map((m) => (m.reply_to?.id === id ? { ...m, reply_to: replacement ? quoteOf(replacement) : null } : m));
}

/**
 * Applies an edited copy to the loaded messages and to the quotes of replies to it. Ignores a message that is not
 * loaded (history not scrolled to yet) and a copy older than the one shown (an edit's answer and its frame can
 * arrive in either order).
 */
function applyEdit(current: Message[], message: Message): Message[] {
  const shown = current.find((m) => m.id === message.id);
  if (shown && editedTime(shown) > editedTime(message)) return current;
  return updateQuotes(
    current.map((m) => (m.id === message.id ? message : m)),
    message.id,
    message,
  );
}

/**
 * Brings fetched messages up to what an open chat has already seen: drops messages deleted meanwhile, keeps the
 * newer copy of edited ones (by `edited_at`, so a page fetched after a later edit still wins), and refreshes or
 * drops the quotes of replies to them.
 */
function freshen(
  fetched: Message[],
  deletedIds: ReadonlySet<number>,
  editedCopies: ReadonlyMap<number, Message>,
): Message[] {
  const chosen = fetched
    .filter((m) => !deletedIds.has(m.id))
    .map((m) => {
      const known = editedCopies.get(m.id);
      return known && editedTime(known) > editedTime(m) ? known : m;
    });
  const byId = new Map(chosen.map((m) => [m.id, m]));
  return chosen.map((m) => {
    const quoted = m.reply_to?.id;
    if (quoted === undefined) return m;
    if (deletedIds.has(quoted)) return { ...m, reply_to: null };
    // A quoted message on the same pages was fetched with the reply, so its chosen copy is the right one.
    // Otherwise the remembered edit: the newest seen since the last reload started, and no frame is lost while
    // the socket stays up, so it is at least as new as the quote.
    const original = byId.get(quoted) ?? editedCopies.get(quoted);
    return original ? { ...m, reply_to: quoteOf(original) } : m;
  });
}

/** Whether a message frame belongs to this chat (dialog frames carry the peer; room frames do not). */
export function frameIsFor(frame: ServerFrame, target: ChatTarget): boolean {
  if (frame.type === "message_created" || frame.type === "message_updated") {
    return target.kind === "room"
      ? frame.peer_id === null && frame.message.room_id === target.roomId
      : frame.peer_id === target.peerId;
  }
  if (frame.type === "message_deleted") {
    return target.kind === "room" ? frame.room_id === target.roomId : frame.peer_id === target.peerId;
  }
  return false;
}

export type ChatMessages = {
  /** The chat, as a stable object (safe in effect dependencies). */
  target: ChatTarget;
  messages: Message[];
  hasMore: boolean;
  loading: boolean;
  loadingOlder: boolean;
  error: string | null;
  loadOlder: () => Promise<void>;
  send: (text: string, replyToId: number | null, outgoing?: Outgoing) => Promise<Message>;
  edit: (id: number, text: string) => Promise<void>;
  remove: (id: number) => Promise<void>;
};

/**
 * History and live messages of one chat, a room or a dialog (2.5.1, 2.5.6, 4.2). Loads the newest page, pages backwards on demand,
 * applies `message_*` frames, and reloads the loaded pages after every reconnect (`ready`), because frames
 * sent while the socket was down are lost.
 */
export function useChatMessages(chat: ChatTarget): ChatMessages {
  const { subscribe } = useRealtime();
  // A stable object per chat, so callbacks and effects re-run only when the chat changes.
  const kind = chat.kind;
  const chatId = chat.kind === "room" ? chat.roomId : chat.peerId;
  const target = useMemo<ChatTarget>(
    () => (kind === "room" ? { kind, roomId: chatId } : { kind, peerId: chatId }),
    [kind, chatId],
  );
  const [messages, setMessages] = useState<Message[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const olderInFlight = useRef(false);
  const oldestId = useRef<number | null>(null);
  // Bumped by every reload of the newest page; an older page requested before that is stale and dropped.
  const generation = useRef(0);
  // Numbers reloads; only the latest one may apply its result (two `ready` frames can overlap).
  const reloadSeq = useRef(0);
  // Ids deleted (by frame) while this chat is open. A page requested before a deletion may still contain the
  // message; ids are never reused, so filtering every page by this set keeps it gone.
  const deletedIds = useRef(new Set<number>());
  // The newest copy of every message edited (by frame or by the reader) since the last reload started. A page
  // requested before an edit still has the older copy; `freshen` keeps the newer one, so the edit is not undone.
  const editedCopies = useRef(new Map<number, Message>());

  /** Remembers an edited copy unless a newer one is already known (frames and own edits can cross). */
  const rememberEdit = useCallback((message: Message) => {
    const known = editedCopies.current.get(message.id);
    if (!known || editedTime(message) >= editedTime(known)) editedCopies.current.set(message.id, message);
  }, []);

  /**
   * Loads the newest page and then, back to `keepFrom` (the oldest id the reader had loaded), the older
   * pages too, so a reconnect does not cost the reader their place (4.2). Every page is fetched again
   * because edits and deletions made while the socket was down were missed. Applied all at once, and only if
   * no later reload started meanwhile.
   */
  const reload = useCallback(
    async (keepFrom: number | null) => {
      generation.current += 1;
      const seq = ++reloadSeq.current;
      // The server's answer includes every edit made before this point, also those whose frames were lost while
      // the socket was down; a remembered copy could be older than that. Edits from now on are remembered again.
      editedCopies.current.clear();
      try {
        const fetched: Message[] = [];
        let page = await messagesApi.page(target, undefined, PAGE_SIZE);
        fetched.unshift(...page.items);
        for (let pages = 1; pages < MAX_RELOAD_PAGES; pages += 1) {
          if (seq !== reloadSeq.current) return; // replaced: stop fetching
          // From the unfiltered pages: if every message on one was deleted, older pages must still load.
          const oldest = page.items[0]?.id;
          if (!page.has_more || oldest === undefined || keepFrom === null || oldest <= keepFrom) break;
          page = await messagesApi.page(target, oldest, PAGE_SIZE);
          fetched.unshift(...page.items);
        }
        if (seq !== reloadSeq.current) return; // a later reload owns the list now
        // Again when applying: an older page requested while this reload was in flight is stale too.
        generation.current += 1;
        // Page boundaries move when messages were added or deleted while offline, so the last page can reach
        // further back than the reader had loaded. Those extra messages would push the view down; drop them.
        const first = fetched[0]?.id;
        const floor = keepFrom !== null && first !== undefined && first <= keepFrom ? keepFrom : null;
        const kept = floor !== null ? fetched.filter((m) => m.id >= floor) : fetched;
        const items = freshen(kept, deletedIds.current, editedCopies.current);
        // Keep messages newer than the reload (frames that raced it). Older ones it did not reach are dropped
        // rather than kept with a gap or missed edits; "load older" continues from the reloaded oldest.
        const newest = fetched.at(-1)?.id ?? 0;
        setMessages((current) => mergeMessages(items, current.filter((m) => m.id > newest)));
        // `before` need not exist, so the old oldest id works even if that message was deleted meanwhile.
        oldestId.current = floor ?? fetched[0]?.id ?? null;
        setHasMore(floor !== null ? kept.length < fetched.length || page.has_more : page.has_more);
        setError(null);
      } catch (err) {
        if (seq === reloadSeq.current) setError(errorMessage(err));
      } finally {
        if (seq === reloadSeq.current) setLoading(false);
      }
    },
    [target],
  );

  const loadOlder = useCallback(async () => {
    const before = oldestId.current;
    if (olderInFlight.current || before === null) return;
    olderInFlight.current = true;
    setLoadingOlder(true);
    const started = generation.current;
    try {
      const page = await messagesApi.page(target, before, PAGE_SIZE);
      if (generation.current !== started) return; // the list was reloaded meanwhile; this page would leave a gap
      oldestId.current = page.items[0]?.id ?? before;
      setMessages((current) => mergeMessages(current, freshen(page.items, deletedIds.current, editedCopies.current)));
      setHasMore(page.has_more);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      olderInFlight.current = false;
      setLoadingOlder(false);
    }
  }, [target]);

  useEffect(() => {
    void reload(null);
    return subscribe((frame) => {
      if (frame.type === "ready") {
        void reload(oldestId.current);
      } else if (!frameIsFor(frame, target)) {
        return;
      } else if (frame.type === "message_created") {
        const message = frame.message;
        setMessages((current) => mergeMessages(current, [message]));
      } else if (frame.type === "message_updated") {
        const message = frame.message;
        rememberEdit(message);
        setMessages((current) => applyEdit(current, message));
      } else if (frame.type === "message_deleted") {
        const id = frame.message_id;
        deletedIds.current.add(id);
        setMessages((current) => updateQuotes(current.filter((m) => m.id !== id), id, null));
      }
    });
  }, [target, reload, subscribe, rememberEdit]);

  const send = useCallback(
    async (text: string, replyToId: number | null, outgoing?: Outgoing) => {
      const message = outgoing
        ? await messagesApi.sendWithFile(target, text, replyToId, outgoing)
        : await messagesApi.send(target, text, replyToId);
      setMessages((current) => mergeMessages(current, [message]));
      return message;
    },
    [target],
  );

  const edit = useCallback(
    async (id: number, text: string) => {
      const message = await messagesApi.edit(target, id, text);
      rememberEdit(message);
      setMessages((current) => applyEdit(current, message));
    },
    [target, rememberEdit],
  );

  const remove = useCallback(
    async (id: number) => {
      await messagesApi.remove(target, id);
      deletedIds.current.add(id);
      setMessages((current) => updateQuotes(current.filter((m) => m.id !== id), id, null));
    },
    [target],
  );

  return { target, messages, hasMore, loading, loadingOlder, error, loadOlder, send, edit, remove };
}
