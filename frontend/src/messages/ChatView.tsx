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
  const previous = useRef<{ first: number | null; last: number | null; height: number }>({ first: null, last: null, height: 0 });

  // Keep the view steady when older messages are added above, follow new ones only at the bottom (4.2).
  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const first = messages[0]?.id ?? null;
    const last = messages.at(-1)?.id ?? null;
    const before = previous.current;
    const prepended = before.first !== null && first !== null && first < before.first && last === before.last;
    if (prepended) {
      el.scrollTop += el.scrollHeight - before.height;
    } else if (atBottom.current || stickOnce.current || before.last === null) {
      el.scrollTop = el.scrollHeight;
      stickOnce.current = false;
    }
    previous.current = { first, last, height: el.scrollHeight };
  }, [messages]);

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
    if (el.scrollTop < TOP_TRIGGER_PX && hasMore && !loadingOlder) void loadOlder();
  }

  function jumpToNewest() {
    const el = scroller.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
    atBottom.current = true;
    setShowJump(false);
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
          // Scroll position is managed here; browser scroll anchoring would adjust it a second time.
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
        <Box component="ol" aria-label="Messages" sx={{ m: 0, p: 0 }}>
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
