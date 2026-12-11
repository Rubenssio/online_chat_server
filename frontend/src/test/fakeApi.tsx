// Test helpers: a fetch stub that answers by "METHOD path", and a renderer for the whole app.
import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { vi } from "vitest";

import { App } from "../App";
import { AuthProvider } from "../auth/AuthContext";

export type Reply = { status: number; body?: unknown };
/** A route handler. It may return a promise to hold the answer back (out-of-order response tests). */
export type Handler = (init: RequestInit | undefined) => Reply | Promise<Reply>;

export const ALICE = { id: 1, email: "alice@example.com", username: "alice", created_at: "2026-12-10T10:00:00Z" };

/** Stubs fetch. Unknown routes answer 404. Returns the mock for call inspection. */
export function stubApi(routes: Record<string, Handler | Reply>) {
  const fetchMock = vi.fn<typeof fetch>((input, init) => {
    const key = `${init?.method ?? "GET"} ${String(input)}`;
    const route = routes[key];
    const reply = route === undefined ? { status: 404 } : typeof route === "function" ? route(init) : route;
    const toResponse = (r: Reply) => {
      const text = r.body === undefined ? "" : JSON.stringify(r.body);
      return new Response(r.status === 204 ? null : text, { status: r.status });
    };
    return reply instanceof Promise ? reply.then(toResponse) : Promise.resolve(toResponse(reply));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

export function renderApp(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  );
}

/** Headers of the n-th call to `key` ("METHOD path"). */
export function callInit(fetchMock: ReturnType<typeof stubApi>, key: string): RequestInit | undefined {
  const call = fetchMock.mock.calls.find(([input, init]) => `${init?.method ?? "GET"} ${String(input)}` === key);
  return call?.[1];
}
