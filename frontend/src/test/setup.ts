import "@testing-library/jest-dom/vitest";

import { FakeWebSocket } from "./fakeWebSocket";

// Plain assignment (not vi.stubGlobal), so `vi.unstubAllGlobals()` in tests does not remove it.
globalThis.WebSocket = FakeWebSocket as unknown as typeof WebSocket;
