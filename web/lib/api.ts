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

// --------------------------------------------------------------------------- 标签体系（T2-F3）

export type TagKind = "system" | "custom";

export interface TagItem {
  id: string;
  name: string;
  kind: TagKind;
  category: string | null;
  color: string | null;
  description: string | null;
  sort: number;
  account_count: number;
  pending_count: number;
}

export interface TagListResult {
  items: TagItem[];
  total: number;
}

export function listTags(): Promise<TagListResult> {
  return apiFetch<TagListResult>("/api/tags", {}, { timeoutMs: 8_000 });
}

export interface TagCreateInput {
  name: string;
  category?: string | null;
  color?: string | null;
  description?: string | null;
}

export function createTag(input: TagCreateInput): Promise<Omit<TagItem, "account_count" | "pending_count">> {
  return apiFetch("/api/tags", { method: "POST", body: JSON.stringify(input) });
}

export interface TagUpdateInput {
  name?: string | null;
  category?: string | null;
  color?: string | null;
  description?: string | null;
}

export function updateTag(
  tagId: string,
  patch: TagUpdateInput,
): Promise<Omit<TagItem, "account_count" | "pending_count">> {
  return apiFetch(`/api/tags/${encodeURIComponent(tagId)}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
}

export function deleteTag(tagId: string): Promise<{ deleted: boolean; affected_accounts: number }> {
  return apiFetch(`/api/tags/${encodeURIComponent(tagId)}`, { method: "DELETE" });
}

export function mergeTag(
  sourceTagId: string,
  targetTagId: string,
): Promise<{ merged_into: string; moved_accounts: number; source_deleted: boolean }> {
  return apiFetch(`/api/tags/${encodeURIComponent(sourceTagId)}/merge`, {
    method: "POST",
    body: JSON.stringify({ target_tag_id: targetTagId }),
  });
}

export interface AccountTag {
  id: string;
  name: string;
  kind: TagKind;
  category: string | null;
  color: string | null;
  source: "auto" | "manual";
  confirmed: boolean;
  confidence: number | null;
}

export interface AccountTagsResult {
  account_id: string;
  items: AccountTag[];
  total: number;
}

export function getAccountTags(accountId: string): Promise<AccountTagsResult> {
  return apiFetch<AccountTagsResult>(`/api/accounts/${encodeURIComponent(accountId)}/tags`, {}, { timeoutMs: 8_000 });
}

export function attachAccountTag(
  accountId: string,
  tagId: string,
): Promise<{ account_id: string; tag_id: string; name: string }> {
  return apiFetch(`/api/accounts/${encodeURIComponent(accountId)}/tags`, {
    method: "POST",
    body: JSON.stringify({ tag_id: tagId }),
  });
}

export function detachAccountTag(
  accountId: string,
  tagId: string,
): Promise<{ deleted: boolean; was_attached: boolean }> {
  return apiFetch(
    `/api/accounts/${encodeURIComponent(accountId)}/tags/${encodeURIComponent(tagId)}`,
    { method: "DELETE" },
  );
}

export interface RecomputeTagsResult {
  account_id: string;
  tags: string[];
  posts_30d: number;
  weekly_posts: number;
  burst_rate: number | null;
  burst_sample: number;
}

export function recomputeAccountTags(accountId: string): Promise<RecomputeTagsResult> {
  return apiFetch<RecomputeTagsResult>(`/api/accounts/${encodeURIComponent(accountId)}/tags/recompute`, {
    method: "POST",
  });
}

export interface ClassifyFormResult {
  account_id: string;
  suggested_form: string;
  confidence: number;
  low_confidence: boolean;
  reason: string;
  tag_id: string;
  needs_confirmation: boolean;
}

export function classifyAccountForm(accountId: string): Promise<ClassifyFormResult> {
  return apiFetch<ClassifyFormResult>(
    `/api/accounts/${encodeURIComponent(accountId)}/tags/classify-form`,
    { method: "POST" },
    { timeoutMs: 70_000 },
  );
}

export function confirmAccountTag(
  accountId: string,
  tagId: string,
): Promise<{ account_id: string; tag_id: string; confirmed: boolean }> {
  return apiFetch(
    `/api/accounts/${encodeURIComponent(accountId)}/tags/${encodeURIComponent(tagId)}/confirm`,
    { method: "POST" },
  );
}

export function setAccountForm(
  accountId: string,
  form: string,
): Promise<{ account_id: string; form: string; tag_id: string }> {
  return apiFetch(`/api/accounts/${encodeURIComponent(accountId)}/form`, {
    method: "PUT",
    body: JSON.stringify({ form }),
  });
}

export const CONTENT_FORMS = ["口播", "剧情", "图文", "测评", "教程", "vlog", "切片", "混剪"] as const;

// --------------------------------------------------------------------------- 分组（T2-F4）

export type GroupKind = "static" | "smart";

export interface GroupRuleCondition {
  field: string;
  op: string;
  value: number | string | string[];
}

export interface GroupRule {
  version?: number;
  match?: "all" | "any";
  conditions: GroupRuleCondition[];
}

export interface GroupSummary {
  id: string;
  name: string;
  description: string | null;
  kind: GroupKind;
  rule_json: GroupRule | null;
  color: string | null;
  sort: number;
  last_recomputed_at: string | null;
  created_at: string;
  updated_at: string;
  member_count: number;
  manual_count: number;
  rule_count: number;
}

export interface GroupMember {
  account_id: string;
  sec_uid: string;
  nickname: string | null;
  avatar_url: string | null;
  douyin_id: string | null;
  followers: number | null;
  role: string;
  status: string;
  build_status: string;
  note: string | null;
  added_by: "manual" | "rule";
  created_at: string;
}

export interface GroupStats {
  member_count: number;
  manual_count: number;
  rule_count: number;
  role_counts: Record<string, number>;
  avg_followers: number | null;
  total_followers: number;
}

export interface RecomputeGroupResult {
  group_id: string;
  matched: number;
  added: number;
  removed: number;
  manual_kept: number;
  member_count: number;
  recomputed_at: string;
}

export interface GroupDetail extends GroupSummary {
  members: GroupMember[];
  stats: GroupStats;
  recomputed?: RecomputeGroupResult;
}

export interface GroupCreateInput {
  name: string;
  kind: GroupKind;
  description?: string | null;
  color?: string | null;
  rule?: GroupRule | null;
}

export interface GroupUpdateInput {
  name?: string | null;
  description?: string | null;
  color?: string | null;
  rule?: GroupRule | null;
}

export interface AddGroupMemberResult {
  group_id: string;
  group_kind: GroupKind;
  account_id: string;
  added_by: "manual";
  changed: boolean;
  pinned: boolean;
}

export function listGroups(): Promise<{ items: GroupSummary[]; total: number }> {
  return apiFetch("/api/groups", {}, { timeoutMs: 8_000 });
}

export function createGroup(input: GroupCreateInput): Promise<GroupSummary> {
  return apiFetch("/api/groups", { method: "POST", body: JSON.stringify(input) });
}

export function getGroup(groupId: string): Promise<GroupDetail> {
  return apiFetch(`/api/groups/${encodeURIComponent(groupId)}`, {}, { timeoutMs: 8_000 });
}

export function updateGroup(groupId: string, patch: GroupUpdateInput): Promise<GroupDetail> {
  return apiFetch(`/api/groups/${encodeURIComponent(groupId)}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
}

export function deleteGroup(groupId: string): Promise<{ deleted: boolean; removed_members: number }> {
  return apiFetch(`/api/groups/${encodeURIComponent(groupId)}`, { method: "DELETE" });
}

export function recomputeGroup(groupId: string): Promise<RecomputeGroupResult> {
  return apiFetch(`/api/groups/${encodeURIComponent(groupId)}/recompute`, { method: "POST" });
}

export function recomputeAllGroups(): Promise<{ groups: number; results: RecomputeGroupResult[] }> {
  return apiFetch("/api/groups/recompute", { method: "POST" });
}

export function addGroupMember(groupId: string, accountId: string): Promise<AddGroupMemberResult> {
  return apiFetch(`/api/groups/${encodeURIComponent(groupId)}/members`, {
    method: "POST",
    body: JSON.stringify({ account_id: accountId }),
  });
}

export function removeGroupMember(
  groupId: string,
  accountId: string,
): Promise<{ group_id: string; account_id: string; removed: boolean }> {
  return apiFetch(
    `/api/groups/${encodeURIComponent(groupId)}/members/${encodeURIComponent(accountId)}`,
    { method: "DELETE" },
  );
}

// --------------------------------------------------------------------------- 粉丝快照与画像卡（T2-F5）

export interface AccountSnapshotPoint {
  stat_date: string;
  followers: number | null;
  total_likes: number | null;
  works_count: number | null;
  delta_followers: number | null;
  captured_at: string;
}

export interface FollowerTrend {
  days: 7 | 30 | 90;
  start_date: string;
  end_date: string;
  points: AccountSnapshotPoint[];
  point_count: number;
  insufficient_history: boolean;
  hint: string | null;
}

export interface UpdateFrequency {
  window_days: number;
  posts_30d: number;
  weekly_posts: number;
  tag: string;
  label: string;
  last_publish_at: string | null;
}

export interface BurstMetrics {
  window_days: number;
  sample: number;
  viral: number;
  rate: number | null;
  rate_percent: number | null;
  tag: string | null;
  label: string | null;
  insufficient_sample: boolean;
}

export interface ContentFormShare {
  form: string;
  confirmed: boolean;
  source: "auto" | "manual";
  confidence: number | null;
  ratio: number;
}

export interface WorkTypeShare {
  work_type: string;
  label: string;
  count: number;
  ratio: number;
}

export interface PublishHours {
  basis_works: number;
  hours: number[];
  by_weekday_hour: number[][];
  weekday_labels: string[];
  peak_hour: number | null;
  peak_count: number;
}

export interface TopWord {
  word: string;
  count: number;
  score: number;
  kind: "hashtag" | "keyword";
}

export interface ProfileWork {
  work_id: string;
  title: string | null;
  cover_url: string | null;
  web_url: string | null;
  publish_time: string | null;
  work_type: string;
  duration_sec: number | null;
  hashtags: string[];
  stats: { digg: number; comment: number; collect: number; share: number };
}

export interface ProfileCard {
  account: AccountSummary;
  generated_at: string;
  trend: FollowerTrend;
  update_frequency: UpdateFrequency;
  burst: BurstMetrics;
  content_forms: ContentFormShare[];
  work_types: WorkTypeShare[];
  publish_hours: PublishHours;
  top_words: TopWord[];
  recent_works: ProfileWork[];
}

export function getProfileCard(accountId: string, days: 7 | 30 | 90): Promise<ProfileCard> {
  return apiFetch<ProfileCard>(
    `/api/accounts/${encodeURIComponent(accountId)}/profile-card?days=${days}`,
    {},
    { timeoutMs: 10_000 },
  );
}

// --------------------------------------------------------------------------- 账号池列表、批量操作与导出（T2-F6）

export interface AccountTagSummary {
  id: string;
  name: string;
  kind: TagKind;
  category: string | null;
  color: string | null;
}

export interface AccountGroupSummary {
  id: string;
  name: string;
  kind: GroupKind;
}

export interface AccountListItem extends AccountSummary {
  created_at: string;
  size_tag: string | null;
  size_label: string | null;
  posts_30d: number;
  weekly_posts_30d: number;
  burst_sample_30d: number;
  burst_viral_30d: number;
  burst_rate_30d: number | null;
  burst_label: string | null;
  tags: AccountTagSummary[];
  groups: AccountGroupSummary[];
}

export interface AccountListResult {
  items: AccountListItem[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}

export type AccountListSort = "created_at" | "followers" | "last_synced_at" | "nickname" | "burst_rate_30d";

export interface AccountListQuery {
  role?: string;
  status?: string;
  size?: string;
  tags?: string;
  tag_match?: "all" | "any";
  groups?: string;
  group_match?: "any" | "all";
  q?: string;
  sort?: AccountListSort;
  order?: "asc" | "desc";
  page?: number;
  page_size?: number;
}

function buildAccountQueryString(query: AccountListQuery, includePaging: boolean): string {
  const params = new URLSearchParams();
  const entries: [string, string | number | undefined][] = [
    ["role", query.role],
    ["status", query.status],
    ["size", query.size],
    ["tags", query.tags],
    ["tag_match", query.tags ? query.tag_match : undefined],
    ["groups", query.groups],
    ["group_match", query.groups ? query.group_match : undefined],
    ["q", query.q?.trim() || undefined],
    ["sort", query.sort],
    ["order", query.order],
  ];
  if (includePaging) {
    entries.push(["page", query.page], ["page_size", query.page_size]);
  }
  for (const [key, value] of entries) {
    if (value !== undefined && value !== null && value !== "") {
      params.set(key, String(value));
    }
  }
  return params.toString();
}

export function listAccounts(query: AccountListQuery): Promise<AccountListResult> {
  const qs = buildAccountQueryString(query, true);
  return apiFetch<AccountListResult>(`/api/accounts${qs ? `?${qs}` : ""}`, {}, { timeoutMs: 10_000 });
}

export type BatchAccountAction =
  | "add_tags"
  | "remove_tags"
  | "add_to_groups"
  | "remove_from_groups"
  | "set_role"
  | "pause"
  | "resume";

export interface BatchAccountsInput {
  account_ids: string[];
  action: BatchAccountAction;
  tag_ids?: string[];
  group_ids?: string[];
  role?: AccountRole;
}

export interface BatchSkippedItem {
  account_id: string;
  reason: string;
}

export interface BatchAccountsResult {
  action: BatchAccountAction;
  requested: number;
  matched: number;
  affected: number;
  skipped: BatchSkippedItem[];
  cancelled_jobs: number;
  demoted_me_account_id: string | null;
}

export function batchAccounts(input: BatchAccountsInput): Promise<BatchAccountsResult> {
  return apiFetch<BatchAccountsResult>("/api/accounts/batch", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function buildAccountExportUrl(query: AccountListQuery): string {
  const qs = buildAccountQueryString(query, false);
  return `${API_BASE_URL}/api/accounts/export${qs ? `?${qs}` : ""}`;
}
