import type { ProblemDetails } from "./problem";

export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

export interface ApiClientOptions {
  baseUrl: string;
  fetch?: FetchLike;
}

export interface HealthResponse {
  status: "ok";
  service: string;
  environment: string;
  version: string;
}

export interface ReadinessResponse {
  status: "ready" | "not_ready";
  checks: Record<string, "ok" | "unavailable">;
}

const FALLBACK_TYPE = "about:blank";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

export function isProblemDetails(value: unknown): value is ProblemDetails {
  if (!isRecord(value)) {
    return false;
  }

  return (
    typeof value.type === "string" &&
    typeof value.title === "string" &&
    typeof value.status === "number" &&
    typeof value.detail === "string" &&
    typeof value.code === "string"
  );
}

function fallbackProblem(response: Response): ProblemDetails {
  const title = response.statusText || "Request failed";
  return {
    type: FALLBACK_TYPE,
    title,
    status: response.status,
    detail: `The server responded with status ${response.status}.`,
    code: "http_error",
  };
}

async function parseProblem(response: Response): Promise<ProblemDetails> {
  const fallback = fallbackProblem(response);
  const contentType = response.headers.get("content-type") ?? "";

  if (!contentType.includes("json")) {
    return fallback;
  }

  try {
    const body: unknown = await response.json();
    if (isProblemDetails(body)) {
      return body;
    }
    if (isRecord(body) && typeof body.detail === "string") {
      return { ...fallback, detail: body.detail };
    }
  } catch {
    return fallback;
  }

  return fallback;
}

export class ApiError extends Error {
  readonly problem: ProblemDetails;
  readonly status: number;

  constructor(problem: ProblemDetails) {
    super(problem.detail || problem.title);
    this.name = "ApiError";
    this.problem = problem;
    this.status = problem.status;
  }

  get requestId(): string | undefined {
    return this.problem.request_id;
  }
}

export class ApiClient {
  private readonly baseUrl: string;
  private readonly fetchImpl: FetchLike;

  constructor(options: ApiClientOptions) {
    this.baseUrl = options.baseUrl.trim().replace(/\/+$/, "");
    this.fetchImpl = options.fetch ?? ((input, init) => globalThis.fetch(input, init));
  }

  health(signal?: AbortSignal): Promise<HealthResponse> {
    return this.request<HealthResponse>("/health", { signal });
  }

  readiness(signal?: AbortSignal): Promise<ReadinessResponse> {
    return this.request<ReadinessResponse>("/health/ready", { signal });
  }

  private async request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const headers = new Headers(init.headers);
    headers.set("Accept", "application/json");

    const response = await this.fetchImpl(`${this.baseUrl}${path}`, {
      ...init,
      headers,
    });

    if (!response.ok) {
      throw new ApiError(await parseProblem(response));
    }

    if (response.status === 204) {
      return undefined as T;
    }

    return (await response.json()) as T;
  }
}

export function createApiClient(options: ApiClientOptions): ApiClient {
  return new ApiClient(options);
}
