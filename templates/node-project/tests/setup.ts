// Offline-by-default guard: any HTTP request without an MSW handler fails the test.
// Add handlers per test with server.use(...); never call live providers here.
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll } from "vitest";

export const server = setupServer();

beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
afterEach(() => server.resetHandlers());
afterAll(() => server.close());
