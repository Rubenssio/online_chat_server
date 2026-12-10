// WebSocket frames (contract: docs/api.md, sections M02-M07). Never cast network JSON: use these guards.
import { isMessage, type Message } from "../api/messages";

export type PresenceStatus = "online" | "afk" | "offline";

export type ReadyFrame = {
  type: "ready";
  user_id: number;
  presence: { user_id: number; status: "online" | "afk" }[];
};
export type PresenceFrame = { type: "presence"; user_id: number; status: PresenceStatus };
/** Rooms (docs/api.md M03): hints to refetch; they carry no room data. */
export type RoomChangedFrame = { type: "room_changed"; room_id: number };
export type RoomRemovedFrame = { type: "room_removed"; room_id: number; reason: "left" | "banned" | "deleted" };
export type InvitationsChangedFrame = { type: "invitations_changed" };
/**
 * Messages (docs/api.md M04, M05): sent only to current members of the room, or to the two participants of
 * a dialog. Dialog frames carry `peer_id` (the other participant, seen from this user); room frames have null.
 */
export type MessageCreatedFrame = { type: "message_created"; message: Message; peer_id: number | null };
export type MessageUpdatedFrame = { type: "message_updated"; message: Message; peer_id: number | null };
export type MessageDeletedFrame = {
  type: "message_deleted";
  room_id: number | null;
  peer_id: number | null;
  message_id: number;
};
/** Contacts (docs/api.md M05): a hint to refetch friends, requests, bans and dialogs. */
export type ContactsChangedFrame = { type: "contacts_changed" };
/** Unread (docs/api.md M07): this user's count for one chat after a read in any of their tabs. */
export type UnreadFrame = { type: "unread"; room_id: number | null; peer_id: number | null; count: number };
export type ServerFrame =
  | ReadyFrame
  | PresenceFrame
  | RoomChangedFrame
  | RoomRemovedFrame
  | InvitationsChangedFrame
  | MessageCreatedFrame
  | MessageUpdatedFrame
  | MessageDeletedFrame
  | ContactsChangedFrame
  | UnreadFrame;

/** Close code: not authenticated, or this browser's session ended. Do not reconnect. */
export const CLOSE_NOT_AUTHENTICATED = 4401;
/** Close code: the page's origin is not allowed. Retrying cannot help. */
export const CLOSE_FORBIDDEN_ORIGIN = 4403;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isStatus(value: unknown): value is PresenceStatus {
  return value === "online" || value === "afk" || value === "offline";
}

function isPresenceEntry(value: unknown): value is { user_id: number; status: "online" | "afk" } {
  return isRecord(value) && typeof value.user_id === "number" && (value.status === "online" || value.status === "afk");
}

/** Parses a text frame; returns null for anything this client does not understand. */
export function parseServerFrame(text: string): ServerFrame | null {
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch {
    return null;
  }
  if (!isRecord(value)) return null;
  if (
    value.type === "ready" &&
    typeof value.user_id === "number" &&
    Array.isArray(value.presence) &&
    value.presence.every(isPresenceEntry)
  ) {
    return { type: "ready", user_id: value.user_id, presence: value.presence };
  }
  if (value.type === "presence" && typeof value.user_id === "number" && isStatus(value.status)) {
    return { type: "presence", user_id: value.user_id, status: value.status };
  }
  if (value.type === "room_changed" && typeof value.room_id === "number") {
    return { type: "room_changed", room_id: value.room_id };
  }
  if (
    value.type === "room_removed" &&
    typeof value.room_id === "number" &&
    (value.reason === "left" || value.reason === "banned" || value.reason === "deleted")
  ) {
    return { type: "room_removed", room_id: value.room_id, reason: value.reason };
  }
  if (value.type === "invitations_changed") return { type: "invitations_changed" };
  const peer = typeof value.peer_id === "number" ? value.peer_id : null;
  if ((value.type === "message_created" || value.type === "message_updated") && isMessage(value.message)) {
    return { type: value.type, message: value.message, peer_id: peer };
  }
  if (
    value.type === "message_deleted" &&
    (typeof value.room_id === "number" || (value.room_id === null && peer !== null)) &&
    typeof value.message_id === "number"
  ) {
    return { type: "message_deleted", room_id: value.room_id, peer_id: peer, message_id: value.message_id };
  }
  if (value.type === "contacts_changed") return { type: "contacts_changed" };
  if (value.type === "unread" && typeof value.count === "number") {
    const room = typeof value.room_id === "number" ? value.room_id : null;
    if ((room === null) !== (peer === null)) return { type: "unread", room_id: room, peer_id: peer, count: value.count };
  }
  return null;
}
