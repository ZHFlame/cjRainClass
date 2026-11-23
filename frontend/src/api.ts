import type { ApiDetail } from "./types";

let csrfToken = "";

export function setCsrfToken(token: string) {
  csrfToken = token;
}

export function getCsrfToken() {
  return csrfToken;
}

export class ApiError extends Error {
  status: number;
  detail: ApiDetail | string | null;

  constructor(status: number, message: string, detail: ApiDetail | string | null = null) {
    super(message);
    this.status = status;
    this.detail = detail;
  }

  get code(): string | undefined {
    return typeof this.detail === "object" && this.detail ? this.detail.code : undefined;
  }
}

function extractMessage(status: number, payload: unknown): { message: string; detail: ApiDetail | string | null } {
  const detail = (payload as { detail?: ApiDetail | string })?.detail ?? null;
  if (typeof detail === "string") {
    return { message: detail, detail };
  }
  if (detail && typeof detail === "object") {
    return { message: detail.message || `请求失败（${status}）`, detail };
  }
  return { message: `请求失败（${status}）`, detail: null };
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  headers.set("Accept", "application/json");
  const method = (options.method || "GET").toUpperCase();
  if (options.body !== undefined && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (csrfToken && method !== "GET" && method !== "HEAD") {
    headers.set("X-CSRF-Token", csrfToken);
  }

  const response = await fetch(path, {
    ...options,
    headers,
    credentials: "include",
  });

  if (response.status === 401 && !path.startsWith("/api/auth/login") && path !== "/api/setup") {
    window.dispatchEvent(new Event("auth:unauthorized"));
  }

  if (!response.ok) {
    let payload: unknown = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
    const { message, detail } = extractMessage(response.status, payload);
    throw new ApiError(response.status, message, detail);
  }

  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export const api = {
  get<T>(path: string) {
    return request<T>(path);
  },
  post<T>(path: string, body?: unknown) {
    return request<T>(path, {
      method: "POST",
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  },
  patch<T>(path: string, body: unknown) {
    return request<T>(path, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
  },
  put<T>(path: string, body: unknown) {
    return request<T>(path, {
      method: "PUT",
      body: JSON.stringify(body),
    });
  },
  del<T>(path: string) {
    return request<T>(path, { method: "DELETE" });
  },
};
