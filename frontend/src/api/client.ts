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

/** Calls the API and returns the parsed JSON body (or null for 204). Throws ApiError otherwise. */
export async function apiRequest(method: string, path: string, body?: unknown): Promise<unknown> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (UNSAFE.has(method)) headers["X-CSRF-Protection"] = "1";
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers,
      credentials: "same-origin",
      body: body === undefined ? undefined : JSON.stringify(body),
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
  invalid_or_expired_token: "This reset link is invalid, expired or already used. Ask for a new one.",
  rate_limited: "Too many attempts. Wait a minute and try again.",
  validation_error: "Some fields are not valid.",
  network_error: "Cannot reach the server. Check your connection.",
  not_authenticated: "Your session has ended. Sign in again.",
  session_not_found: "That session no longer exists.",
};

/** A sentence for the user describing an error from apiRequest. */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return MESSAGES[error.code] ?? "Something went wrong. Try again.";
  return "Something went wrong. Try again.";
}
