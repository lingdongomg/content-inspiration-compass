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

export interface AccountSummary {
  id: string;
  platform: string;
  sec_uid: string;
  nickname: string | null;
  avatar_url: string | null;
  douyin_id: string | null;
  bio: string | null;
  verified: boolean;
  followers: number | null;
  following_count: number | null;
  total_likes: number | null;
  works_count: number | null;
  role: string;
  status: string;
  build_status: "pending" | "ready" | "failed";
  build_error: string | null;
  note: string | null;
  track_id: string | null;
  last_synced_at: string | null;
}

export interface RecentWork {
  work_id: string;
  title: string | null;
  cover_url: string | null;
  web_url: string | null;
  publish_time: string | null;
  duration_sec: number | null;
  stats: { digg: number; comment: number; collect: number; share: number };
}

export interface AccountDetail extends AccountSummary {
  recent_works: RecentWork[];
}

export interface AddAccountResult {
  account: AccountSummary;
  created: boolean;
  job_id: string | null;
  resolved_sec_uid: string;
}

export function addAccount(input: string, role?: string): Promise<AddAccountResult> {
  return apiFetch<AddAccountResult>("/api/accounts", {
    method: "POST",
    body: JSON.stringify(role ? { input, role } : { input }),
  });
}

export function getAccountDetail(accountId: string): Promise<AccountDetail> {
  return apiFetch<AccountDetail>(`/api/accounts/${encodeURIComponent(accountId)}`, {}, { timeoutMs: 8_000 });
}

export function rebuildAccount(
  accountId: string,
): Promise<{ account_id: string; job_id: string | null; build_status: string }> {
  return apiFetch<{ account_id: string; job_id: string | null; build_status: string }>(
    `/api/accounts/${encodeURIComponent(accountId)}/rebuild`,
    { method: "POST" },
  );
}

export type AccountRole = "me" | "benchmark" | "cross" | "observe" | "dropped";

export interface MeBinding {
  me_account_id: string | null;
  hint: string | null;
}

export function getMeBinding(): Promise<MeBinding> {
  return apiFetch<MeBinding>("/api/accounts/me-binding", {}, { timeoutMs: 5_000 });
}

export interface AccountUpdatePatch {
  role?: AccountRole;
  status?: "active" | "paused";
  note?: string | null;
}

export interface UpdateAccountResult {
  account: AccountSummary;
  previous_me_account_id: string | null;
  me_account_id: string | null;
  hint: string | null;
}

export function updateAccount(accountId: string, patch: AccountUpdatePatch): Promise<UpdateAccountResult> {
  return apiFetch<UpdateAccountResult>(`/api/accounts/${encodeURIComponent(accountId)}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
}
