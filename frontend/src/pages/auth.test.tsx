// M01 UI tests: sign in, register, forgot/reset password, profile, sessions (2.1.1-2.1.4, 2.2.4, 3.5).
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ALICE, callInit, renderApp, stubApi } from "../test/fakeApi";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const ANON = { "GET /api/auth/me": { status: 401, body: { detail: "not_authenticated" } } };
const SIGNED_IN = { "GET /api/auth/me": { status: 200, body: ALICE } };

function headers(init: RequestInit | undefined): Record<string, string> {
  return (init?.headers ?? {}) as Record<string, string>;
}

describe("sign in (2.1.3, 3.5)", () => {
  it("anonymous visitors are sent to the sign-in page", async () => {
    stubApi(ANON);
    renderApp("/");
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  });

  it("signs in with email, password and keep-me-signed-in, sending the CSRF header", async () => {
    const fetchMock = stubApi({ ...ANON, "POST /api/auth/login": { status: 200, body: ALICE } });
    renderApp("/signin");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText(/Email/), "alice@example.com");
    await user.type(screen.getByLabelText(/Password/), "s3cret-pass");
    expect(screen.getByLabelText("Keep me signed in")).toBeChecked();
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("heading", { name: "Welcome, alice" })).toBeInTheDocument();
    const init = callInit(fetchMock, "POST /api/auth/login");
    expect(headers(init)["X-CSRF-Protection"]).toBe("1");
    expect(JSON.parse(String(init?.body))).toEqual({
      email: "alice@example.com",
      password: "s3cret-pass",
      remember: true,
    });
  });

  it("can sign in without keeping the session after the browser closes", async () => {
    const fetchMock = stubApi({ ...ANON, "POST /api/auth/login": { status: 200, body: ALICE } });
    renderApp("/signin");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText(/Email/), "alice@example.com");
    await user.type(screen.getByLabelText(/Password/), "s3cret-pass");
    await user.click(screen.getByLabelText("Keep me signed in"));
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await screen.findByRole("heading", { name: "Welcome, alice" });
    expect(JSON.parse(String(callInit(fetchMock, "POST /api/auth/login")?.body))).toMatchObject({ remember: false });
  });

  it("shows a readable error for wrong credentials", async () => {
    stubApi({ ...ANON, "POST /api/auth/login": { status: 401, body: { detail: "invalid_credentials" } } });
    renderApp("/signin");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText(/Email/), "alice@example.com");
    await user.type(screen.getByLabelText(/Password/), "wrong-pass");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Wrong email or password.");
  });

  it("a signed-in user is restored on reload (persistent login)", async () => {
    stubApi(SIGNED_IN);
    renderApp("/");
    expect(await screen.findByRole("heading", { name: "Welcome, alice" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign out" })).toBeInTheDocument();
  });

  it("sign out calls logout and returns to sign in", async () => {
    const fetchMock = stubApi({ ...SIGNED_IN, "POST /api/auth/logout": { status: 204 } });
    renderApp("/");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(callInit(fetchMock, "POST /api/auth/logout")).toBeDefined();
  });
});

describe("register (2.1.1, 2.1.2)", () => {
  it("validates fields before calling the server", async () => {
    const fetchMock = stubApi(ANON);
    renderApp("/register");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText(/Email/), "not-an-email");
    await user.type(screen.getByLabelText(/^Username/), "ab");
    await user.type(screen.getByLabelText(/^Password/), "short");
    await user.type(screen.getByLabelText(/Confirm password/), "other");
    await user.click(screen.getByRole("button", { name: "Create account" }));
    expect(screen.getByText("Enter a valid email address.")).toBeInTheDocument();
    expect(screen.getByText("Use 3-32 characters: letters, digits, _ . -")).toBeInTheDocument();
    expect(screen.getByText("Use at least 8 characters.")).toBeInTheDocument();
    expect(screen.getByText("Passwords do not match.")).toBeInTheDocument();
    expect(callInit(fetchMock, "POST /api/auth/register")).toBeUndefined();
  });

  it("registers and signs in; a taken username is explained", async () => {
    let calls = 0;
    stubApi({
      ...ANON,
      "POST /api/auth/register": () =>
        ++calls === 1 ? { status: 409, body: { detail: "username_taken" } } : { status: 201, body: ALICE },
    });
    renderApp("/register");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText(/Email/), "alice@example.com");
    await user.type(screen.getByLabelText(/^Username/), "alice");
    await user.type(screen.getByLabelText(/^Password/), "s3cret-pass");
    await user.type(screen.getByLabelText(/Confirm password/), "s3cret-pass");
    await user.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("This username is taken.");
    await user.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByRole("heading", { name: "Welcome, alice" })).toBeInTheDocument();
  });
});

