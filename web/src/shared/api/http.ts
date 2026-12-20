interface ErrorEnvelope {
  error?: {
    code?: string;
    message?: string;
    request_id?: string;
  };
}

declare global {
  interface Window {
    __CLASSMATE_TOKEN__?: string;
  }
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string;

  constructor(message: string, status: number, code: string, requestId: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

export function authHeaders(): Record<string, string> {
  const token = typeof window !== "undefined" ? window.__CLASSMATE_TOKEN__ : "";
  return token ? { "X-ClassMate-Token": token } : {};
}

/** `<img>` cannot send custom headers; image asset routes accept ?token=. */
export function assetUrl(runId: string, relPath: string): string {
  const clean = relPath.replace(/\\/g, "/").replace(/^\.?\//, "");
  const encoded = clean.split("/").map(encodeURIComponent).join("/");
  const base = `/api/v1/runs/${encodeURIComponent(runId)}/assets/${encoded}`;
  const token = typeof window !== "undefined" ? window.__CLASSMATE_TOKEN__ : "";
  return token ? `${base}?token=${encodeURIComponent(token)}` : base;
}

async function parseEnvelope(response: Response): Promise<ErrorEnvelope> {
  try {
    return (await response.json()) as ErrorEnvelope;
  } catch {
    return {};
  }
}

export async function errorFromResponse(response: Response): Promise<ApiError> {
  const envelope = await parseEnvelope(response);
  return new ApiError(
    envelope.error?.message || `请求失败（${response.status}）`,
    response.status,
    envelope.error?.code || "http_error",
    envelope.error?.request_id || response.headers.get("x-request-id") || "",
  );
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      headers: { Accept: "application/json", ...authHeaders(), ...(init?.headers ?? {}) },
    });
  } catch {
    throw new ApiError("连不上本地服务，请确认 ClassMate 新 API 已启动。", 0, "network_error", "");
  }
  if (!response.ok) throw await errorFromResponse(response);
  return (await response.json()) as T;
}