import { useEffect } from "react";

export const APP_NAME = "Online Chat";

/**
 * Sets `document.title` to "<title> · Online Chat" while the page is shown, so screen readers announce the
 * page and browser tabs can be told apart. `null` keeps the app name (e.g. while a room is loading).
 */
export function usePageTitle(title: string | null) {
  useEffect(() => {
    document.title = title ? `${title} · ${APP_NAME}` : APP_NAME;
  }, [title]);
}
