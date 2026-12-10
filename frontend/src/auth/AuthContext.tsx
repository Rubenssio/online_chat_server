import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { ApiError, apiRequest } from "../api/client";
import { isUser, type User } from "../api/types";

type AuthState =
  | { status: "loading" }
  // `notice`: a one-line message for the sign-in page, e.g. after the account was deleted.
  | { status: "anonymous"; notice?: string }
  | { status: "signedIn"; user: User };

type AuthContextValue = {
  state: AuthState;
  signIn: (email: string, password: string, remember: boolean) => Promise<void>;
  register: (email: string, username: string, password: string) => Promise<void>;
  signOut: () => Promise<void>;
  /** Delete the account (2.1.5) after checking the password; signs out on success. */
  deleteAccount: (password: string) => Promise<void>;
  /** Forget the user locally, e.g. after the current session was revoked. */
  markSignedOut: () => void;
};

const AuthContext = createContext<AuthContextValue | null>(null);

function asUser(body: unknown): User {
  if (!isUser(body)) throw new ApiError(500, "unknown_error");
  return body;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState>({ status: "loading" });

  useEffect(() => {
    let cancelled = false;
    apiRequest("GET", "/api/auth/me")
      .then((body) => {
        if (!cancelled) setState({ status: "signedIn", user: asUser(body) });
      })
      .catch(() => {
        if (!cancelled) setState({ status: "anonymous" });
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const signIn = useCallback(async (email: string, password: string, remember: boolean) => {
    const user = asUser(await apiRequest("POST", "/api/auth/login", { email, password, remember }));
    setState({ status: "signedIn", user });
  }, []);

  const register = useCallback(async (email: string, username: string, password: string) => {
    const user = asUser(await apiRequest("POST", "/api/auth/register", { email, username, password }));
    setState({ status: "signedIn", user });
  }, []);

  const signOut = useCallback(async () => {
    try {
      await apiRequest("POST", "/api/auth/logout");
    } catch (error) {
      // Already signed out on the server: fine. Anything else: surface it.
      if (!(error instanceof ApiError && error.status === 401)) throw error;
    }
    setState({ status: "anonymous" });
  }, []);

  const deleteAccount = useCallback(async (password: string) => {
    await apiRequest("POST", "/api/auth/account/delete", { password });
    // The route guard then sends the user to the sign-in page, which shows the notice.
    setState({ status: "anonymous", notice: "Your account was deleted." });
  }, []);

  const markSignedOut = useCallback(() => setState({ status: "anonymous" }), []);

  const value = useMemo(
    () => ({ state, signIn, register, signOut, deleteAccount, markSignedOut }),
    [state, signIn, register, signOut, deleteAccount, markSignedOut],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components -- hook belongs with its provider
export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside AuthProvider");
  return value;
}
