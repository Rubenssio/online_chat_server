// Response types and runtime guards for the M01 API (docs/api.md). Never cast network JSON.

export type User = { id: number; email: string; username: string; created_at: string };

export type SessionInfo = {
  id: number;
  browser: string;
  user_agent: string;
  ip: string | null;
  created_at: string;
  last_seen_at: string;
  current: boolean;
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

export function isUser(value: unknown): value is User {
  return (
    isRecord(value) &&
    typeof value.id === "number" &&
    typeof value.email === "string" &&
    typeof value.username === "string" &&
    typeof value.created_at === "string"
  );
}

export function isSessionInfo(value: unknown): value is SessionInfo {
  return (
    isRecord(value) &&
    typeof value.id === "number" &&
    typeof value.browser === "string" &&
    typeof value.user_agent === "string" &&
    (value.ip === null || typeof value.ip === "string") &&
    typeof value.created_at === "string" &&
    typeof value.last_seen_at === "string" &&
    typeof value.current === "boolean"
  );
}

export function isSessionList(value: unknown): value is SessionInfo[] {
  return Array.isArray(value) && value.every(isSessionInfo);
}

export function isForgotResponse(value: unknown): value is { dev_mailbox_url: string | null } {
  return isRecord(value) && (value.dev_mailbox_url === null || typeof value.dev_mailbox_url === "string");
}
