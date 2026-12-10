// Room messages API (contract: docs/api.md, section M04): types, runtime guards and call wrappers.
import { apiRequest } from "./client";
import type { UserRef } from "./rooms";

/** 3 KB of UTF-8 per message (2.5.2). */
export const MAX_MESSAGE_BYTES = 3072;

export type ReplyRef = { id: number; author: UserRef | null; text: string };
export type Message = {
  id: number;
  room_id: number;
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
    typeof value.room_id === "number" &&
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

export const messagesApi = {
  page: (roomId: number, before?: number, limit = 50) => {
    const params = new URLSearchParams({ limit: String(limit) });
    if (before !== undefined) params.set("before", String(before));
    return typed(apiRequest("GET", `/api/rooms/${roomId}/messages?${params.toString()}`), isMessagePage);
  },
  send: (roomId: number, text: string, replyToId: number | null) =>
    typed(apiRequest("POST", `/api/rooms/${roomId}/messages`, { text, reply_to_id: replyToId }), isMessage),
  edit: (roomId: number, id: number, text: string) =>
    typed(apiRequest("PATCH", `/api/rooms/${roomId}/messages/${id}`, { text }), isMessage),
  remove: (roomId: number, id: number) => apiRequest("DELETE", `/api/rooms/${roomId}/messages/${id}`),
};
