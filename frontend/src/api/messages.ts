// Messages API for rooms and personal dialogs (contract: docs/api.md, sections M04 and M05): types,
// runtime guards and call wrappers. Both kinds of chat share one model (2.5.1); only the path differs.
import { apiRequest } from "./client";
import type { UserRef } from "./rooms";

/** 3 KB of UTF-8 per message (2.5.2). */
export const MAX_MESSAGE_BYTES = 3072;

export type ReplyRef = { id: number; author: UserRef | null; text: string };
export type Message = {
  id: number;
  /** null for a dialog message. */
  room_id: number | null;
  author: UserRef | null;
  text: string;
  created_at: string;
  edited_at: string | null;
  reply_to: ReplyRef | null;
};
export type MessagePage = { items: Message[]; has_more: boolean };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}
function isUserRefOrNull(value: unknown): value is UserRef | null {
  return value === null || (isRecord(value) && typeof value.id === "number" && typeof value.username === "string");
}
function isReplyRef(value: unknown): value is ReplyRef {
  return isRecord(value) && typeof value.id === "number" && isUserRefOrNull(value.author) && typeof value.text === "string";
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
    (value.reply_to === null || isReplyRef(value.reply_to))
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

/** A room, or the personal dialog with another user (the peer). */
export type ChatTarget = { kind: "room"; roomId: number } | { kind: "dialog"; peerId: number };

function base(target: ChatTarget): string {
  return target.kind === "room" ? `/api/rooms/${target.roomId}/messages` : `/api/dialogs/${target.peerId}/messages`;
}

export const messagesApi = {
  page: (target: ChatTarget, before?: number, limit = 50) => {
    const params = new URLSearchParams({ limit: String(limit) });
    if (before !== undefined) params.set("before", String(before));
    return typed(apiRequest("GET", `${base(target)}?${params.toString()}`), isMessagePage);
  },
  send: (target: ChatTarget, text: string, replyToId: number | null) =>
    typed(apiRequest("POST", base(target), { text, reply_to_id: replyToId }), isMessage),
  edit: (target: ChatTarget, id: number, text: string) =>
    typed(apiRequest("PATCH", `${base(target)}/${id}`, { text }), isMessage),
  remove: (target: ChatTarget, id: number) => apiRequest("DELETE", `${base(target)}/${id}`),
};
