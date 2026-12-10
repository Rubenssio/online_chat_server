// M00 foundation acceptance tests: HealthStatus component.
// No requirement section is implemented in M00; this covers the health-check contract.
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { HealthStatus } from "./HealthStatus";

function jsonResponse(body: unknown, status: number): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function stubFetch(impl: () => Promise<Response>) {
  const fetchMock = vi.fn<typeof fetch>(impl);
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => {
  // globals: false means Testing Library cannot register its own cleanup.
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("HealthStatus (M00 health check)", () => {
  it("M00: calls fetch('/api/health') exactly once on mount", async () => {
    const fetchMock = stubFetch(() => Promise.resolve(jsonResponse({ status: "ok", database: "ok" }, 200)));

    render(<HealthStatus />);

    await waitFor(() => {
      expect(screen.getByRole("status")).toHaveTextContent("Backend: ok");
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/api/health");
  });

  it("M00: shows 'Checking backend…' in a status region while loading", () => {
    stubFetch(() => new Promise<Response>(() => {}));

    render(<HealthStatus />);

    expect(screen.getByRole("status")).toHaveTextContent("Checking backend…");
  });

  it("M00: shows backend and database ok when the health check succeeds", async () => {
    stubFetch(() => Promise.resolve(jsonResponse({ status: "ok", database: "ok" }, 200)));

    render(<HealthStatus />);

    await waitFor(() => {
      expect(screen.getByRole("status")).toHaveTextContent("Backend: ok");
    });
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("Database: ok");
    expect(status).not.toHaveTextContent("Checking backend…");
    expect(status).not.toHaveTextContent("unavailable");
  });

  it("M00: shows 'Backend: unavailable' when fetch rejects", async () => {
    stubFetch(() => Promise.reject(new TypeError("Failed to fetch")));

    render(<HealthStatus />);

    await waitFor(() => {
      expect(screen.getByRole("status")).toHaveTextContent("Backend: unavailable");
    });
    expect(screen.getByRole("status")).not.toHaveTextContent("Backend: ok");
  });

  it("M00: shows 'Backend: unavailable' when the response is not ok (503)", async () => {
    stubFetch(() => Promise.resolve(jsonResponse({ status: "error", database: "error" }, 503)));

    render(<HealthStatus />);

    await waitFor(() => {
      expect(screen.getByRole("status")).toHaveTextContent("Backend: unavailable");
    });
    const status = screen.getByRole("status");
    expect(status).not.toHaveTextContent("Backend: ok");
    expect(status).not.toHaveTextContent("Checking backend…");
  });

  it("M00: a non-ok response is unavailable even if its body claims ok", async () => {
    stubFetch(() => Promise.resolve(jsonResponse({ status: "ok", database: "ok" }, 503)));

    render(<HealthStatus />);

    await waitFor(() => {
      expect(screen.getByRole("status")).toHaveTextContent("Backend: unavailable");
    });
  });
});
