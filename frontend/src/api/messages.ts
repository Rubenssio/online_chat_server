// Messages API for rooms and personal dialogs (contract: docs/api.md, sections M04 and M05): types,
// runtime guards and call wrappers. Both kinds of chat share one model (2.5.1); only the path differs.
import { apiRequest } from "./client";
import type { UserRef } from "./rooms";

/** 3 KB of UTF-8 per message (2.5.2). */
export const MAX_MESSAGE_BYTES = 3072;

/** Limits of 3.4, as the server applies them (MiB). */
export const MAX_FILE_BYTES = 20 * 1024 * 1024;
export const MAX_IMAGE_BYTES = 3 * 1024 * 1024;
export const MAX_COMMENT_CHARS = 500;
/** Types the server shows as images (it decides by content; this is only for an early warning). */
const IMAGE_TYPES = new Set(["image/png", "image/jpeg", "image/gif", "image/webp"]);

export type ReplyRef = { id: number; author: UserRef | null; text: string; attachment_name: string | null };
export type Attachment = {
  id: number;
  filename: string;
  size: number;
  content_type: string;
  is_image: boolean;
  comment: string;
};
export type Message = {
  id: number;
  /** null for a dialog message. */
  room_id: number | null;
  author: UserRef | null;
  text: string;
  created_at: string;
  edited_at: string | null;
  reply_to: ReplyRef | null;
  attachment: Attachment | null;
};
export type MessagePage = { items: Message[]; has_more: boolean };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}
function isUserRefOrNull(value: unknown): value is UserRef | null {
  return value === null || (isRecord(value) && typeof value.id === "number" && typeof value.username === "string");
}
function isReplyRef(value: unknown): value is ReplyRef {
  return (
    isRecord(value) &&
    typeof value.id === "number" &&
    isUserRefOrNull(value.author) &&
    typeof value.text === "string" &&
    (value.attachment_name === null || typeof value.attachment_name === "string")
  );
}
function isAttachment(value: unknown): value is Attachment {
  return (
    isRecord(value) &&
    typeof value.id === "number" &&
    typeof value.filename === "string" &&
    typeof value.size === "number" &&
    typeof value.content_type === "string" &&
    typeof value.is_image === "boolean" &&
    typeof value.comment === "string"
  );
}

export function isMessage(value: unknown): value is Message {
  return (
    isRecord(value) &&
    typeof value.id === "number" &&
    (value.room_id === null || typeof value.room_id === "number") &&
    isUserRefOrNull(value.author) &&
    typeof value.text === "string" &&
    typeof value.created_at === "string" &&
    (value.edited_at === null || typeof value.edited_at === "string") &&
    (value.reply_to === null || isReplyRef(value.reply_to)) &&
    (value.attachment === null || isAttachment(value.attachment))
  );
}
function isMessagePage(value: unknown): value is MessagePage {
  return (
    isRecord(value) && Array.isArray(value.items) && value.items.every(isMessage) && typeof value.has_more === "boolean"
  );
}

/** Size of the text as the server counts it: UTF-8 bytes after turning CRLF/CR into LF. */
export function messageBytes(text: string): number {
  return new TextEncoder().encode(text.replace(/\r\n?/g, "\n")).length;
}

async function typed<T>(promise: Promise<unknown>, guard: (value: unknown) => value is T): Promise<T> {
  const body = await promise;
  if (!guard(body)) throw new Error("unexpected response");
  return body;
}

/** Download (or, for images, display) address of an attachment; the server checks access on every request. */
export function attachmentUrl(attachment: Attachment): string {
  return `/api/attachments/${attachment.id}`;
}

/** "12 KB" style size for people. */
export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** A sentence if the file is certainly over a limit, else null. The server has the final word. */
export function fileProblem(file: File): string | null {
  if (file.size === 0) return "The file is empty.";
  if (file.size > MAX_FILE_BYTES) return "Files can be at most 20 MB.";
  if (IMAGE_TYPES.has(file.type) && file.size > MAX_IMAGE_BYTES) return "Images can be at most 3 MB.";
  return null;
}

/** A file to send with a message, and its optional comment (2.6.3). */
export type Outgoing = { file: File; comment: string };

/** A room, or the personal dialog with another user (the peer). */
export type ChatTarget = { kind: "room"; roomId: number } | { kind: "dialog"; peerId: number };

function chatBase(target: ChatTarget): string {
  return target.kind === "room" ? `/api/rooms/${target.roomId}` : `/api/dialogs/${target.peerId}`;
}
function base(target: ChatTarget): string {
  return `${chatBase(target)}/messages`;
}

export const messagesApi = {
  page: (target: ChatTarget, before?: number, limit = 50) => {
    const params = new URLSearchParams({ limit: String(limit) });
    if (before !== undefined) params.set("before", String(before));
    return typed(apiRequest("GET", `${base(target)}?${params.toString()}`), isMessagePage);
  },
  send: (target: ChatTarget, text: string, replyToId: number | null) =>
    typed(apiRequest("POST", base(target), { text, reply_to_id: replyToId }), isMessage),
  /** One message with one attachment, as a multipart upload (2.6.1, 2.6.2). */
  sendWithFile: (target: ChatTarget, text: string, replyToId: number | null, outgoing: Outgoing) => {
    const form = new FormData();
    form.append("file", outgoing.file, outgoing.file.name);
    if (text.trim() !== "") form.append("text", text);
    if (outgoing.comment.trim() !== "") form.append("comment", outgoing.comment);
    if (replyToId !== null) form.append("reply_to_id", String(replyToId));
    return typed(apiRequest("POST", `${chatBase(target)}/attachments`, form), isMessage);
  },
  edit: (target: ChatTarget, id: number, text: string) =>
    typed(apiRequest("PATCH", `${base(target)}/${id}`, { text }), isMessage),
  remove: (target: ChatTarget, id: number) => apiRequest("DELETE", `${base(target)}/${id}`),
};
