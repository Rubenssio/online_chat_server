// M09 UI tests: top menu (4.1, Appendix A "Profile ▼"), skip link, page titles, collapsible sidebar
// (4.1.1, Appendix A), narrow-screen menu. Contract: docs/ui-contract.md.
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ALICE, renderApp, stubApi } from "../test/fakeApi";
import { PageErrorBoundary } from "./PageErrorBoundary";
import { FakeWebSocket } from "../test/fakeWebSocket";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  FakeWebSocket.reset();
  localStorage.clear();
});

function signedIn() {
  return stubApi({
    "GET /api/auth/me": { status: 200, body: ALICE },
    "GET /api/rooms/mine": { status: 200, body: [] },
    "GET /api/invitations": { status: 200, body: [] },
    "GET /api/rooms?limit=50&offset=0": { status: 200, body: { items: [], total: 0 } },
    "GET /api/health": { status: 200, body: { status: "ok", database: "ok" } },
  });
}

/** Makes every `max-width` media query match, as on a phone. */
function narrowScreen() {
  vi.stubGlobal(
    "matchMedia",
    (query: string) =>
      ({
        matches: query.includes("max-width"),
        media: query,
        onchange: null,
        addListener: () => {},
        removeListener: () => {},
        addEventListener: () => {},
        removeEventListener: () => {},
        dispatchEvent: () => false,
      }) as MediaQueryList,
  );
}

describe("every page", () => {
  it("starts with a skip link that moves focus to main", async () => {
    signedIn();
    renderApp("/");
    await screen.findByRole("heading", { name: "Welcome, alice" });
    const user = userEvent.setup();
    await user.tab();
    const skip = screen.getByRole("link", { name: "Skip to main content" });
    expect(skip).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(screen.getByRole("main")).toHaveFocus();
  });

  it("sets the document title per page", async () => {
    signedIn();
    renderApp("/rooms");
    await screen.findByRole("heading", { name: "Public rooms", level: 1 });
    await waitFor(() => expect(document.title).toBe("Public rooms · Online Chat"));
  });

  it("titles the sign-in page for visitors", async () => {
    stubApi({ "GET /api/auth/me": { status: 401, body: { detail: "not_authenticated" } } });
    renderApp("/signin");
    await screen.findByRole("heading", { name: "Sign in" });
    expect(document.title).toBe("Sign in · Online Chat");
  });

  it("the profile page has a single h1", async () => {
    signedIn();
    renderApp("/profile");
    await screen.findByRole("heading", { name: "Change password" });
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });
});

describe("top menu (4.1)", () => {
  it("marks the current page and offers Profile and Delete account in the Profile menu", async () => {
    signedIn();
    renderApp("/rooms");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "Public Rooms" })).toHaveAttribute("aria-current", "page");
    expect(within(nav).getByRole("link", { name: "Contacts" })).not.toHaveAttribute("aria-current");
    const user = userEvent.setup();
    await user.click(within(nav).getByRole("button", { name: "Profile" }));
    const menu = screen.getByRole("menu", { name: "Profile menu" });
    expect(within(menu).getByText("Signed in as alice")).toBeInTheDocument();
    await user.click(within(menu).getByRole("menuitem", { name: "Delete account" }));
    expect(await screen.findByRole("dialog", { name: "Delete account" })).toBeInTheDocument();
  });

  it("folds into one menu on a narrow screen", async () => {
    narrowScreen();
    signedIn();
    renderApp("/");
    await screen.findByRole("heading", { name: "Welcome, alice" });
    expect(screen.queryByRole("link", { name: "Public Rooms" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Hide sidebar" })).not.toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Open menu" }));
    const menu = screen.getByRole("menu", { name: "Main menu" });
    const items = within(menu).getAllByRole("menuitem").map((el) => el.textContent);
    expect(within(menu).getByText("Signed in as alice")).toBeInTheDocument();
    expect(items).toEqual(["Public Rooms", "Private Rooms", "Contacts", "Sessions", "Profile", "Delete account", "Sign out"]);
    await user.click(within(menu).getByRole("menuitem", { name: "Contacts" }));
    expect(await screen.findByRole("heading", { name: "Contacts", level: 1 })).toBeInTheDocument();
  });
});

describe("sidebar (4.1.1)", () => {
  it("collapses and remembers the choice", async () => {
    signedIn();
    const { unmount } = renderApp("/");
    await screen.findByRole("heading", { name: "Welcome, alice" });
    const aside = screen.getByRole("complementary", { name: "Rooms, contacts and members" });
    const user = userEvent.setup();
    const hide = screen.getByRole("button", { name: "Hide sidebar" });
    expect(hide).toHaveAttribute("aria-expanded", "true");
    expect(hide).toHaveAttribute("aria-controls", aside.id);
    await user.click(hide);
    expect(screen.queryByRole("complementary")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Show sidebar" })).toHaveAttribute("aria-expanded", "false");

    act(() => unmount());
    FakeWebSocket.reset();
    renderApp("/");
    await screen.findByRole("heading", { name: "Welcome, alice" });
    await user.click(screen.getByRole("button", { name: "Show sidebar" }));
    expect(screen.getByRole("complementary", { name: "Rooms, contacts and members" })).toBeInTheDocument();
  });
});

describe("page errors", () => {
  it("shows a reload button instead of a blank page when a page fails to load", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {}); // React logs the caught error
    const Broken = () => {
      throw new Error("chunk missing");
    };
    render(
      <PageErrorBoundary>
        <Broken />
      </PageErrorBoundary>,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("could not be loaded");
    expect(screen.getByRole("button", { name: "Reload" })).toBeInTheDocument();
  });

  it("recovers when the user navigates to another page", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const Broken = () => {
      throw new Error("chunk missing");
    };
    const { rerender } = render(
      <PageErrorBoundary resetKey="/rooms">
        <Broken />
      </PageErrorBoundary>,
    );
    expect(screen.getByRole("alert")).toBeInTheDocument();
    rerender(
      <PageErrorBoundary resetKey="/contacts">
        <p>Contacts page</p>
      </PageErrorBoundary>,
    );
    expect(screen.getByText("Contacts page")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});
