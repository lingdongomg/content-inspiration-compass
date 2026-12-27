/**
 * API 客户端（T0-F3 错误信封 / T0-F4 前端基座）。
 *
 * 约定：
 * - 基础地址来自构建期 NEXT_PUBLIC_API_BASE_URL，默认 http://127.0.0.1:8100
 * - 非 2xx 响应解析统一错误信封 { error: { code, message, details? }, request_id }
 * - 超时默认 15s，健康检查等可单独传入更短超时
 */

export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8100"
).replace(/\/+$/, "");

export interface ApiErrorPayload {
  error?: {
    code?: string;
    message?: string;
    details?: unknown;
  };
  request_id?: string;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId?: string;
  readonly details?: unknown;

  constructor(status: number, code: string, message: string, requestId?: string, details?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.details = details;
  }
}

export interface ApiFetchOptions {
  timeoutMs?: number;
}

export async function apiFetch<T>(
  path: string,
  init: RequestInit = {},
  options: ApiFetchOptions = {},
): Promise<T> {
  const controller = new AbortController();
  const timeoutMs = options.timeoutMs ?? 15_000;
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const headers: Record<string, string> = {
      Accept: "application/json",
      ...(init.body ? { "Content-Type": "application/json" } : {}),
      ...((init.headers as Record<string, string> | undefined) ?? {}),
    };

    const response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      headers,
      cache: "no-store",
      credentials: "omit",
      signal: controller.signal,
    });

    const headerRequestId = response.headers.get("X-Request-ID") ?? undefined;

    if (!response.ok) {
      let payload: ApiErrorPayload | null = null;
      try {
        payload = (await response.json()) as ApiErrorPayload;
      } catch {
        payload = null;
      }
      const code = payload?.error?.code ?? "HTTP_ERROR";
      const message = payload?.error?.message ?? `请求失败（HTTP ${response.status}）`;
      const requestId = payload?.request_id ?? headerRequestId;
      throw new ApiError(response.status, code, message, requestId, payload?.error?.details);
    }

    if (response.status === 204) {
      return undefined as T;
    }
    return (await response.json()) as T;
  } finally {
    clearTimeout(timer);
  }
}

export interface ApiHealthCheck {
  status: string;
  latency_ms?: number;
  error?: string;
}

export interface ApiHealth {
  status: "ok" | "degraded";
  service: string;
  version: string;
  checks?: Record<string, ApiHealthCheck>;
}

export function getApiHealth(timeoutMs = 3_000): Promise<ApiHealth> {
  return apiFetch<ApiHealth>("/api/health", {}, { timeoutMs });
}

export interface AccountCollectStatus {
  account_id: string;
  status: "active" | "paused" | "login_required" | "error" | "dropped";
  action_required: boolean;
  hint: string | null;
}

export function getAccountCollectStatus(accountId: string): Promise<AccountCollectStatus> {
  return apiFetch<AccountCollectStatus>(
    `/api/accounts/${encodeURIComponent(accountId)}/collect-status`,
    {},
    { timeoutMs: 5_000 },
  );
}

export function resumeAccount(accountId: string): Promise<{ account_id: string; status: "active" }> {
  return apiFetch<{ account_id: string; status: "active" }>(
    `/api/accounts/${encodeURIComponent(accountId)}/resume`,
    { method: "POST" },
  );
}
