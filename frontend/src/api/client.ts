// Thin wrapper around fetch for the backend API (contract: docs/api.md).
// Same origin, so the session cookie is sent automatically; unsafe methods carry the CSRF header.

export class ApiError extends Error {
  readonly status: number;
  /** Stable error code from `{"detail": "<code>"}`, or "validation_error" / "network_error". */
  readonly code: string;

  constructor(status: number, code: string) {
    super(code);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

const UNSAFE = new Set(["POST", "PUT", "PATCH", "DELETE"]);

function errorCode(body: unknown): string {
  if (typeof body === "object" && body !== null && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) return "validation_error";
  }
  return "unknown_error";
}

/**
 * Calls the API and returns the parsed JSON body (or null for 204). Throws ApiError otherwise.
 * A FormData body is sent as multipart (the browser sets the boundary); anything else as JSON.
 */
export async function apiRequest(method: string, path: string, body?: unknown): Promise<unknown> {
  const headers: Record<string, string> = {};
  const multipart = body instanceof FormData;
  if (body !== undefined && !multipart) headers["Content-Type"] = "application/json";
  if (UNSAFE.has(method)) headers["X-CSRF-Protection"] = "1";
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers,
      credentials: "same-origin",
      body: body === undefined ? undefined : multipart ? body : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "network_error");
  }
  const text = await response.text();
  let parsed: unknown = null;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = null;
    }
  }
  if (!response.ok) throw new ApiError(response.status, errorCode(parsed));
  return parsed;
}

const MESSAGES: Record<string, string> = {
  email_taken: "An account with this email already exists.",
  username_taken: "This username is taken.",
  invalid_credentials: "Wrong email or password.",
  invalid_current_password: "The current password is wrong.",
  invalid_password: "The password is wrong.",
  invalid_or_expired_token: "This reset link is invalid, expired or already used. Ask for a new one.",
  rate_limited: "Too many attempts. Wait a minute and try again.",
  validation_error: "Some fields are not valid.",
  network_error: "Cannot reach the server. Check your connection.",
  not_authenticated: "Your session has ended. Sign in again.",
  session_not_found: "That session no longer exists.",
  room_name_taken: "A room with this name already exists.",
  room_not_found: "This room does not exist or you have no access to it.",
  not_a_member: "You are not a member of this room.",
  not_admin: "Only room admins can do that.",
  not_owner: "Only the room owner can do that.",
  banned_from_room: "You are banned from this room.",
  owner_cannot_leave: "The owner cannot leave the room; delete it instead.",
  member_not_found: "That user is not a member of this room.",
  user_not_found: "No user with that username.",
  cannot_target_owner: "The owner cannot be removed, banned or lose admin status.",
  cannot_target_self: "You cannot do that to yourself.",
  ban_not_found: "That user is not banned.",
  room_not_private: "Invitations are for private rooms only.",
  already_member: "That user is already a member.",
  user_banned: "That user is banned from this room. Unban them first.",
  invitation_not_found: "That invitation no longer exists.",
  reply_not_found: "The message you are replying to was deleted.",
  message_not_found: "That message no longer exists.",
  not_author: "Only the author can do that.",
  friend_not_found: "You are not friends with this user.",
  request_not_found: "That friend request no longer exists.",
  already_friends: "You are already friends.",
  blocked: "You cannot contact this user.",
  not_friends: "You can only message friends.",
  empty_file: "The file is empty.",
  file_too_large: "Files can be at most 20 MB.",
  image_too_large: "Images can be at most 3 MB.",
  attachment_not_found: "That file is no longer available.",
  xmpp_unavailable: "The Jabber server is not reachable right now.",
};

/** A sentence for the user describing an error from apiRequest. */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return MESSAGES[error.code] ?? "Something went wrong. Try again.";
  return "Something went wrong. Try again.";
}