describe("password reset and change (2.1.4)", () => {
  it("forgot password confirms without revealing accounts and points to the dev mailbox", async () => {
    stubApi({
      ...ANON,
      "POST /api/auth/password/forgot": { status: 202, body: { dev_mailbox_url: "http://localhost:8025" } },
    });
    renderApp("/forgot-password");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText(/Email/), "alice@example.com");
    await user.click(screen.getByRole("button", { name: "Send reset link" }));
    const status = await screen.findByRole("status");
    expect(status).toHaveTextContent("If an account exists for alice@example.com");
    expect(screen.getByRole("link", { name: "http://localhost:8025" })).toHaveAttribute(
      "href",
      "http://localhost:8025",
    );
  });

  it("no mailbox hint when the server does not give one (real SMTP)", async () => {
    stubApi({ ...ANON, "POST /api/auth/password/forgot": { status: 202, body: { dev_mailbox_url: null } } });
    renderApp("/forgot-password");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText(/Email/), "alice@example.com");
    await user.click(screen.getByRole("button", { name: "Send reset link" }));
    expect(await screen.findByRole("status")).not.toHaveTextContent("Mailpit");
  });

  it("reset page sends the token from the link with the new password", async () => {
    const fetchMock = stubApi({ ...ANON, "POST /api/auth/password/reset": { status: 204 } });
    renderApp("/reset-password?token=abc123");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText(/^New password/), "new-s3cret");
    await user.type(screen.getByLabelText(/Confirm new password/), "new-s3cret");
    await user.click(screen.getByRole("button", { name: "Set new password" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Your password was changed");
    expect(JSON.parse(String(callInit(fetchMock, "POST /api/auth/password/reset")?.body))).toEqual({
      token: "abc123",
      new_password: "new-s3cret",
    });
  });

  it("reset page explains an expired link", async () => {
    stubApi({
      ...ANON,
      "POST /api/auth/password/reset": { status: 400, body: { detail: "invalid_or_expired_token" } },
    });
    renderApp("/reset-password?token=old");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText(/^New password/), "new-s3cret");
    await user.type(screen.getByLabelText(/Confirm new password/), "new-s3cret");
    await user.click(screen.getByRole("button", { name: "Set new password" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("invalid, expired or already used");
  });

  it("profile shows the immutable username and changes the password", async () => {
    const fetchMock = stubApi({ ...SIGNED_IN, "POST /api/auth/password/change": { status: 204 } });
    renderApp("/profile");
    expect(await screen.findByText(/cannot be changed/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/Username/)).not.toBeInTheDocument();
    const user = userEvent.setup();
    await user.type(screen.getByLabelText(/Current password/), "old-s3cret");
    await user.type(screen.getByLabelText(/^New password/), "new-s3cret");
    await user.type(screen.getByLabelText(/Confirm new password/), "new-s3cret");
    await user.click(screen.getByRole("button", { name: "Change password" }));
    expect(await screen.findByText("Password changed.")).toBeInTheDocument();
    expect(JSON.parse(String(callInit(fetchMock, "POST /api/auth/password/change")?.body))).toEqual({
      current_password: "old-s3cret",
      new_password: "new-s3cret",
    });
  });
});

describe("delete account (2.1.5)", () => {
  async function openDialog() {
    renderApp("/profile");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Delete account…" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete account" });
    return { user, dialog };
  }

  it("explains what goes and asks for the password in a modal", async () => {
    const fetchMock = stubApi(SIGNED_IN);
    const { user, dialog } = await openDialog();
    expect(dialog).toHaveTextContent("deletes the rooms you own");
    expect(dialog).toHaveTextContent("removes you from all other rooms");
    await user.click(screen.getByRole("button", { name: "Delete my account" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Enter your password");
    expect(callInit(fetchMock, "POST /api/auth/account/delete")).toBeUndefined();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("shows the server's error for a wrong password and stays signed in", async () => {
    stubApi({
      ...SIGNED_IN,
      "POST /api/auth/account/delete": { status: 400, body: { detail: "invalid_password" } },
    });
    const { user } = await openDialog();
    await user.type(screen.getByLabelText(/^Password/), "wrong-pass");
    await user.click(screen.getByRole("button", { name: "Delete my account" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The password is wrong.");
    expect(screen.getByRole("dialog", { name: "Delete account" })).toBeInTheDocument();
  });

  it("deletes with the password and lands on sign-in with a notice", async () => {
    const fetchMock = stubApi({ ...SIGNED_IN, "POST /api/auth/account/delete": { status: 204 } });
    const { user } = await openDialog();
    await user.type(screen.getByLabelText(/^Password/), "s3cret-pass");
    await user.click(screen.getByRole("button", { name: "Delete my account" }));
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Your account was deleted.");
    const init = callInit(fetchMock, "POST /api/auth/account/delete");
    expect(headers(init)["X-CSRF-Protection"]).toBe("1");
    expect(JSON.parse(String(init?.body))).toEqual({ password: "s3cret-pass" });
  });
});

describe("active sessions (2.2.4)", () => {
  const sessions = [
    {
      id: 2,
      browser: "Firefox on Linux",
      user_agent: "Mozilla/5.0 (X11; Linux x86_64) Firefox/133.0",
      ip: "10.0.0.2",
      created_at: "2026-12-10T11:00:00Z",
      last_seen_at: "2026-12-10T11:05:00Z",
      current: false,
    },
    {
      id: 1,
      browser: "Chrome on Windows",
      user_agent: "Mozilla/5.0 (Windows NT 10.0) Chrome/131.0",
      ip: "10.0.0.1",
      created_at: "2026-12-10T10:00:00Z",
      last_seen_at: "2026-12-10T10:05:00Z",
      current: true,
    },
  ];

  it("lists sessions with browser and IP and marks this browser", async () => {
    stubApi({ ...SIGNED_IN, "GET /api/sessions": { status: 200, body: sessions } });
    renderApp("/sessions");
    expect(await screen.findByText("Firefox on Linux")).toBeInTheDocument();
    expect(screen.getByText("10.0.0.2")).toBeInTheDocument();
    expect(screen.getByText("This browser")).toBeInTheDocument();
  });

  it("signs out another session and reloads the list", async () => {
    let listed = sessions;
    const fetchMock = stubApi({
      ...SIGNED_IN,
      "GET /api/sessions": () => ({ status: 200, body: listed }),
      "DELETE /api/sessions/2": () => {
        listed = sessions.filter((s) => s.id !== 2);
        return { status: 204 };
      },
    });
    renderApp("/sessions");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /Sign out Firefox on Linux/ }));
    expect(await screen.findByText("Signed out Firefox on Linux.")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("button", { name: /Sign out Firefox/ })).not.toBeInTheDocument());
    expect(headers(callInit(fetchMock, "DELETE /api/sessions/2"))["X-CSRF-Protection"]).toBe("1");
  });

  it("signing out this browser's session returns to sign in", async () => {
    stubApi({
      ...SIGNED_IN,
      "GET /api/sessions": { status: 200, body: sessions },
      "DELETE /api/sessions/1": { status: 204 },
    });
    renderApp("/sessions");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /Sign out Chrome on Windows \(this browser\)/ }));
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  });
});
