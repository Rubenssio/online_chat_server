import { useState, type KeyboardEvent } from "react";

import { Box, Button, IconButton, Menu, MenuItem, TextField, Typography } from "@mui/material";

import { errorMessage } from "../api/client";
import { MAX_MESSAGE_BYTES, messageBytes, type Message } from "../api/messages";
import { formatTime } from "./format";

const DELETED_USER = "deleted user";

type Props = {
  message: Message;
  meId: number;
  canModerate: boolean;
  /** No actions at all (frozen dialog history, 2.3.5). */
  readOnly?: boolean;
  editing: boolean;
  onReply: (message: Message) => void;
  onStartEdit: (message: Message) => void;
  onEndEdit: () => void;
  onSaveEdit: (id: number, text: string) => Promise<void>;
  onDelete: (message: Message) => void;
};

/** One message: time, author, the quoted original of a reply, text, "edited", and its actions (2.5.3-2.5.5). */
export function MessageItem({ message, meId, canModerate, readOnly = false, editing, onReply, onStartEdit, onEndEdit, onSaveEdit, onDelete }: Props) {
  const [menuAnchor, setMenuAnchor] = useState<HTMLElement | null>(null);
  const mine = message.author?.id === meId;
  const author = message.author?.username ?? DELETED_USER;
  const time = formatTime(message.created_at);

  function choose(action: () => void) {
    setMenuAnchor(null);
    action();
  }

  return (
    <Box
      component="li"
      data-message-id={message.id}
      aria-label={`${author} at ${time}`}
      sx={{
        listStyle: "none",
        px: 1,
        py: 0.5,
        borderRadius: 1,
        display: "flex",
        gap: 1,
        alignItems: "flex-start",
        "&:hover, &:focus-within": { bgcolor: "action.hover" },
      }}
    >
      <Box sx={{ flexGrow: 1, minWidth: 0 }}>
        <Typography variant="body2" component="div">
          <Box component="time" dateTime={message.created_at} title={new Date(message.created_at).toLocaleString()} sx={{ color: "text.secondary", mr: 1 }}>
            [{time}]
          </Box>
          <Box component="span" sx={{ fontWeight: 600, fontStyle: message.author ? undefined : "italic" }}>
            {author}
          </Box>
          {message.reply_to && (
            <Typography component="span" variant="body2" color="text.secondary">
              {" "}
              replied to {message.reply_to.author?.username ?? DELETED_USER}
            </Typography>
          )}
        </Typography>
        {message.reply_to && (
          <Box
            component="blockquote"
            aria-label={`Quoted message from ${message.reply_to.author?.username ?? DELETED_USER}`}
            sx={{
              m: 0,
              mt: 0.5,
              pl: 1,
              borderLeft: 3,
              borderColor: "primary.light",
              color: "text.secondary",
              fontSize: "0.875rem",
              whiteSpace: "pre-wrap",
              overflowWrap: "anywhere",
              display: "-webkit-box",
              WebkitLineClamp: 3,
              WebkitBoxOrient: "vertical",
              overflow: "hidden",
            }}
          >
            {message.reply_to.text}
          </Box>
        )}
        {editing ? (
          <EditForm message={message} onCancel={onEndEdit} onSave={onSaveEdit} />
        ) : (
          <Typography component="div" sx={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
            {message.text}
            {message.edited_at && (
              <Typography
                component="span"
                variant="caption"
                sx={{ color: "text.disabled", ml: 1 }}
                title={`Edited ${new Date(message.edited_at).toLocaleString()}`}
              >
                (edited)
              </Typography>
            )}
          </Typography>
        )}
      </Box>
      {!readOnly && (
      <IconButton
        size="small"
        aria-label={`Actions for message from ${author} at ${time}`}
        aria-haspopup="menu"
        onClick={(event) => setMenuAnchor(event.currentTarget)}
      >
        <Box component="span" aria-hidden sx={{ fontSize: "1.4rem", lineHeight: 1, fontWeight: 700, color: "text.secondary" }}>
          ⋯
        </Box>
      </IconButton>
      )}
      <Menu anchorEl={menuAnchor} open={menuAnchor !== null} onClose={() => setMenuAnchor(null)}>
        <MenuItem onClick={() => choose(() => onReply(message))}>Reply</MenuItem>
        {mine && <MenuItem onClick={() => choose(() => onStartEdit(message))}>Edit</MenuItem>}
        {(mine || canModerate) && <MenuItem onClick={() => choose(() => onDelete(message))}>Delete</MenuItem>}
      </Menu>
    </Box>
  );
}

function EditForm({ message, onCancel, onSave }: { message: Message; onCancel: () => void; onSave: (id: number, text: string) => Promise<void> }) {
  const [text, setText] = useState(message.text);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const tooLong = messageBytes(text) > MAX_MESSAGE_BYTES;

  async function save() {
    if (!text.trim() || tooLong || busy) return;
    setBusy(true);
    setError(null);
    try {
      await onSave(message.id, text);
      onCancel();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  function onKeyDown(event: KeyboardEvent) {
    if (event.key === "Escape") {
      event.preventDefault();
      onCancel();
    } else if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void save();
    }
  }

  return (
    <Box sx={{ mt: 0.5 }}>
      <TextField
        label="Edit message"
        multiline
        maxRows={8}
        fullWidth
        size="small"
        autoFocus
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={onKeyDown}
        error={tooLong || error !== null}
        helperText={tooLong ? "The message is longer than 3 KB." : (error ?? "Enter to save, Shift+Enter for a new line, Escape to cancel.")}
      />
      <Box sx={{ display: "flex", gap: 1, mt: 0.5 }}>
        <Button size="small" variant="contained" disabled={!text.trim() || tooLong || busy} onClick={() => void save()}>
          Save
        </Button>
        <Button size="small" onClick={onCancel}>
          Cancel
        </Button>
      </Box>
    </Box>
  );
}
