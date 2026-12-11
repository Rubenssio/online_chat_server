import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { Alert, Box, Button, Paper, Typography } from "@mui/material";

import type { ChatTarget, Message, Outgoing } from "../api/messages";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { useRealtime } from "../realtime/RealtimeContext";
import { useMarkRead } from "../unread/UnreadContext";
import { MessageComposer } from "./MessageComposer";
import { MessageItem } from "./MessageItem";
import { frameIsFor, useChatMessages } from "./useChatMessages";

/** Within this many pixels of the bottom counts as "at the bottom" (autoscroll stays on). */
const BOTTOM_SLACK_PX = 48;
/** Start loading older history when scrolled this close to the top. */
const TOP_TRIGGER_PX = 120;

const VISUALLY_HIDDEN = {
  position: "absolute",
  width: 1,
  height: 1,
  overflow: "hidden",
  clip: "rect(0 0 0 0)",
  whiteSpace: "nowrap",
} as const;

/** How many of the first visible messages are remembered, so a deleted one can be replaced by the next. */
const ANCHOR_COUNT = 5;

type Anchor = { id: number; offset: number };

/**
 * The first visible messages of the scroller and their distance from its top. Messages are in document order,
 * so a binary search finds the first one whose bottom is below the top edge without measuring all of them.
 */
function measureAnchor(el: HTMLElement): Anchor[] {
  const items = el.querySelectorAll<HTMLElement>("li[data-message-id]");
  const top = el.getBoundingClientRect().top;
  let low = 0;
  let high = items.length;
  while (low < high) {
    const mid = (low + high) >> 1;
    const item = items[mid];
    if (item && item.getBoundingClientRect().bottom <= top) low = mid + 1;
    else high = mid;
  }
  const out: Anchor[] = [];
  for (let i = low; i < items.length && out.length < ANCHOR_COUNT; i++) {
    const item = items[i];
    if (item) out.push({ id: Number(item.dataset.messageId), offset: item.getBoundingClientRect().top - top });
  }
  return out;
}

type Props = {
  target: ChatTarget;
  meId: number;
  /** Room admins may delete any message; dialogs have no admins. */
  canModerate: boolean;
  /** When set, the chat is read-only (a frozen dialog, 2.3.5): this text replaces the composer. */
  readOnlyNotice?: string | null;
};

/**
 * The message area of a room or a personal dialog (2.5, 4.2, 4.3): history with infinite scroll upwards,
 * autoscroll only while the reader is at the bottom, and the composer at the bottom.
 */
