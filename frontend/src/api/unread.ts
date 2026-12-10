// Unread counts API (contract: docs/api.md, section M07): types, runtime guards and call wrappers.
import { apiRequest } from "./client";
import type { ChatTarget } from "./messages";

/** The server stops counting here ("100 or more"); the UI shows "99+" above 99. */
export const UNREAD_CAP = 100;

export type UnreadCounts = {
  rooms: { room_id: number; count: number }[];
  dialogs: { peer_id: number; count: number }[];
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}
function isEntry(key: "room_id" | "peer_id") {
  return (value: unknown): boolean =>
    isRecord(value) && typeof value[key] === "number" && typeof value.count === "number";
}
function isUnreadCounts(value: unknown): value is UnreadCounts {
  return (
    isRecord(value) &&
    Array.isArray(value.rooms) &&
    value.rooms.every(isEntry("room_id")) &&
    Array.isArray(value.dialogs) &&
    value.dialogs.every(isEntry("peer_id"))
  );
}

/** One key per chat, for maps of counts. */
export function chatKey(target: ChatTarget): string {
  return target.kind === "room" ? `room:${target.roomId}` : `dialog:${target.peerId}`;
}

/** "99+" above 99, as in common chat applications. */
export function formatUnread(count: number): string {
  return count > 99 ? "99+" : String(count);
}

export const unreadApi = {
  async counts(): Promise<UnreadCounts> {
    const body = await apiRequest("GET", "/api/unread");
    if (!isUnreadCounts(body)) throw new Error("unexpected response");
    return body;
  },
  /** Moves the read marker of the chat to `messageId` (never backwards); returns the remaining count. */
  async markRead(target: ChatTarget, messageId: number): Promise<number> {
    const path = target.kind === "room" ? `/api/rooms/${target.roomId}/read` : `/api/dialogs/${target.peerId}/read`;
    const body = await apiRequest("POST", path, { message_id: messageId });
    if (!isRecord(body) || typeof body.count !== "number") throw new Error("unexpected response");
    return body.count;
  },
};
