import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

import { fetchXmppInfo, type XmppInfo } from "../api/xmpp";
import { useAuth } from "../auth/AuthContext";

const XmppInfoContext = createContext<XmppInfo | null>(null);

/**
 * Loads the Jabber connect details (S01) once per signed-in user and shares them, so the header (admin link)
 * and the profile page (Jabber section) do not each request `/api/xmpp`.
 */
export function XmppInfoProvider({ children }: { children: ReactNode }) {
  const { state } = useAuth();
  const userId = state.status === "signedIn" ? state.user.id : null;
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
  const value = info !== null && info.userId === userId ? info.info : null;
  return <XmppInfoContext.Provider value={value}>{children}</XmppInfoContext.Provider>;
}

/** Jabber connect details for the signed-in user, or null while loading, when signed out or unavailable. */
// eslint-disable-next-line react-refresh/only-export-components -- hook belongs with its provider
export function useXmppInfo(): XmppInfo | null {
  return useContext(XmppInfoContext);
}
