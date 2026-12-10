import { useEffect, useRef, useState, type KeyboardEvent } from "react";

import { Alert, Box, Button, Chip, TextField, Typography } from "@mui/material";

import { errorMessage } from "../api/client";
import { MAX_MESSAGE_BYTES, messageBytes, type Message } from "../api/messages";
import { EmojiPicker } from "./EmojiPicker";

type Props = {
  replyTo: Message | null;
  onCancelReply: () => void;
  onSend: (text: string, replyToId: number | null) => Promise<unknown>;
};

/** Message input (4.3): multiline, emoji, reply, 3 KB limit. Enter sends, Shift+Enter adds a line. */
export function MessageComposer({ replyTo, onCancelReply, onSend }: Props) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const bytes = messageBytes(text);
  const tooLong = bytes > MAX_MESSAGE_BYTES;
  const canSend = text.trim() !== "" && !tooLong && !busy;

  useEffect(() => {
    if (replyTo) input.current?.focus();
  }, [replyTo]);

  async function send() {
    if (!canSend) return;
    setBusy(true);
    setError(null);
    try {
      await onSend(text, replyTo?.id ?? null);
      setText("");
      onCancelReply();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
      input.current?.focus();
    }
  }

  function onKeyDown(event: KeyboardEvent) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void send();
    } else if (event.key === "Escape" && replyTo) {
      event.preventDefault();
      onCancelReply();
    }
  }

  function insert(emoji: string) {
    const field = input.current;
    const start = field?.selectionStart ?? text.length;
    const end = field?.selectionEnd ?? text.length;
    setText(text.slice(0, start) + emoji + text.slice(end));
    // Put the cursor after the emoji once React has rendered the new value.
    requestAnimationFrame(() => {
      field?.focus();
      field?.setSelectionRange(start + emoji.length, start + emoji.length);
    });
  }

  return (
    <Box component="form" aria-label="Send a message" onSubmit={(event) => { event.preventDefault(); void send(); }} sx={{ borderTop: 1, borderColor: "divider", p: 1.5 }}>
      {replyTo && (
        <Box sx={{ display: "flex", alignItems: "center", gap: 1, mb: 1, minWidth: 0 }}>
          <Chip
            size="small"
            sx={{ maxWidth: "calc(100% - 120px)" }}
            label={`Replying to ${replyTo.author?.username ?? "deleted user"}: ${replyTo.text.slice(0, 80)}`}
          />
          <Button size="small" onClick={onCancelReply}>
            Cancel reply
          </Button>
        </Box>
      )}
      <Box sx={{ display: "flex", gap: 1, alignItems: "flex-end" }}>
        <EmojiPicker onPick={insert} />
        <TextField
          inputRef={input}
          label="Message"
          multiline
          minRows={1}
          maxRows={8}
          fullWidth
          size="small"
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={onKeyDown}
          error={tooLong}
          slotProps={{ htmlInput: { "aria-describedby": "composer-help" } }}
        />
        <Button type="submit" variant="contained" disabled={!canSend}>
          Send
        </Button>
      </Box>
      <Typography id="composer-help" variant="caption" color={tooLong ? "error" : "text.secondary"} sx={{ display: "block", mt: 0.5 }}>
        {tooLong
          ? `Too long: ${bytes} of ${MAX_MESSAGE_BYTES} bytes.`
          : bytes > MAX_MESSAGE_BYTES * 0.8
            ? `${bytes} of ${MAX_MESSAGE_BYTES} bytes.`
            : "Enter to send, Shift+Enter for a new line."}
      </Typography>
      {error && (
        <Alert severity="error" role="alert" sx={{ mt: 1 }}>
          {error}
        </Alert>
      )}
    </Box>
  );
}
