// WebSocket frames (contract: docs/api.md, section M02). Never cast network JSON: use these guards.

export type PresenceStatus = "online" | "afk" | "offline";

export type ReadyFrame = {
  type: "ready";
  user_id: number;
  presence: { user_id: number; status: "online" | "afk" }[];
};
export type PresenceFrame = { type: "presence"; user_id: number; status: PresenceStatus };
export type ServerFrame = ReadyFrame | PresenceFrame;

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
  return null;
}
