import type { XmppStatus, XmppTraffic } from "../api/xmpp";

export type Rate = { messagesIn: number; messagesOut: number };

/** Messages per second per peer domain between two snapshots (by their server-side `now`). */
export function rates(previous: XmppStatus | null, current: XmppStatus): Map<string, Rate> {
  const result = new Map<string, Rate>();
  if (!previous?.now || !current.now) return result;
  const seconds = (new Date(current.now).getTime() - new Date(previous.now).getTime()) / 1000;
  if (!(seconds > 0)) return result;
  const before = new Map(previous.traffic.map((t) => [t.remote, t]));
  for (const t of current.traffic) {
    const old: XmppTraffic | undefined = before.get(t.remote);
    if (!old) continue;
    result.set(t.remote, {
      messagesIn: Math.max(0, t.messages_in - old.messages_in) / seconds,
      messagesOut: Math.max(0, t.messages_out - old.messages_out) / seconds,
    });
  }
  return result;
}
