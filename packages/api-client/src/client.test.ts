import { describe, expect, it, vi } from "vitest";

import { ApiError, createApiClient, isProblemDetails, type FetchLike } from "./client";

function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...headers },
  });
}

function mockFetch(handler: FetchLike) {
  return vi.fn<FetchLike>(handler);
}

const healthBody = {
  status: "ok",
  service: "music-platform-api",
  environment: "test",
  version: "0.1.0",
};

describe("ApiClient", () => {
  it("normalises the base URL and requests the health endpoint", async () => {
    const fetchMock = mockFetch(async () => jsonResponse(healthBody));
    const client = createApiClient({ baseUrl: "http://localhost:8000/api/v1///", fetch: fetchMock });

    const result = await client.health();

    expect(result.status).toBe("ok");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const firstCall = fetchMock.mock.calls[0];
    expect(firstCall?.[0]).toBe("http://localhost:8000/api/v1/health");
    const init = firstCall?.[1];
    expect(new Headers(init?.headers).get("Accept")).toBe("application/json");
  });

  it("throws a typed ApiError containing the problem details", async () => {
    const problem = {
      type: "about:blank",
      title: "Not ready",
      status: 503,
      detail: "A required dependency is unavailable.",
      code: "service_not_ready",
      request_id: "req-123",
    };
    const fetchMock = mockFetch(async () =>
      jsonResponse(problem, 503, { "content-type": "application/problem+json" }),
    );
    const client = createApiClient({ baseUrl: "http://localhost:8000/api/v1", fetch: fetchMock });

    try {
      await client.readiness();
      throw new Error("Expected readiness() to fail");
    } catch (error) {
      expect(error).toBeInstanceOf(ApiError);
      const apiError = error as ApiError;
      expect(apiError.status).toBe(503);
      expect(apiError.problem.code).toBe("service_not_ready");
      expect(apiError.requestId).toBe("req-123");
      expect(apiError.message).toBe("A required dependency is unavailable.");
    }
  });

  it("creates a fallback problem for non-JSON error responses", async () => {
    const fetchMock = mockFetch(
      async () => new Response("upstream failure", { status: 502, statusText: "Bad Gateway" }),
    );
    const client = createApiClient({ baseUrl: "http://localhost:8000/api/v1", fetch: fetchMock });

    await expect(client.health()).rejects.toMatchObject({
      name: "ApiError",
      status: 502,
      problem: { code: "http_error", title: "Bad Gateway" },
    });
  });

  it("passes an abort signal to fetch", async () => {
    const fetchMock = mockFetch(async () => jsonResponse(healthBody));
    const controller = new AbortController();
    const client = createApiClient({ baseUrl: "http://localhost:8000/api/v1", fetch: fetchMock });

    await client.health(controller.signal);

    expect(fetchMock.mock.calls[0]?.[1]?.signal).toBe(controller.signal);
  });
});

describe("isProblemDetails", () => {
  it("accepts a complete problem document", () => {
    expect(
      isProblemDetails({ type: "about:blank", title: "Bad request", status: 400, detail: "Invalid", code: "bad_request" }),
    ).toBe(true);
  });

  it("rejects values that are missing required fields", () => {
    expect(isProblemDetails(null)).toBe(false);
    expect(isProblemDetails({ title: "Bad request", status: 400 })).toBe(false);
  });
});
