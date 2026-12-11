import { useEffect, useRef, useState, type ClipboardEvent, type KeyboardEvent } from "react";

import { Alert, Box, Button, Chip, TextField, Typography } from "@mui/material";

import { errorMessage } from "../api/client";
import {
  MAX_COMMENT_CHARS,
  MAX_MESSAGE_BYTES,
  fileProblem,
  formatSize,
  messageBytes,
  type Message,
  type Outgoing,
} from "../api/messages";
import { EmojiPicker } from "./EmojiPicker";

type Props = {
  replyTo: Message | null;
  onCancelReply: () => void;
  onSend: (text: string, replyToId: number | null, outgoing?: Outgoing) => Promise<unknown>;
};

/**
 * Message input (4.3): multiline, emoji, reply, 3 KB limit, one attachment (2.6.1-2.6.3) chosen with the
 * Attach button or pasted (2.6.2), with an optional comment. Enter sends, Shift+Enter adds a line.
 */
export function MessageComposer({ replyTo, onCancelReply, onSend }: Props) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [comment, setComment] = useState("");
  // Shown when a paste held several files: one attachment per message, so the rest are not sent (2.6.2).
  const [pasteNote, setPasteNote] = useState<string | null>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const picker = useRef<HTMLInputElement>(null);
  const bytes = messageBytes(text);
  const tooLong = bytes > MAX_MESSAGE_BYTES;
  const problem = file ? fileProblem(file) : null;
  const commentTooLong = comment.trim().length > MAX_COMMENT_CHARS;
  const canSend = (text.trim() !== "" || file !== null) && !tooLong && !problem && !commentTooLong && !busy;

  useEffect(() => {
    if (replyTo) input.current?.focus();
  }, [replyTo]);

  async function send() {
    if (!canSend) return;
    setBusy(true);
    setError(null);
    try {
      await onSend(text, replyTo?.id ?? null, file ? { file, comment } : undefined);
      setText("");
      clearFile();
      onCancelReply();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
      input.current?.focus();
    }
  }

  function choose(chosen: File | null) {
    setError(null);
    setPasteNote(null);
    setFile(chosen);
    if (!chosen) setComment("");
  }

  function clearFile() {
    choose(null);
    if (picker.current) picker.current.value = "";
  }

  function onPaste(event: ClipboardEvent) {
    // A pasted file or screenshot becomes the attachment; pasted text stays normal text.
    const pasted = event.clipboardData.files[0];
    if (pasted) {
      event.preventDefault();
      choose(pasted);
      if (event.clipboardData.files.length > 1) {
        setPasteNote(`Only one file per message: attached ${pasted.name || "pasted file"}.`);
      }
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
            label={`Replying to ${replyTo.author?.username ?? "deleted user"}: ${(replyTo.text || (replyTo.attachment ? `📎 ${replyTo.attachment.filename}` : "")).slice(0, 80)}`}
          />
          <Button size="small" onClick={onCancelReply}>
            Cancel reply
          </Button>
        </Box>
      )}
      {file && (
        <Box role="group" aria-label="Attachment" sx={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 1, mb: 1 }}>
          <Chip
            size="small"
            color={problem ? "error" : "default"}
            sx={{ maxWidth: "100%" }}
            label={`📎 ${file.name || "pasted file"} (${formatSize(file.size)})`}
            onDelete={clearFile}
            slotProps={{ root: { "aria-label": `Attached file ${file.name || "pasted file"}` } }}
          />
          <TextField
            label="Comment on the file (optional)"
            size="small"
            value={comment}
            onChange={(event) => setComment(event.target.value)}
            error={commentTooLong}
            helperText={commentTooLong ? `At most ${MAX_COMMENT_CHARS} characters.` : undefined}
            sx={{ flexGrow: 1, minWidth: 200 }}
          />
          <Button size="small" onClick={clearFile}>
            Remove file
          </Button>
          {problem && (
            <Typography variant="caption" color="error" sx={{ width: "100%" }}>
              {problem}
            </Typography>
          )}
        </Box>
      )}
      <Box sx={{ display: "flex", gap: 1, alignItems: "flex-end" }}>
        <EmojiPicker onPick={insert} />
        <input
          ref={picker}
          type="file"
          hidden
          aria-label="Choose a file to attach"
          onChange={(event) => choose(event.target.files?.[0] ?? null)}
        />
        <Button variant="outlined" onClick={() => picker.current?.click()} sx={{ flexShrink: 0 }}>
          Attach
        </Button>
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
          onPaste={onPaste}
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
            : "Enter to send, Shift+Enter for a new line. Paste a file or image to attach it."}
      </Typography>
      {pasteNote && (
        <Typography role="status" variant="caption" color="warning.dark" sx={{ display: "block" }}>
          {pasteNote}
        </Typography>
      )}
      {error && (
        <Alert severity="error" role="alert" sx={{ mt: 1 }}>
          {error}
        </Alert>
      )}
    </Box>
  );
}
