import "@testing-library/jest-dom/vitest";
import { configure } from "@testing-library/react";

import { FakeWebSocket } from "./fakeWebSocket";

// Plain assignment (not vi.stubGlobal), so `vi.unstubAllGlobals()` in tests does not remove it.
globalThis.WebSocket = FakeWebSocket as unknown as typeof WebSocket;

// Pages are lazy-loaded (React.lazy); the first import of a page in a test file takes longer than the default
// 1 s wait of `findBy*` while Vite transforms it.
configure({ asyncUtilTimeout: 3000 });
