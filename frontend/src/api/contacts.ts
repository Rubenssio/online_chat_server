// Contacts and dialogs API (contract: docs/api.md, section M05): types, runtime guards and call wrappers.
import { apiRequest } from "./client";
import type { UserRef } from "./rooms";

export type Friend = { user: UserRef; since: string };
export type FriendRequest = { user: UserRef; text: string; created_at: string };
export type FriendRequests = { incoming: FriendRequest[]; outgoing: FriendRequest[] };
export type UserBan = { user: UserRef; created_at: string };
/** `blocked`: either side banned the other; only `active` dialogs accept new messages (2.3.5, 2.3.6). */
export type DialogState = "active" | "not_friends" | "blocked";
export type Dialog = { peer: UserRef; state: DialogState; last_message_id: number | null };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}
function isUserRef(value: unknown): value is UserRef {
  return isRecord(value) && typeof value.id === "number" && typeof value.username === "string";
}
function listOf<T>(guard: (value: unknown) => value is T) {
  return (value: unknown): value is T[] => Array.isArray(value) && value.every(guard);
}
function isFriend(value: unknown): value is Friend {
  return isRecord(value) && isUserRef(value.user) && typeof value.since === "string";
}
function isFriendRequest(value: unknown): value is FriendRequest {
  return (
    isRecord(value) && isUserRef(value.user) && typeof value.text === "string" && typeof value.created_at === "string"
  );
}
function isFriendRequests(value: unknown): value is FriendRequests {
  return isRecord(value) && listOf(isFriendRequest)(value.incoming) && listOf(isFriendRequest)(value.outgoing);
}
function isUserBan(value: unknown): value is UserBan {
  return isRecord(value) && isUserRef(value.user) && typeof value.created_at === "string";
}
export function isDialog(value: unknown): value is Dialog {
  return (
    isRecord(value) &&
    isUserRef(value.peer) &&
    (value.state === "active" || value.state === "not_friends" || value.state === "blocked") &&
    (value.last_message_id === null || typeof value.last_message_id === "number")
  );
}
function isRequestResult(value: unknown): value is { status: "pending" | "friends" } {
  return isRecord(value) && (value.status === "pending" || value.status === "friends");
}

async function typed<T>(promise: Promise<unknown>, guard: (value: unknown) => value is T): Promise<T> {
  const body = await promise;
  if (!guard(body)) throw new Error("unexpected response");
  return body;
}

export const contactsApi = {
  friends: () => typed(apiRequest("GET", "/api/friends"), listOf(isFriend)),
  removeFriend: (userId: number) => apiRequest("DELETE", `/api/friends/${userId}`),
  requests: () => typed(apiRequest("GET", "/api/friend-requests"), isFriendRequests),
  sendRequest: (username: string, text: string) =>
    typed(apiRequest("POST", "/api/friend-requests", { username, text }), isRequestResult),
  accept: (userId: number) => apiRequest("POST", `/api/friend-requests/${userId}/accept`),
  /** Declines an incoming request or cancels an outgoing one. */
  dropRequest: (userId: number) => apiRequest("DELETE", `/api/friend-requests/${userId}`),
  bans: () => typed(apiRequest("GET", "/api/user-bans"), listOf(isUserBan)),
  ban: (userId: number) => apiRequest("POST", "/api/user-bans", { user_id: userId }),
  unban: (userId: number) => apiRequest("DELETE", `/api/user-bans/${userId}`),
  dialogs: () => typed(apiRequest("GET", "/api/dialogs"), listOf(isDialog)),
  dialog: (userId: number) => typed(apiRequest("GET", `/api/dialogs/${userId}`), isDialog),
};