export function ChatView({ target: requested, meId, canModerate, readOnlyNotice = null }: Props) {
  const chat = useChatMessages(requested);
  const { target } = chat;
  const readOnly = readOnlyNotice !== null;
  const { messages, hasMore, loadingOlder, loadOlder } = chat;
  const { subscribe } = useRealtime();
  // Opening the chat clears its unread indicator, and so does every message shown while it is open (2.7.1).
  useMarkRead(target, chat.loading ? null : (messages.at(-1)?.id ?? null));
  const [replyTo, setReplyTo] = useState<Message | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [deleting, setDeleting] = useState<Message | null>(null);
  // `seq` re-creates the text node, so a repeat of the same text is announced again.
  const [announcement, setAnnouncement] = useState({ seq: 0, text: "" });
  const [showJump, setShowJump] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);
  const atBottom = useRef(true);
  const stickOnce = useRef(false);
  const list = useRef<HTMLOListElement>(null);
  // Where the first visible messages sat on screen, measured after every scroll and every layout.
  const anchor = useRef<Anchor[]>([]);
  const shown = useRef(false);

  /** Put the view back where the reader left it: at the bottom, or with the first visible message in place (4.2). */
  function keepPlace() {
    const el = scroller.current;
    if (!el) return;
    if (atBottom.current || stickOnce.current) {
      el.scrollTop = el.scrollHeight;
    } else {
      const top = el.getBoundingClientRect().top;
      for (const saved of anchor.current) {
        const item = el.querySelector(`li[data-message-id="${saved.id}"]`);
        if (!item) continue; // deleted meanwhile: the next one keeps the place
        el.scrollTop += item.getBoundingClientRect().top - top - saved.offset;
        break;
      }
    }
    anchor.current = measureAnchor(el);
  }

  // Follow new messages only at the bottom; otherwise nothing the reader sees moves when messages are added,
  // edited or deleted above it (older pages, live frames, a reconnect reload).
  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    if (!shown.current && messages.length > 0) atBottom.current = true; // a chat opens at its newest message
    shown.current = messages.length > 0;
    keepPlace();
    stickOnce.current = false;
  }, [messages]);

  // Images load late and change heights without a render; keep the place then too. Empty deps are safe only
  // because keepPlace reads refs alone; give it state and this observer would call a stale copy.
  useEffect(() => {
    const items = list.current;
    if (!items || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => keepPlace());
    observer.observe(items);
    return () => observer.disconnect();
  }, []);

  // Screen readers hear messages from others as they arrive; history loads are not announced.
  useEffect(
    () =>
      subscribe((frame) => {
        if (frame.type === "message_created" && frameIsFor(frame, target) && frame.message.author?.id !== meId) {
          const text = `${frame.message.author?.username ?? "deleted user"}: ${frame.message.text}`;
          setAnnouncement((previous) => ({ seq: previous.seq + 1, text }));
        }
      }),
    [subscribe, target, meId],
  );

  function onScroll() {
    const el = scroller.current;
    if (!el) return;
    const bottom = el.scrollHeight - el.scrollTop - el.clientHeight < BOTTOM_SLACK_PX;
    atBottom.current = bottom;
    setShowJump(!bottom);
    anchor.current = measureAnchor(el);
    if (el.scrollTop < TOP_TRIGGER_PX && hasMore && !loadingOlder) void loadOlder();
  }

  function jumpToNewest() {
    const el = scroller.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
    atBottom.current = true;
    setShowJump(false);
    anchor.current = measureAnchor(el);
  }

  async function send(text: string, replyToId: number | null, outgoing?: Outgoing) {
    stickOnce.current = true; // your own message always scrolls into view
    try {
      return await chat.send(text, replyToId, outgoing);
    } catch (err) {
      stickOnce.current = false;
      throw err;
    }
  }

  return (
    <Paper sx={{ display: "flex", flexDirection: "column", position: "relative" }}>
      <Box
        ref={scroller}
        onScroll={onScroll}
        role="region"
        aria-label="Message history"
        tabIndex={0}
        sx={{
          height: { xs: "60vh", md: "calc(100vh - 380px)" },
          minHeight: 280,
          overflowY: "auto",
          // Scroll position is managed here (keepPlace); browser scroll anchoring would adjust it a second time.
          overflowAnchor: "none",
          p: 1,
          "&:focus-visible": { outline: 2, outlineColor: "primary.main", outlineOffset: -2 },
        }}
      >
        {hasMore && (
          <Box sx={{ textAlign: "center", my: 1 }}>
            <Button size="small" onClick={() => void loadOlder()} disabled={loadingOlder}>
              {loadingOlder ? "Loading older messages…" : "Load older messages"}
            </Button>
          </Box>
        )}
        {!hasMore && messages.length > 0 && (
          <Typography variant="caption" color="text.secondary" component="p" sx={{ textAlign: "center", my: 1 }}>
            {target.kind === "room" ? "Beginning of the room history" : "Beginning of the conversation"}
          </Typography>
        )}
        {chat.loading ? (
          <Typography color="text.secondary" sx={{ p: 2 }}>
            Loading messages…
          </Typography>
        ) : (
          messages.length === 0 &&
          !chat.error && (
            <Typography color="text.secondary" sx={{ p: 2 }}>
              No messages yet. Say hello!
            </Typography>
          )
        )}
        {chat.error && (
          <Alert severity="error" role="alert" sx={{ m: 1 }}>
            {chat.error}
          </Alert>
        )}
        <Box component="ol" ref={list} aria-label="Messages" sx={{ m: 0, p: 0 }}>
          {messages.map((message) => (
            <MessageItem
              key={message.id}
              message={message}
              meId={meId}
              canModerate={canModerate}
              readOnly={readOnly}
              editing={editingId === message.id}
              onReply={setReplyTo}
              onStartEdit={(m) => setEditingId(m.id)}
              onEndEdit={() => setEditingId(null)}
              onSaveEdit={chat.edit}
              onDelete={setDeleting}
            />
          ))}
        </Box>
      </Box>
      {showJump && (
        <Button
          size="small"
          variant="contained"
          onClick={jumpToNewest}
          sx={{ position: "absolute", right: 24, bottom: 120, zIndex: 1 }}
        >
          Jump to newest
        </Button>
      )}
      <Box role="status" aria-live="polite" aria-label="New messages" sx={VISUALLY_HIDDEN}>
        <span key={announcement.seq}>{announcement.text}</span>
      </Box>
      {readOnly ? (
        <Alert severity="info" sx={{ m: 1 }}>
          {readOnlyNotice}
        </Alert>
      ) : (
        <MessageComposer replyTo={replyTo} onCancelReply={() => setReplyTo(null)} onSend={send} />
      )}
      <ConfirmDialog
        open={deleting !== null}
        title="Delete message?"
        text={
          deleting && deleting.author?.id !== meId
            ? `Delete this message from ${deleting.author?.username ?? "a deleted user"}? This cannot be undone.`
            : "This cannot be undone."
        }
        confirmLabel="Delete"
        onConfirm={async () => {
          if (deleting) await chat.remove(deleting.id);
        }}
        onClose={() => setDeleting(null)}
      />
    </Paper>
  );
}
