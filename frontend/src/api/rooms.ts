// Rooms API (contract: docs/api.md, section M03): types, runtime guards and small call wrappers.
import { apiRequest } from "./client";

export type Role = "owner" | "admin" | "member";
export type Visibility = "public" | "private";
export type UserRef = { id: number; username: string };

export type Room = {
  id: number;
  name: string;
  description: string;
  visibility: Visibility;
  owner: UserRef;
  member_count: number;
  created_at: string;
  my_role: Role | null;
};
export type RoomPage = { items: Room[]; total: number };
export type Member = { id: number; username: string; role: Role; joined_at: string };
export type Ban = { user: UserRef; banned_by: UserRef | null; created_at: string };
export type Invitation = {
  room: { id: number; name: string; description: string };
  invited_by: UserRef | null;
  created_at: string;
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}
function isRole(value: unknown): value is Role {
  return value === "owner" || value === "admin" || value === "member";
}
function isUserRef(value: unknown): value is UserRef {
  return isRecord(value) && typeof value.id === "number" && typeof value.username === "string";
}
function listOf<T>(guard: (value: unknown) => value is T) {
  return (value: unknown): value is T[] => Array.isArray(value) && value.every(guard);
}

export function isRoom(value: unknown): value is Room {
  return (
    isRecord(value) &&
    typeof value.id === "number" &&
    typeof value.name === "string" &&
    typeof value.description === "string" &&
    (value.visibility === "public" || value.visibility === "private") &&
    isUserRef(value.owner) &&
    typeof value.member_count === "number" &&
    typeof value.created_at === "string" &&
    (value.my_role === null || isRole(value.my_role))
  );
}
export const isRoomList = listOf(isRoom);
export function isRoomPage(value: unknown): value is RoomPage {
  return isRecord(value) && isRoomList(value.items) && typeof value.total === "number";
}
export function isMember(value: unknown): value is Member {
  return (
    isRecord(value) &&
    typeof value.id === "number" &&
    typeof value.username === "string" &&
    isRole(value.role) &&
    typeof value.joined_at === "string"
  );
}
export const isMemberList = listOf(isMember);
export function isBan(value: unknown): value is Ban {
  return (
    isRecord(value) &&
    isUserRef(value.user) &&
    (value.banned_by === null || isUserRef(value.banned_by)) &&
    typeof value.created_at === "string"
  );
}
export const isBanList = listOf(isBan);
export function isInvitation(value: unknown): value is Invitation {
  return (
    isRecord(value) &&
    isRecord(value.room) &&
    typeof value.room.id === "number" &&
    typeof value.room.name === "string" &&
    typeof value.room.description === "string" &&
    (value.invited_by === null || isUserRef(value.invited_by)) &&
    typeof value.created_at === "string"
  );
}
export const isInvitationList = listOf(isInvitation);

async function typed<T>(promise: Promise<unknown>, guard: (value: unknown) => value is T): Promise<T> {
  const body = await promise;
  if (!guard(body)) throw new Error("unexpected response");
  return body;
}

export const roomsApi = {
  catalog: (q: string, offset: number, limit = 50) => {
    const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    if (q) params.set("q", q);
    return typed(apiRequest("GET", `/api/rooms?${params.toString()}`), isRoomPage);
  },
  mine: () => typed(apiRequest("GET", "/api/rooms/mine"), isRoomList),
  get: (id: number) => typed(apiRequest("GET", `/api/rooms/${id}`), isRoom),
  create: (body: { name: string; description: string; visibility: Visibility }) =>
    typed(apiRequest("POST", "/api/rooms", body), isRoom),
  update: (id: number, body: { name?: string; description?: string; visibility?: Visibility }) =>
    typed(apiRequest("PATCH", `/api/rooms/${id}`, body), isRoom),
  remove: (id: number) => apiRequest("DELETE", `/api/rooms/${id}`),
  join: (id: number) => typed(apiRequest("POST", `/api/rooms/${id}/join`), isRoom),
  leave: (id: number) => apiRequest("POST", `/api/rooms/${id}/leave`),
  members: (id: number) => typed(apiRequest("GET", `/api/rooms/${id}/members`), isMemberList),
  removeMember: (id: number, userId: number) => apiRequest("DELETE", `/api/rooms/${id}/members/${userId}`),
  bans: (id: number) => typed(apiRequest("GET", `/api/rooms/${id}/bans`), isBanList),
  ban: (id: number, userId: number) => apiRequest("POST", `/api/rooms/${id}/bans`, { user_id: userId }),
  unban: (id: number, userId: number) => apiRequest("DELETE", `/api/rooms/${id}/bans/${userId}`),
  makeAdmin: (id: number, userId: number) => apiRequest("PUT", `/api/rooms/${id}/admins/${userId}`),
  removeAdmin: (id: number, userId: number) => apiRequest("DELETE", `/api/rooms/${id}/admins/${userId}`),
  invite: (id: number, username: string) => apiRequest("POST", `/api/rooms/${id}/invitations`, { username }),
  invitations: () => typed(apiRequest("GET", "/api/invitations"), isInvitationList),
  decline: (roomId: number) => apiRequest("DELETE", `/api/invitations/${roomId}`),
};
