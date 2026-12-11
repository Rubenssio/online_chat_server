// Jabber (XMPP), stretch S01 (contract: docs/api.md, section S01).
import { apiRequest } from "./client";

export type XmppInfo = {
  domain: string;
  jid: string;
  client_host: string;
  client_port: number;
  is_admin: boolean;
};

export type XmppClient = {
  jid: string;
  ip: string | null;
  secure: boolean;
  connected_at: string | null;
  idle: boolean;
};

export type XmppServer = {
  direction: "in" | "out";
  remote: string;
  secure: boolean;
  authenticated: boolean;
  connected_at: string | null;
};

export type XmppTraffic = {
  remote: string;
  stanzas_in: number;
  stanzas_out: number;
  messages_in: number;
  messages_out: number;
  bytes_in: number;
  bytes_out: number;
  connections_in: number;
  connections_out: number;
  last_activity: string | null;
};

export type XmppStatus = {
  domain: string;
  started_at: string | null;
  now: string | null;
  clients: XmppClient[];
  servers: XmppServer[];
  traffic: XmppTraffic[];
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

const isOptionalString = (v: unknown) => v === null || typeof v === "string";
const isNumber = (v: unknown) => typeof v === "number" && Number.isFinite(v);

export function isXmppInfo(value: unknown): value is XmppInfo {
  return (
    isRecord(value) &&
    typeof value.domain === "string" &&
    typeof value.jid === "string" &&
    typeof value.client_host === "string" &&
    isNumber(value.client_port) &&
    typeof value.is_admin === "boolean"
  );
}

function isClient(v: unknown): v is XmppClient {
  return (
    isRecord(v) &&
    typeof v.jid === "string" &&
    isOptionalString(v.ip) &&
    typeof v.secure === "boolean" &&
    isOptionalString(v.connected_at) &&
    typeof v.idle === "boolean"
  );
}

function isServer(v: unknown): v is XmppServer {
  return (
    isRecord(v) &&
    (v.direction === "in" || v.direction === "out") &&
    typeof v.remote === "string" &&
    typeof v.secure === "boolean" &&
    typeof v.authenticated === "boolean" &&
    isOptionalString(v.connected_at)
  );
}

const COUNTERS = [
  "stanzas_in",
  "stanzas_out",
  "messages_in",
  "messages_out",
  "bytes_in",
  "bytes_out",
  "connections_in",
  "connections_out",
] as const;

function isTraffic(v: unknown): v is XmppTraffic {
  return isRecord(v) && typeof v.remote === "string" && isOptionalString(v.last_activity) && COUNTERS.every((k) => isNumber(v[k]));
}

export function isXmppStatus(value: unknown): value is XmppStatus {
  return (
    isRecord(value) &&
    typeof value.domain === "string" &&
    isOptionalString(value.started_at) &&
    isOptionalString(value.now) &&
    Array.isArray(value.clients) &&
    value.clients.every(isClient) &&
    Array.isArray(value.servers) &&
    value.servers.every(isServer) &&
    Array.isArray(value.traffic) &&
    value.traffic.every(isTraffic)
  );
}

export async function fetchXmppInfo(): Promise<XmppInfo> {
  const body = await apiRequest("GET", "/api/xmpp");
  if (!isXmppInfo(body)) throw new Error("bad response");
  return body;
}

export async function fetchXmppStatus(): Promise<XmppStatus> {
  const body = await apiRequest("GET", "/api/admin/xmpp/status");
  if (!isXmppStatus(body)) throw new Error("bad response");
  return body;
}
