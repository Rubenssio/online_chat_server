import { useEffect, useState } from "react";

import { fetchXmppInfo, type XmppInfo } from "../api/xmpp";

/**
 * Jabber connect details for the signed-in user (S01), or null while loading or when unavailable.
 * Pass the user id (or null when signed out) so a different user fetches again.
 */
export function useXmppInfo(userId: number | null): XmppInfo | null {
  const [info, setInfo] = useState<{ userId: number; info: XmppInfo } | null>(null);
  useEffect(() => {
    if (userId === null) return;
    let active = true;
    fetchXmppInfo()
      .then((result) => {
        if (active) setInfo({ userId, info: result });
      })
      .catch(() => {
        // Not fatal: without it the Jabber section and the admin link are simply not shown.
      });
    return () => {
      active = false;
    };
  }, [userId]);
  return info !== null && info.userId === userId ? info.info : null;
}
