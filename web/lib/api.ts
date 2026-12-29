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
      ...(init.body && !(typeof FormData !== "undefined" && init.body instanceof FormData)
        ? { "Content-Type": "application/json" }
        : {}),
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
  status?: "resolved" | "resolving";
  account: AccountSummary | null;
  created: boolean;
  job_id: string | null;
  resolved_sec_uid: string | null;
  resolve_id?: string;
  message?: string;
}

export interface AccountResolveState {
  resolve_id: string;
  input?: string;
  platform: string;
  role: string;
  status: "pending" | "resolving" | "succeeded" | "failed";
  sec_uid: string | null;
  account: AccountSummary | null;
  created: boolean;
  job_id: string | null;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  finished_at: string | null;
}

export function addAccount(input: string, role?: string): Promise<AddAccountResult> {
  return apiFetch<AddAccountResult>("/api/accounts", {
    method: "POST",
    body: JSON.stringify(role ? { input, role } : { input }),
  });
}

export function getAccountResolve(resolveId: string): Promise<AccountResolveState> {
  return apiFetch<AccountResolveState>(
    `/api/accounts/resolves/${encodeURIComponent(resolveId)}`,
    {},
    { timeoutMs: 8_000 },
  );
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
  source?: string;
  created_at: string;
  size_tag: string | null;
  size_label: string | null;
  posts_30d: number;
  weekly_posts_30d: number;
  burst_sample_30d: number;
  burst_viral_30d: number;
  burst_rate_30d: number | null;
  burst_label: string | null;
  /** 爆款率指标状态：pending=作品尚未计算指标；insufficient=样本不足 5 条；ready=可读；no_works=近30天无作品 */
  metrics_state: "no_works" | "pending" | "insufficient" | "ready";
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

// --------------------------------------------------------------------------- 作品库（T3-F3 / F4 / F5）

export type WorkSort =
  | "publish_time"
  | "first_seen_at"
  | "created_at"
  | "digg"
  | "comment_count"
  | "collect_count"
  | "share_count"
  | "engagement"
  | "interaction_rate"
  | "viral_index"
  | "rising_score"
  | "duration_sec"
  | "play_count";

export type AnalysisMark = "none" | "pending" | "done" | "referenced";
export type MetricsState = "ready" | "insufficient" | "pending";

export interface WorkAuthor {
  id: string | null;
  nickname: string | null;
  avatar_url: string | null;
  followers: number | null;
  role: string | null;
}

export interface WorkListItem {
  id: string;
  platform: string;
  platform_work_id: string;
  work_type: string;
  title: string | null;
  description: string | null;
  hashtags: string[];
  duration_sec: number | null;
  publish_time: string | null;
  cover_url: string | null;
  share_url: string | null;
  music_title: string | null;
  music_author: string | null;
  digg: number | null;
  comment_count: number | null;
  collect_count: number | null;
  share_count: number | null;
  play_count: number | null;
  engagement: number | null;
  interaction_rate: number | null;
  viral_index: number | null;
  rising_score: number | null;
  is_viral: boolean;
  is_rising: boolean;
  is_low_fan_viral: boolean;
  metric_version: number;
  metrics_computed_at: string | null;
  metrics_state: MetricsState;
  analysis_status: string;
  transcript_status: string;
  analysis_mark: AnalysisMark;
  is_favorited: boolean;
  source: string;
  detail_synced_at: string | null;
  first_seen_at: string;
  last_synced_at: string | null;
  has_inspiration: boolean;
  inspiration_id: string | null;
  author: WorkAuthor;
}

export interface WorkListResult {
  items: WorkListItem[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
  sort: WorkSort;
  order: "asc" | "desc";
}

export interface WorkListQuery {
  account?: string;
  group?: string;
  group_match?: "any" | "all";
  tag?: string;
  tag_match?: "any" | "all";
  q?: string;
  publish_from?: string;
  publish_to?: string;
  duration_min?: number;
  duration_max?: number;
  engagement_min?: number;
  engagement_max?: number;
  viral_min?: number;
  viral_max?: number;
  rising_min?: number;
  rising_max?: number;
  is_viral?: boolean;
  is_rising?: boolean;
  is_low_fan_viral?: boolean;
  analysis_status?: string;
  analysis_mark?: string;
  favorite?: boolean;
  has_inspiration?: boolean;
  work_type?: string;
  sort?: WorkSort;
  order?: "asc" | "desc";
  page?: number;
  page_size?: number;
}

function buildWorkQueryString(query: WorkListQuery): string {
  const params = new URLSearchParams();
  const entries: [string, string | number | boolean | undefined][] = [
    ["account", query.account],
    ["group", query.group],
    ["group_match", query.group ? query.group_match : undefined],
    ["tag", query.tag],
    ["tag_match", query.tag ? query.tag_match : undefined],
    ["q", query.q?.trim() || undefined],
    ["publish_from", query.publish_from],
    ["publish_to", query.publish_to],
    ["duration_min", query.duration_min],
    ["duration_max", query.duration_max],
    ["engagement_min", query.engagement_min],
    ["engagement_max", query.engagement_max],
    ["viral_min", query.viral_min],
    ["viral_max", query.viral_max],
    ["rising_min", query.rising_min],
    ["rising_max", query.rising_max],
    ["is_viral", query.is_viral === undefined ? undefined : query.is_viral],
    ["is_rising", query.is_rising === undefined ? undefined : query.is_rising],
    ["is_low_fan_viral", query.is_low_fan_viral === undefined ? undefined : query.is_low_fan_viral],
    ["analysis_status", query.analysis_status],
    ["analysis_mark", query.analysis_mark],
    ["favorite", query.favorite === undefined ? undefined : query.favorite],
    ["has_inspiration", query.has_inspiration === undefined ? undefined : query.has_inspiration],
    ["work_type", query.work_type],
    ["sort", query.sort],
    ["order", query.order],
    ["page", query.page],
    ["page_size", query.page_size],
  ];
  for (const [key, value] of entries) {
    if (value !== undefined && value !== null && value !== "") {
      params.set(key, String(value));
    }
  }
  return params.toString();
}

export function listWorks(query: WorkListQuery): Promise<WorkListResult> {
  const qs = buildWorkQueryString(query);
  return apiFetch<WorkListResult>(`/api/works${qs ? `?${qs}` : ""}`, {}, { timeoutMs: 15_000 });
}

export interface WorkFilterAccountOption {
  id: string;
  nickname: string;
  avatar_url: string | null;
  followers: number | null;
  work_count: number;
}

export interface WorkFilterGroupOption {
  id: string;
  name: string;
  kind: string;
  account_count: number;
}

export interface WorkFilterTagOption {
  id: string;
  name: string;
  kind: string;
  category: string | null;
  color: string | null;
  account_count: number;
}

export interface WorkFilterOptions {
  accounts: WorkFilterAccountOption[];
  groups: WorkFilterGroupOption[];
  tags: WorkFilterTagOption[];
}

export function getWorkFilterOptions(query: {
  group?: string;
  group_match?: "any" | "all";
  tag?: string;
  tag_match?: "any" | "all";
} = {}): Promise<WorkFilterOptions> {
  const params = new URLSearchParams();
  if (query.group) {
    params.set("group", query.group);
    if (query.group_match) params.set("group_match", query.group_match);
  }
  if (query.tag) {
    params.set("tag", query.tag);
    if (query.tag_match) params.set("tag_match", query.tag_match);
  }
  const qs = params.toString();
  return apiFetch<WorkFilterOptions>(`/api/works/filters${qs ? `?${qs}` : ""}`, {}, { timeoutMs: 10_000 });
}

export interface WorkSnapshot {
  captured_at: string;
  digg: number | null;
  comment_count: number | null;
  collect_count: number | null;
  share_count: number | null;
  play_count: number | null;
  delta_digg: number | null;
}

export interface WorkDetailEntries {
  transcript: { available: boolean };
  analysis: {
    available: boolean;
    status: string | null;
    edited_by_user: boolean;
    model: string | null;
    prompt_version: string | null;
    updated_at: string | null;
  };
  comments: { collected: number; top_level: number };
  inspiration: { id: string; insight_type: string; status: string; created_at: string } | null;
}

export interface WorkDetail extends WorkListItem {
  snapshots: WorkSnapshot[];
  entries: WorkDetailEntries;
}

export function getWork(id: string): Promise<WorkDetail> {
  return apiFetch<WorkDetail>(`/api/works/${encodeURIComponent(id)}`, {}, { timeoutMs: 15_000 });
}

export function getWorkSnapshots(id: string): Promise<{ work_id: string; items: WorkSnapshot[]; total: number }> {
  return apiFetch(`/api/works/${encodeURIComponent(id)}/snapshots`, {}, { timeoutMs: 10_000 });
}

export interface WorkMarksPatch {
  is_favorited?: boolean;
  analysis_mark?: AnalysisMark;
}

export interface WorkMarksResult {
  work_id: string;
  is_favorited: boolean;
  analysis_mark: AnalysisMark;
  analysis_status: string;
}

export function updateWorkMarks(id: string, patch: WorkMarksPatch): Promise<WorkMarksResult> {
  return apiFetch<WorkMarksResult>(`/api/works/${encodeURIComponent(id)}/marks`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
}

export interface WorkInspirationInput {
  insight_type?: "topic" | "hook" | "structure" | "golden_line" | "demand" | "counter_example" | "other";
  excerpt?: string;
  my_judgment?: string;
  tags?: string[];
}

export interface InspirationCard {
  id: string;
  source_type: string;
  source_id: string | null;
  source_url: string | null;
  excerpt: string | null;
  insight_type: string;
  my_judgment: string | null;
  track_id: string | null;
  tags: string[];
  status: string;
  created_at: string;
  updated_at: string;
  created: boolean;
  duplicate: boolean;
  work_marks?: { is_favorited: boolean; analysis_mark: AnalysisMark };
}

export function createWorkInspiration(id: string, input: WorkInspirationInput = {}): Promise<InspirationCard> {
  return apiFetch<InspirationCard>(`/api/works/${encodeURIComponent(id)}/inspiration`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export interface MetricDefinitions {
  metric_version: number;
  thresholds: {
    pool_window_days: number;
    min_pool_sample: number;
    viral_threshold: number;
    low_fan_viral_threshold: number;
    low_fan_followers: number;
    rising_threshold: number;
    rising_window_hours: number;
    ir_follower_floor: number;
  };
  definitions: { key: string; name: string; formula: string }[];
  benchmark_pool?: {
    name: string;
    pool: string;
    metrics: string[];
    percentile: string;
    min_sample: number;
    window_days: number;
    ir_follower_floor: number;
    note: string;
  };
  my_work_review?: {
    baseline: string;
    thresholds: Record<string, string>;
    stages: string[];
  };
}

export function getMetricDefinitions(): Promise<MetricDefinitions> {
  return apiFetch<MetricDefinitions>("/api/metrics/definitions", {}, { timeoutMs: 10_000 });
}

export function recomputeWorkMetrics(id: string): Promise<Record<string, unknown>> {
  return apiFetch(`/api/works/${encodeURIComponent(id)}/metrics/recompute`, { method: "POST" });
}

// --------------------------------------------------------------------------- 趋势雷达：平台热榜（T4-F1）

export interface HotBoardSlot {
  snapshot_at: string;
  filled: boolean;
  count: number;
  /** 该批次命中订阅词/赛道关键词的条目数（T4-F4） */
  matched: number;
}

export interface HotBoardTypeOption {
  value: string;
  label: string;
}

export interface HotBoardOverview {
  board_type: string;
  label: string;
  date: string;
  timezone: string;
  interval_minutes: number;
  expected_slots: number;
  filled_slots: number;
  /** 当日各已采批次命中关键词的条目总数（T4-F4） */
  matched_count: number;
  missing_slots: string[];
  latest_snapshot_at: string | null;
  latest_in_day: string | null;
  slots: HotBoardSlot[];
  board_types: HotBoardTypeOption[];
}

export interface HotBoardItem {
  id: number;
  rank: number;
  title: string;
  heat: number | null;
  category: string | null;
  item_url: string | null;
  matched_keyword: string | null;
  content_count: number | null;
  cover_url: string | null;
}

export interface HotBoardItems {
  board_type: string;
  snapshot_at: string;
  total: number;
  items: HotBoardItem[];
}

export function getHotBoards(params: { board_type?: string; date?: string } = {}): Promise<HotBoardOverview> {
  const qs = new URLSearchParams();
  if (params.board_type) qs.set("board_type", params.board_type);
  if (params.date) qs.set("date", params.date);
  const suffix = qs.toString();
  return apiFetch<HotBoardOverview>(`/api/hot-boards${suffix ? `?${suffix}` : ""}`, {}, { timeoutMs: 12_000 });
}

export function getHotBoardItems(params: { board_type?: string; snapshot_at: string }): Promise<HotBoardItems> {
  const qs = new URLSearchParams();
  if (params.board_type) qs.set("board_type", params.board_type);
  qs.set("snapshot_at", params.snapshot_at);
  return apiFetch<HotBoardItems>(`/api/hot-boards/items?${qs.toString()}`, {}, { timeoutMs: 12_000 });
}

export function backfillHotBoards(input: { board_type?: string; date?: string } = {}): Promise<{
  job_id: string | null;
  created: boolean;
  dedupe_key: string;
}> {
  return apiFetch("/api/hot-boards/backfill", { method: "POST", body: JSON.stringify(input) });
}

// --------------------------------------------------------------------------- 自建同赛道榜单（T4-F2）

export type TrendBoardType = "rising" | "low_fan_viral" | "high_interaction" | "top_comments";

export interface TrendBoardMeta {
  type: TrendBoardType;
  title: string;
  short: string;
  description: string;
  criteria: string;
}

export interface TrendBoardOptions {
  boards: TrendBoardMeta[];
  tracks: { id: string; name: string }[];
  groups: { id: string; name: string; kind: string }[];
}

export interface TrendWorkTag {
  id: string;
  name: string;
  kind: string;
  category: string | null;
  color: string | null;
}

export interface TrendWorkCard {
  id: string;
  platform: string;
  platform_work_id: string;
  work_type: string;
  title: string | null;
  description: string | null;
  hashtags: string[];
  duration_sec: number | null;
  publish_time: string | null;
  cover_url: string | null;
  share_url: string | null;
  digg: number;
  comment_count: number;
  collect_count: number;
  share_count: number;
  play_count: number | null;
  engagement: number | null;
  interaction_rate: number | null;
  viral_index: number | null;
  rising_score: number | null;
  is_viral: boolean;
  is_rising: boolean;
  is_low_fan_viral: boolean;
  analysis_status: string;
  analysis_mark: AnalysisMark;
  is_favorited: boolean;
  first_seen_at: string;
  last_synced_at: string | null;
  has_inspiration: boolean;
  inspiration_id: string | null;
  author: WorkAuthor;
  tags: TrendWorkTag[];
}

export interface TrendComment {
  id: string;
  platform_comment_id: string;
  content: string;
  digg_count: number;
  reply_count: number;
  author_name: string | null;
  publish_time: string | null;
  ratio_to_work_digg: number | null;
}

export interface TrendBoardItem {
  rank: number;
  kind: "work" | "comment";
  work: TrendWorkCard;
  comment: TrendComment | null;
}

export interface TrendBoardResult {
  board: TrendBoardType;
  title: string;
  description: string;
  criteria: string;
  generated_at: string;
  total: number;
  limit: number;
  filters: { track: string | null; group: string | null };
  items: TrendBoardItem[];
}

export function getTrendBoardOptions(): Promise<TrendBoardOptions> {
  return apiFetch<TrendBoardOptions>("/api/trend-boards/options", {}, { timeoutMs: 10_000 });
}

export function getTrendBoard(
  board: TrendBoardType,
  params: { track?: string; group?: string; limit?: number } = {},
): Promise<TrendBoardResult> {
  const qs = new URLSearchParams();
  if (params.track) qs.set("track", params.track);
  if (params.group) qs.set("group", params.group);
  if (params.limit) qs.set("limit", String(params.limit));
  const suffix = qs.toString();
  return apiFetch<TrendBoardResult>(`/api/trend-boards/${encodeURIComponent(board)}${suffix ? `?${suffix}` : ""}`, {}, { timeoutMs: 12_000 });
}

// --------------------------------------------------------------------------- 赛道热词周报（T4-F3）

export type HotWordSource = "title" | "hashtag" | "desc" | "mixed";

export interface HotWordSampleWork {
  id: string;
  title: string | null;
  cover_url: string | null;
  publish_time: string | null;
  digg: number;
  engagement: number | null;
  viral_index: number | null;
  is_viral: boolean;
  author_nickname: string | null;
}

export interface HotWordItem {
  rank: number;
  word: string;
  mentions: number;
  prev_mentions: number;
  growth: number | null;
  is_new: boolean;
  source: HotWordSource;
  /** 命中当前赛道关键词或订阅词时返回命中的关键词（T4-F4，查询时匹配） */
  matched_keyword: string | null;
  sample_work_ids: string[];
  sample_works: HotWordSampleWork[];
}

export interface HotWordsResult {
  track_id: string | null;
  track_name: string | null;
  stat_week: string;
  week_start: string;
  week_end: string;
  tracks: { id: string; name: string }[];
  available_weeks: string[];
  generated_at: string;
  total: number;
  items: HotWordItem[];
}

export function getHotWords(params: { track?: string; week?: string } = {}): Promise<HotWordsResult> {
  const qs = new URLSearchParams();
  if (params.track) qs.set("track", params.track);
  if (params.week) qs.set("week", params.week);
  const suffix = qs.toString();
  return apiFetch<HotWordsResult>(`/api/hot-words${suffix ? `?${suffix}` : ""}`, {}, { timeoutMs: 12_000 });
}

export function recomputeHotWords(input: { track_id?: string; week?: string } = {}): Promise<{
  job_id: string | null;
  created: boolean;
  stat_week: string;
  track_id: string | null;
  dedupe_key: string;
}> {
  return apiFetch("/api/hot-words/recompute", { method: "POST", body: JSON.stringify(input) }, { timeoutMs: 12_000 });
}

// --------------------------------------------------------------------------- 灵感卡统一创建（T3-F5 / T4-F3 / T4-F5 共用）

export interface InspirationCreateInput {
  source_type: "work" | "comment" | "hot_item" | "hot_word" | "manual";
  source_id?: string;
  source_url?: string;
  excerpt?: string;
  insight_type?: "topic" | "hook" | "structure" | "golden_line" | "demand" | "counter_example" | "other";
  my_judgment?: string;
  track_id?: string;
  tags?: string[];
}

export function createInspiration(input: InspirationCreateInput): Promise<InspirationCard> {
  return apiFetch<InspirationCard>("/api/inspirations", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

// --------------------------------------------------------------------------- 关键词与订阅词（T4-F4）

export interface KeywordSubscription {
  id: string;
  word: string;
  created_at: string;
}

export interface TrackKeywordItem {
  id: string;
  name: string;
  keywords: string[];
}

export interface KeywordsConfig {
  subscriptions: KeywordSubscription[];
  tracks: TrackKeywordItem[];
}

export interface KeywordHit {
  id: number;
  board_type: string;
  snapshot_at: string;
  rank: number;
  title: string;
  heat: number | null;
  item_url: string | null;
  matched_keyword: string;
}

export interface KeywordHitsResult {
  hours: number;
  limit: number;
  total: number;
  items: KeywordHit[];
}

export function getKeywordsConfig(): Promise<KeywordsConfig> {
  return apiFetch<KeywordsConfig>("/api/keywords", {}, { timeoutMs: 10_000 });
}

export function createKeywordSubscription(word: string): Promise<KeywordSubscription> {
  return apiFetch<KeywordSubscription>("/api/keywords/subscriptions", {
    method: "POST",
    body: JSON.stringify({ word }),
  });
}

export function updateKeywordSubscription(id: string, word: string): Promise<KeywordSubscription> {
  return apiFetch<KeywordSubscription>(`/api/keywords/subscriptions/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify({ word }),
  });
}

export function deleteKeywordSubscription(id: string): Promise<{ deleted: boolean; id: string }> {
  return apiFetch(`/api/keywords/subscriptions/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function updateTrackKeywords(
  trackId: string,
  keywords: string[],
): Promise<{ track_id: string; track_name: string; keywords: string[] }> {
  return apiFetch(`/api/keywords/tracks/${encodeURIComponent(trackId)}`, {
    method: "PUT",
    body: JSON.stringify({ keywords }),
  });
}

export function getKeywordHits(params: { hours?: number; limit?: number } = {}): Promise<KeywordHitsResult> {
  const qs = new URLSearchParams();
  if (params.hours) qs.set("hours", String(params.hours));
  if (params.limit) qs.set("limit", String(params.limit));
  const suffix = qs.toString();
  return apiFetch<KeywordHitsResult>(`/api/keywords/hits${suffix ? `?${suffix}` : ""}`, {}, { timeoutMs: 10_000 });
}

// --------------------------------------------------------------------------- 文案转写与爆款拆解（T5）

export type TranscriptStatus = "none" | "pending" | "running" | "done" | "failed";

export interface TranscriptPayload {
  transcript: string;
  language: string | null;
  model: string | null;
  duration_sec: number | null;
  media_fingerprint: string | null;
  created_at: string;
  updated_at: string;
}

export interface WorkTranscriptState {
  work_id: string;
  status: TranscriptStatus;
  error: string | null;
  transcript: TranscriptPayload | null;
}

export interface TranscriptTriggerResult {
  work_id: string;
  status: TranscriptStatus;
  cached: boolean;
  job_id: string | null;
  already_running: boolean;
  error?: string | null;
  transcript: TranscriptPayload | null;
}

export function getWorkTranscript(workId: string): Promise<WorkTranscriptState> {
  return apiFetch<WorkTranscriptState>(`/api/works/${encodeURIComponent(workId)}/transcript`, {}, { timeoutMs: 10_000 });
}

export function triggerWorkTranscript(workId: string, force = false): Promise<TranscriptTriggerResult> {
  const suffix = force ? "?force=true" : "";
  return apiFetch<TranscriptTriggerResult>(
    `/api/works/${encodeURIComponent(workId)}/transcript${suffix}`,
    { method: "POST" },
    { timeoutMs: 10_000 },
  );
}

export function updateWorkTranscript(workId: string, transcript: string): Promise<WorkTranscriptState> {
  return apiFetch<WorkTranscriptState>(`/api/works/${encodeURIComponent(workId)}/transcript`, {
    method: "PUT",
    body: JSON.stringify({ transcript }),
  });
}

export type AnalysisStatus = "none" | "pending" | "running" | "done" | "failed";

export interface BreakdownStructureItem {
  part: string;
  content: string;
}

export interface BreakdownReport {
  topic_type: string;
  audience: string;
  hook: string;
  structure: BreakdownStructureItem[];
  emotion: string;
  golden_lines: string[];
  playbook: string[];
  risks: string[];
}

export interface AnalysisRecord {
  status: "draft" | "final";
  report: BreakdownReport;
  ai_report_original: BreakdownReport | null;
  model: string | null;
  prompt_version: string | null;
  edited_by_user: boolean;
  created_at: string;
  updated_at: string;
}

export interface WorkAnalysisState {
  work_id: string;
  status: AnalysisStatus;
  error: string | null;
  analysis_mark: AnalysisMark;
  analysis: AnalysisRecord | null;
}

export interface AnalysisTaskResult {
  work_id: string;
  status: AnalysisStatus;
  job_id: string | null;
  already_running: boolean;
}

export type BreakdownPoint = "hook" | "structure" | "golden_line" | "risk";

export interface BreakdownInspirationInput {
  point: BreakdownPoint;
  index?: number;
  my_judgment?: string;
  tags?: string[];
}

export function getWorkAnalysis(workId: string): Promise<WorkAnalysisState> {
  return apiFetch<WorkAnalysisState>(`/api/works/${encodeURIComponent(workId)}/analysis`, {}, { timeoutMs: 10_000 });
}

export function generateWorkAnalysis(workId: string): Promise<AnalysisTaskResult> {
  return apiFetch<AnalysisTaskResult>(`/api/works/${encodeURIComponent(workId)}/analysis`, { method: "POST" }, { timeoutMs: 10_000 });
}

export function updateWorkAnalysis(workId: string, report: BreakdownReport): Promise<WorkAnalysisState> {
  return apiFetch<WorkAnalysisState>(`/api/works/${encodeURIComponent(workId)}/analysis`, {
    method: "PUT",
    body: JSON.stringify({ report }),
  });
}

export function regenerateWorkAnalysis(workId: string, confirm: boolean): Promise<AnalysisTaskResult> {
  return apiFetch<AnalysisTaskResult>(
    `/api/works/${encodeURIComponent(workId)}/analysis/regenerate`,
    { method: "POST", body: JSON.stringify({ confirm }) },
    { timeoutMs: 10_000 },
  );
}

export function createBreakdownInspiration(
  workId: string,
  input: BreakdownInspirationInput,
): Promise<InspirationCard> {
  return apiFetch<InspirationCard>(`/api/works/${encodeURIComponent(workId)}/analysis/inspiration`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}

// --------------------------------------------------------------------------- 采集任务中心（T1-F6）

export type JobStatus = "queued" | "running" | "succeeded" | "failed" | "dead";

export interface JobItem {
  id: string;
  job_type: string;
  job_type_label: string;
  target_type: "account" | "work" | "hot_board" | "all";
  target_id: string;
  target_label: string | null;
  dedupe_key: string | null;
  priority: number;
  status: JobStatus;
  attempts: number;
  max_attempts: number;
  scheduled_for: string | null;
  started_at: string | null;
  finished_at: string | null;
  last_error: string | null;
  payload: Record<string, unknown>;
  adapter: string | null;
  created_at: string;
  updated_at: string;
  triggerable: boolean;
}

export interface JobSummary {
  queued: number;
  running: number;
  succeeded: number;
  failed: number;
  dead: number;
}

export interface JobListResult {
  items: JobItem[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
  summary: JobSummary;
  generated_at: string;
}

export interface JobAttempt {
  id: number;
  attempt_no: number;
  adapter: string | null;
  ok: boolean;
  http_status: number | null;
  error: string | null;
  duration_ms: number | null;
  items_count: number | null;
  request_info: Record<string, unknown>;
  created_at: string;
}

export interface JobAttemptsResult {
  job_id: string;
  items: JobAttempt[];
  total: number;
}

export interface ManualTriggerMeta {
  job_type: string;
  target_type: "account" | "work" | "hot_board" | "all";
  note: string;
}

export interface JobsMeta {
  job_type_labels: Record<string, string>;
  manual_triggers: ManualTriggerMeta[];
  statuses: JobStatus[];
  target_types: string[];
  defaults: { page_size: number; max_page_size: number; manual_priority: Record<string, number> };
}

export interface JobListQuery {
  status?: JobStatus | "";
  job_type?: string;
  target_type?: string;
  target_id?: string;
  page?: number;
  page_size?: number;
}

export function listJobs(query: JobListQuery = {}): Promise<JobListResult> {
  const params = new URLSearchParams();
  if (query.status) params.set("status", query.status);
  if (query.job_type) params.set("job_type", query.job_type);
  if (query.target_type) params.set("target_type", query.target_type);
  if (query.target_id) params.set("target_id", query.target_id);
  if (query.page) params.set("page", String(query.page));
  if (query.page_size) params.set("page_size", String(query.page_size));
  const qs = params.toString();
  return apiFetch<JobListResult>(`/api/jobs${qs ? `?${qs}` : ""}`, {}, { timeoutMs: 10_000 });
}

export function getJobsMeta(): Promise<JobsMeta> {
  return apiFetch<JobsMeta>("/api/jobs/meta", {}, { timeoutMs: 10_000 });
}

export function getJobAttempts(jobId: string): Promise<JobAttemptsResult> {
  return apiFetch<JobAttemptsResult>(`/api/jobs/${encodeURIComponent(jobId)}/attempts`, {}, { timeoutMs: 10_000 });
}

export interface JobCreateInput {
  job_type: string;
  target_id?: string;
  payload?: Record<string, unknown>;
}

export interface JobCreateResult {
  job_id: string | null;
  created: boolean;
  already_running: boolean;
  job_type: string;
  dedupe_key?: string;
}

export function createJob(input: JobCreateInput): Promise<JobCreateResult> {
  return apiFetch<JobCreateResult>("/api/jobs", { method: "POST", body: JSON.stringify(input) }, { timeoutMs: 10_000 });
}

export interface JobRetryResult {
  job_id: string;
  retried_from: string;
  status: string;
  dedupe_key: string | null;
  job_type: string;
}

export function retryJob(jobId: string): Promise<JobRetryResult> {
  return apiFetch<JobRetryResult>(`/api/jobs/${encodeURIComponent(jobId)}/retry`, { method: "POST" }, { timeoutMs: 10_000 });
}

export function cancelJob(jobId: string): Promise<{ job_id: string; status: string; cancelled: boolean; last_error: string }> {
  return apiFetch(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" }, { timeoutMs: 10_000 });
}

// --------------------------------------------------------------------------- 手动与 CSV/Excel 导入通道（T1-F5）

export interface ImportTemplateColumn {
  name: string;
  required: boolean;
  description: string;
  example: string;
}

export interface ImportTemplate {
  kind: "accounts" | "works" | "comments";
  label: string;
  description: string;
  filename: string;
  columns: ImportTemplateColumn[];
  notes: string[];
}

export interface ImportTemplatesResult {
  templates: ImportTemplate[];
  supported_formats: string[];
  max_rows: number;
  max_file_mb: number;
}

export interface ImportErrorDetail {
  row: number;
  field: string | null;
  message: string;
  value: string | null;
}

export interface ImportResult {
  kind: string;
  label: string;
  total_rows: number;
  created: number;
  updated: number;
  imported: number;
  source: string;
  imported_at: string;
  tracks_created?: string[];
}

export function getImportTemplates(): Promise<ImportTemplatesResult> {
  return apiFetch<ImportTemplatesResult>("/api/imports/templates", {}, { timeoutMs: 10_000 });
}

export function buildImportTemplateUrl(kind: string): string {
  return `${API_BASE_URL}/api/imports/templates/${encodeURIComponent(kind)}`;
}

export function importDataFile(kind: string, file: File): Promise<ImportResult> {
  const form = new FormData();
  form.append("file", file, file.name);
  return apiFetch<ImportResult>(
    `/api/imports/${encodeURIComponent(kind)}`,
    { method: "POST", body: form },
    { timeoutMs: 60_000 },
  );
}

// --------------------------------------------------------------------------- 灵感与选题（T7）

export type InspirationStatus = "new" | "evaluated" | "adopted" | "dropped";
export type InspirationInsightType = "topic" | "hook" | "structure" | "golden_line" | "demand" | "counter_example" | "other";
export type InspirationSourceType = "work" | "comment" | "hot_item" | "hot_word" | "manual";

export interface InspirationSourceResolved {
  type: string;
  label: string;
  title: string;
  href: string;
  external: boolean;
}

export interface InspirationRecord {
  id: string;
  source_type: InspirationSourceType;
  source_id: string | null;
  source_url: string | null;
  excerpt: string | null;
  insight_type: InspirationInsightType;
  my_judgment: string | null;
  track_id: string | null;
  tags: string[];
  status: InspirationStatus;
  created_at: string;
  updated_at: string;
  source_resolved: InspirationSourceResolved | null;
  topics?: { id: string; title: string | null; status: string }[];
}

export interface InspirationListResult {
  items: InspirationRecord[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}

export interface InspirationListQuery {
  status?: InspirationStatus | "";
  insight_type?: string;
  source_type?: string;
  tag?: string;
  q?: string;
  page?: number;
  page_size?: number;
}

export function listInspirations(query: InspirationListQuery = {}): Promise<InspirationListResult> {
  const params = new URLSearchParams();
  if (query.status) params.set("status", query.status);
  if (query.insight_type) params.set("insight_type", query.insight_type);
  if (query.source_type) params.set("source_type", query.source_type);
  if (query.tag) params.set("tag", query.tag);
  if (query.q) params.set("q", query.q);
  if (query.page) params.set("page", String(query.page));
  if (query.page_size) params.set("page_size", String(query.page_size));
  const qs = params.toString();
  return apiFetch<InspirationListResult>(`/api/inspirations${qs ? `?${qs}` : ""}`, {}, { timeoutMs: 10_000 });
}

export function getInspiration(id: string): Promise<InspirationRecord> {
  return apiFetch<InspirationRecord>(`/api/inspirations/${encodeURIComponent(id)}`, {}, { timeoutMs: 10_000 });
}

export interface InspirationPatch {
  excerpt?: string | null;
  insight_type?: InspirationInsightType;
  my_judgment?: string | null;
  tags?: string[];
  track_id?: string | null;
  status?: InspirationStatus;
}

export function updateInspiration(id: string, patch: InspirationPatch): Promise<InspirationRecord> {
  return apiFetch<InspirationRecord>(`/api/inspirations/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
}

export interface InspirationBatchDeleteResult {
  requested: number;
  deleted: number;
  deleted_ids: string[];
  skipped: { id: string; status: string }[];
  not_found: string[];
}

export function batchDeleteInspirations(ids: string[]): Promise<InspirationBatchDeleteResult> {
  return apiFetch<InspirationBatchDeleteResult>("/api/inspirations/batch-delete", {
    method: "POST",
    body: JSON.stringify({ ids }),
  });
}

export type TopicStatus = "backlog" | "planned" | "scripting" | "published" | "reviewed" | "dropped";

export interface TopicItem {
  id: string;
  title_candidates: string[];
  angle: string | null;
  audience: string | null;
  expected_highlight: string | null;
  reference_work_ids: string[];
  status: TopicStatus;
  status_label: string;
  planned_date: string | null;
  published_at: string | null;
  my_work_id: string | null;
  track_id: string | null;
  created_at: string;
  updated_at: string;
  allowed_transitions: TopicStatus[];
  allowed_transitions_labels: string[];
  inspiration_count?: number;
  my_work_count?: number;
}

export interface TopicReferenceWork {
  id: string;
  title: string;
  platform_work_id: string;
  href: string;
}

export interface TopicMyWork {
  id: string;
  title: string | null;
  platform_work_id: string | null;
  publish_time: string | null;
  play_count: number | null;
  digg_count: number | null;
}

export interface TopicActivity {
  id: number;
  action: string;
  detail: Record<string, unknown>;
  created_at: string;
}

export interface TopicDetail extends TopicItem {
  inspirations: InspirationRecord[];
  reference_works: TopicReferenceWork[];
  my_works: TopicMyWork[];
  my_works_warning: string | null;
  activities: TopicActivity[];
}

export interface TopicBoardColumn {
  status: TopicStatus;
  label: string;
  terminal: boolean;
  items: TopicItem[];
  count: number;
}

export interface TopicBoardResult {
  columns: TopicBoardColumn[];
  transitions: Record<TopicStatus, TopicStatus[]>;
  generated_at: string;
}

export interface TopicCreateInput {
  title_candidates: string[];
  angle?: string;
  audience?: string;
  expected_highlight?: string;
  inspiration_ids?: string[];
  reference_work_ids?: string[];
}

export interface TopicPatch {
  title_candidates?: string[];
  angle?: string | null;
  audience?: string | null;
  expected_highlight?: string | null;
  planned_date?: string | null;
  my_work_ids?: string[];
  inspiration_ids?: string[];
}

export function createTopic(input: TopicCreateInput): Promise<TopicDetail> {
  return apiFetch<TopicDetail>("/api/topics", { method: "POST", body: JSON.stringify(input) });
}

export function getTopicBoard(): Promise<TopicBoardResult> {
  return apiFetch<TopicBoardResult>("/api/topics/board", {}, { timeoutMs: 10_000 });
}

export function getTopic(id: string): Promise<TopicDetail> {
  return apiFetch<TopicDetail>(`/api/topics/${encodeURIComponent(id)}`, {}, { timeoutMs: 10_000 });
}

export function updateTopic(id: string, patch: TopicPatch): Promise<TopicDetail> {
  return apiFetch<TopicDetail>(`/api/topics/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(patch) });
}

export interface TopicTransitionResult {
  topic: TopicDetail;
  warning: string | null;
}

export function transitionTopic(
  id: string,
  toStatus: TopicStatus,
  options: { my_work_id?: string; my_work_ids?: string[]; published_at?: string } = {},
): Promise<TopicTransitionResult> {
  return apiFetch<TopicTransitionResult>(`/api/topics/${encodeURIComponent(id)}/transition`, {
    method: "POST",
    body: JSON.stringify({ to_status: toStatus, ...options }),
  });
}

export interface MyWorkOption {
  id: string;
  account_id: string;
  account_nickname: string | null;
  title: string | null;
  platform_work_id: string | null;
  publish_time: string | null;
  play_count: number | null;
  digg_count: number | null;
  source: string;
}

export function listMyWorkOptions(): Promise<{ items: MyWorkOption[]; total: number }> {
  return apiFetch("/api/my-works", {}, { timeoutMs: 10_000 });
}

// --------------------------------------------------------------------------- 内容日历（P1-F6）

export interface TopicCalendarItem {
  id: string;
  title: string;
  status: TopicStatus;
  status_label: string;
  angle: string | null;
  planned_date: string | null;
  published_at: string | null;
  my_work_id: string | null;
  my_work_title: string | null;
  published_date?: string;
}

export interface TopicCalendarDay {
  date: string;
  weekday: number;
  weekday_label: string;
  scheduled: TopicCalendarItem[];
  published: TopicCalendarItem[];
}

export interface TopicCalendarResult {
  range: { start: string; end: string };
  days: TopicCalendarDay[];
  totals: {
    days: number;
    scheduled: number;
    published: number;
    by_status: Record<string, number>;
  };
}

export function getTopicCalendar(start?: string, end?: string): Promise<TopicCalendarResult> {
  const params = new URLSearchParams();
  if (start) params.set("start", start);
  if (end) params.set("end", end);
  const query = params.toString();
  return apiFetch<TopicCalendarResult>(`/api/topics/calendar${query ? `?${query}` : ""}`, {}, { timeoutMs: 10_000 });
}

// --------------------------------------------------------------------------- 赛道需求聚合（P1-F3）

export interface DemandClusterWork {
  work_id: string;
  title: string;
  platform_work_id: string | null;
  mention_count: number;
}

export interface DemandSampleComment {
  comment_id: string;
  content: string | null;
  digg_count: number;
}

export interface DemandWeeklyPoint {
  week_start: string;
  mentions: number;
}

export interface DemandCluster {
  label: string;
  demand_type: string;
  demand_type_label: string;
  mention_count: number;
  work_count: number;
  works: DemandClusterWork[];
  sample_comment_ids: string[];
  sample_comments: DemandSampleComment[];
  weekly_trend: DemandWeeklyPoint[];
}

export interface DemandAggregateResult {
  clusters: DemandCluster[];
  totals: { demands: number; works: number; clusters: number; days: number };
  generated_at: string;
  filters: { track_id: string | null; days: number; limit: number; min_mentions: number };
}

export interface DemandTrendWeek {
  week_start: string;
  total: number;
  by_type: Record<string, number>;
}

export interface DemandTrendResult {
  weeks: DemandTrendWeek[];
  filters: { track_id: string | null; weeks: number };
  generated_at: string;
}

export function getDemandAggregate(
  params: { track_id?: string; days?: number; limit?: number } = {},
): Promise<DemandAggregateResult> {
  const query = new URLSearchParams();
  if (params.track_id) query.set("track_id", params.track_id);
  if (params.days) query.set("days", String(params.days));
  if (params.limit) query.set("limit", String(params.limit));
  const suffix = query.toString();
  return apiFetch<DemandAggregateResult>(`/api/demands/aggregate${suffix ? `?${suffix}` : ""}`, {}, { timeoutMs: 10_000 });
}

export function getDemandTrend(params: { track_id?: string; weeks?: number } = {}): Promise<DemandTrendResult> {
  const query = new URLSearchParams();
  if (params.track_id) query.set("track_id", params.track_id);
  if (params.weeks) query.set("weeks", String(params.weeks));
  const suffix = query.toString();
  return apiFetch<DemandTrendResult>(`/api/demands/trend${suffix ? `?${suffix}` : ""}`, {}, { timeoutMs: 10_000 });
}

export function demandClusterToInspiration(input: {
  comment_id?: string;
  demand_text?: string;
  track_id?: string;
}): Promise<{ inspiration: InspirationRecord; created: boolean }> {
  return apiFetch("/api/demands/clusters/to-inspiration", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

// --------------------------------------------------------------------------- 评论区挖掘（T6）

export type CommentIntent = "demand" | "question" | "resonance" | "critique" | "meme" | "link_request" | "info" | "other";

export interface CommentRecord {
  id: string;
  platform_comment_id: string;
  parent_id: string | null;
  author_name: string | null;
  content: string;
  digg_count: number;
  reply_count: number;
  ip_location: string | null;
  publish_time: string | null;
  is_author_reply: boolean;
  intent_label: CommentIntent | null;
  intent_label_method: "rule" | "llm" | "manual";
  is_demand: boolean;
  is_top_comment: boolean;
  quote_mark: "golden_line" | "hook" | null;
  cluster_id: string | null;
  source: string;
  fetched_at: string | null;
  intent_label_label?: string | null;
  replies?: CommentRecord[];
  parent_preview?: { content: string; digg_count: number } | null;
}

export interface CommentListResult {
  work_id: string;
  view: "tree" | "replies";
  items: CommentRecord[];
  total: number;
  matched_total: number;
  page: number;
  page_size: number;
  pages: number;
}

export interface CommentSyncStatus {
  work_id: string;
  status: "none" | "pending" | "running" | "done" | "failed";
  error: string | null;
  collected_total: number;
  collected_main: number;
  collected_replies: number;
  collected_at: string | null;
  replies_gap: boolean;
  replies_sync_status: "none" | "pending" | "running" | "done" | "failed";
  replies_sync_error: string | null;
  replies_synced_at: string | null;
  cluster_status: "none" | "pending" | "running" | "done" | "failed";
  cluster_error: string | null;
  cluster_at: string | null;
}

export interface CommentListQuery {
  sort?: "digg_desc" | "time_desc" | "time_asc";
  q?: string;
  min_digg?: number | "";
  only_replies?: boolean;
  intent_label?: CommentIntent | "";
  cluster_id?: string;
  top_only?: boolean;
  page?: number;
  page_size?: number;
}

function commentQueryParams(query: CommentListQuery): URLSearchParams {
  const params = new URLSearchParams();
  if (query.sort) params.set("sort", query.sort);
  if (query.q?.trim()) params.set("q", query.q.trim());
  if (query.min_digg !== undefined && query.min_digg !== "") params.set("min_digg", String(query.min_digg));
  if (query.only_replies) params.set("only_replies", "true");
  if (query.intent_label) params.set("intent_label", query.intent_label);
  if (query.cluster_id) params.set("cluster_id", query.cluster_id);
  if (query.top_only) params.set("top_only", "true");
  if (query.page) params.set("page", String(query.page));
  if (query.page_size) params.set("page_size", String(query.page_size));
  return params;
}

export function getCommentStatus(workId: string): Promise<CommentSyncStatus> {
  return apiFetch<CommentSyncStatus>(`/api/works/${encodeURIComponent(workId)}/comments/status`, {}, { timeoutMs: 10_000 });
}

export function triggerCommentSync(workId: string): Promise<{ work_id: string; job_id: string | null; already_running: boolean; status: string }> {
  return apiFetch(`/api/works/${encodeURIComponent(workId)}/comments/sync`, { method: "POST" }, { timeoutMs: 10_000 });
}

export function triggerCommentRepliesSync(workId: string): Promise<{ work_id: string; job_id: string | null; already_running: boolean; status: string }> {
  return apiFetch(`/api/works/${encodeURIComponent(workId)}/comments/replies/sync`, { method: "POST" }, { timeoutMs: 10_000 });
}

export function triggerCommentCluster(workId: string): Promise<{ work_id: string; job_id: string | null; already_running: boolean; status: string }> {
  return apiFetch(`/api/works/${encodeURIComponent(workId)}/comments/cluster`, { method: "POST" }, { timeoutMs: 10_000 });
}

export function listWorkComments(workId: string, query: CommentListQuery = {}): Promise<CommentListResult> {
  const qs = commentQueryParams(query).toString();
  return apiFetch<CommentListResult>(`/api/works/${encodeURIComponent(workId)}/comments${qs ? `?${qs}` : ""}`, {}, { timeoutMs: 10_000 });
}

export function buildCommentExportUrl(workId: string, query: CommentListQuery & { format?: "csv" | "xlsx"; mask?: boolean } = {}): string {
  const params = commentQueryParams(query);
  params.set("format", query.format ?? "csv");
  if (query.mask) params.set("mask", "true");
  return `${API_BASE_URL}/api/works/${encodeURIComponent(workId)}/comments/export?${params.toString()}`;
}

export interface GlobalCommentRecord extends CommentRecord {
  work_id: string;
  work_title: string | null;
  work_platform_work_id: string;
  work_author: string | null;
}

export interface GlobalCommentSummary {
  total_comments: number;
  main_comments: number;
  reply_comments: number;
  works_with_comments: number;
  total_works: number;
  intent_distribution: { intent: CommentIntent; label: string; count: number; ratio: number }[];
}

export interface GlobalCommentListResult {
  view: "all";
  items: GlobalCommentRecord[];
  total: number;
  matched_total: number;
  page: number;
  page_size: number;
  pages: number;
  summary: GlobalCommentSummary;
}

export function listAllComments(query: CommentListQuery = {}): Promise<GlobalCommentListResult> {
  const qs = commentQueryParams(query).toString();
  return apiFetch<GlobalCommentListResult>(`/api/comments${qs ? `?${qs}` : ""}`, {}, { timeoutMs: 15_000 });
}

export function buildAllCommentsExportUrl(query: CommentListQuery & { format?: "csv" | "xlsx"; mask?: boolean } = {}): string {
  const params = commentQueryParams(query);
  params.set("format", query.format ?? "csv");
  if (query.mask) params.set("mask", "true");
  return `${API_BASE_URL}/api/comments/export?${params.toString()}`;
}

export function triggerAutoCollectComments(limit?: number): Promise<{ enqueued: string[]; used: number; quota: number; remaining: number }> {
  return apiFetch(`/api/comments/auto-collect`, {
    method: "POST",
    body: JSON.stringify(limit ? { limit } : {}),
  }, { timeoutMs: 15_000 });
}

export interface CommentClusterInfo {
  id: string;
  label: string;
  summary: string | null;
  intent: CommentIntent | null;
  intent_label: string | null;
  comment_count: number;
  ratio: number;
  sample_comment_ids: string[];
  samples: { id: string; platform_comment_id: string; content: string; digg_count: number; author_name: string | null; intent_label: string | null; intent_label_method: string; is_demand: boolean }[];
  representative: { id: string; platform_comment_id: string; content: string; digg_count: number } | null;
  model: string | null;
  label_source: "rule" | "llm";
  created_at: string;
}

export interface CommentDemand {
  id: string;
  demand_text: string;
  demand_type: string;
  demand_type_label: string;
  mention_count: number;
  representative_comment_id: string | null;
  representative_platform_comment_id: string | null;
  comment_ids: string[];
  sample_comments: { id: string; platform_comment_id: string; content: string; digg_count: number; author_name: string | null }[];
  generation_method: string;
  created_at: string;
}

export interface CommentTopItem {
  id: string;
  platform_comment_id: string;
  author_name: string | null;
  content: string;
  digg_count: number;
  reply_count: number;
  publish_time: string | null;
  quote_mark: "golden_line" | "hook" | null;
  intent_label: CommentIntent | null;
  intent_label_method: "rule" | "llm" | "manual";
}

export interface CommentInsights extends CommentSyncStatus {
  counts: { total: number; main: number; replies: number; effective_total: number; effective_main: number; high_like_threshold: number };
  metrics: {
    demand_density: number | null;
    demand_main_count: number;
    top_comment_count: number;
    top_comment_rate: number | null;
    top_ratio: number;
    label_methods: { rule: number; llm: number };
  };
  intent_distribution: { intent: CommentIntent; label: string; count: number; ratio: number }[];
  clusters: CommentClusterInfo[];
  top_comments: CommentTopItem[];
  demands: CommentDemand[];
  prompts: { cluster: string };
}

export function getCommentInsights(workId: string): Promise<CommentInsights> {
  return apiFetch<CommentInsights>(`/api/works/${encodeURIComponent(workId)}/comments/insights`, {}, { timeoutMs: 15_000 });
}

export interface CommentQARequest {
  question: string;
}

export interface CommentQACitation {
  index: number;
  tag: string;
  comment_id: string;
  platform_comment_id: string;
  content: string;
  digg_count: number;
  author_name: string | null;
  publish_time: string | null;
}

export interface CommentQAResult {
  work_id: string;
  question: string;
  prompt_version: string;
  context_count: number;
  answer: string;
  refused: boolean;
  citations: CommentQACitation[];
  usage: { model: string; prompt_tokens: number; completion_tokens: number; total_tokens: number } | null;
}

export function askCommentQA(workId: string, question: string): Promise<CommentQAResult> {
  return apiFetch<CommentQAResult>(
    `/api/works/${encodeURIComponent(workId)}/comment-qa`,
    { method: "POST", body: JSON.stringify({ question } satisfies CommentQARequest) },
    { timeoutMs: 90_000 },
  );
}

export function updateCommentQuoteMark(commentId: string, quoteMark: "golden_line" | "hook" | null): Promise<CommentRecord> {
  return apiFetch<CommentRecord>(`/api/comments/${encodeURIComponent(commentId)}`, {
    method: "PATCH",
    body: JSON.stringify({ quote_mark: quoteMark }),
  });
}

// --------------------------------------------------------------------------- 我的账号复盘（T8）

export type BaselineState = "above" | "on_track" | "below" | "unknown";
export type MyWorkStage = "2h" | "24h" | "72h" | "7d" | "manual" | "import";

export interface MyWorkBaseline {
  state: BaselineState;
  ratio: number | null;
  median_engagement: number | null;
  sample_size: number;
  required_sample: number;
  numerator: number | null;
  numerator_source: string | null;
  hint: string | null;
}

export interface MyWorkItem {
  id: string;
  account_id: string;
  work_id: string | null;
  platform_work_id: string | null;
  title: string | null;
  publish_time: string | null;
  duration_sec: number | null;
  play_count: number | null;
  digg_count: number | null;
  comment_count: number | null;
  collect_count: number | null;
  share_count: number | null;
  follower_gain: number | null;
  completion_rate: number | null;
  avg_watch_sec: number | null;
  bounce_2s_rate: number | null;
  source: "manual" | "import" | "collector" | "official_cli";
  attribution_tags: string[];
  baseline_state: BaselineState;
  baseline_ratio: number | null;
  baseline_state_label: string;
  engagement: number | null;
  created_at: string;
  updated_at: string;
}

export interface MyWorkSnapshot {
  id: number;
  captured_at: string;
  stage: MyWorkStage;
  stage_label: string;
  play_count: number | null;
  digg_count: number | null;
  comment_count: number | null;
  collect_count: number | null;
  share_count: number | null;
  follower_gain: number | null;
  completion_rate: number | null;
  engagement: number | null;
}

export interface MyWorkTimelineItem {
  stage: "2h" | "24h" | "72h" | "7d";
  stage_label: string;
  recorded: boolean;
  captured_at: string | null;
  engagement: number | null;
  ratio: number | null;
  state: BaselineState;
  state_label: string;
  metrics?: Record<string, number | null>;
}

export interface MyWorkDetail extends MyWorkItem {
  snapshots: MyWorkSnapshot[];
  timeline: MyWorkTimelineItem[];
  baseline: MyWorkBaseline;
}

export interface MyOverviewAccount {
  id: string;
  platform: string;
  platform_uid: string;
  nickname: string | null;
  avatar_url: string | null;
  douyin_id: string | null;
  bio: string | null;
  followers: number | null;
  following_count: number | null;
  total_likes: number | null;
  works_count: number | null;
  role: string;
  status: string;
  source: string;
  track_id: string | null;
  track_name: string | null;
  last_synced_at: string | null;
  is_active?: boolean;
}

export interface MeAccountSummary {
  id: string;
  platform: string;
  platform_uid: string;
  nickname: string | null;
  avatar_url: string | null;
  role: string;
  status: string;
  followers: number | null;
  track_id: string | null;
  track_name: string | null;
  last_synced_at: string | null;
  created_at: string;
  works_total: number;
  is_active: boolean;
}

export interface MyOverview {
  account: MyOverviewAccount | null;
  active_account_id?: string | null;
  accounts?: MeAccountSummary[];
  hint: string | null;
  attribution_presets: string[];
  reviews_summary?: ReviewSummary;
  generated_at: string;
  works: null | {
    total: number;
    total_play: number;
    total_digg: number;
    total_comment: number;
    total_collect: number;
    total_share: number;
    total_follower_gain: number;
    avg_completion_rate: number | null;
    avg_watch_sec: number | null;
    avg_bounce_2s_rate: number | null;
    latest_publish_time: string | null;
    earliest_publish_time: string | null;
    sources: Record<string, number>;
    baselines: Record<BaselineState, number>;
  };
}

export interface MyWorkBenchmarkMetric {
  value: number | null;
  percentile: number | null;
  median: number | null;
  above_median: boolean | null;
  sufficient: boolean;
}

export interface MyWorkBenchmark {
  work_id: string;
  my: {
    engagement: number | null;
    interaction_rate: number | null;
    followers: number;
    ir_follower_floor: number;
    play_count: number | null;
    digg_count: number | null;
    comment_count: number | null;
    collect_count: number | null;
    share_count: number | null;
  };
  pool: {
    name: string;
    scope: "track" | "platform";
    track_id: string | null;
    track_name: string | null;
    platform: string;
    window_days: number;
    since: string;
    until: string;
    min_sample: number;
    sample_size: number;
    sufficient: boolean;
    excluded_roles: string[];
    median_engagement: number | null;
    median_interaction_rate: number | null;
    insufficient_hint: string | null;
  };
  engagement: MyWorkBenchmarkMetric;
  interaction_rate: MyWorkBenchmarkMetric;
  definitions: Record<string, string>;
  generated_at: string;
}

export function getMyOverview(accountId?: string): Promise<MyOverview> {
  const qs = accountId ? `?account_id=${encodeURIComponent(accountId)}` : "";
  return apiFetch<MyOverview>(`/api/me/overview${qs}`, {}, { timeoutMs: 10_000 });
}

export function bindMeAccount(accountId: string): Promise<MyOverview> {
  return apiFetch<MyOverview>("/api/me/bind", { method: "POST", body: JSON.stringify({ account_id: accountId }) });
}

export function unbindMeAccount(accountId?: string): Promise<{
  unbound_account_id: string | null;
  works_preserved: number;
  active_account_id: string | null;
  message: string;
}> {
  if (accountId) {
    return apiFetch("/api/me/unbind", { method: "POST", body: JSON.stringify({ account_id: accountId }) });
  }
  return apiFetch("/api/me/unbind", { method: "POST" });
}

export function listMeAccounts(): Promise<{ items: MeAccountSummary[]; total: number; active_account_id: string | null }> {
  return apiFetch("/api/me/accounts", {}, { timeoutMs: 10_000 });
}

export function switchMeAccount(accountId: string): Promise<MyOverview> {
  return apiFetch<MyOverview>("/api/me/switch", { method: "POST", body: JSON.stringify({ account_id: accountId }) });
}

export interface MyWorkListQuery {
  attribution_tag?: string;
  baseline_state?: BaselineState | "";
  source?: string;
  q?: string;
  page?: number;
  page_size?: number;
}

export interface MyWorkListResult {
  items: MyWorkItem[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
  attribution_tags_used?: string[];
  hint?: string;
}

export function listMyWorks(query: MyWorkListQuery = {}): Promise<MyWorkListResult> {
  const params = new URLSearchParams();
  if (query.attribution_tag) params.set("attribution_tag", query.attribution_tag);
  if (query.baseline_state) params.set("baseline_state", query.baseline_state);
  if (query.source) params.set("source", query.source);
  if (query.q?.trim()) params.set("q", query.q.trim());
  if (query.page) params.set("page", String(query.page));
  if (query.page_size) params.set("page_size", String(query.page_size));
  const qs = params.toString();
  return apiFetch<MyWorkListResult>(`/api/me/works${qs ? `?${qs}` : ""}`, {}, { timeoutMs: 10_000 });
}

export function getMyWork(id: string): Promise<MyWorkDetail> {
  return apiFetch<MyWorkDetail>(`/api/me/works/${encodeURIComponent(id)}`, {}, { timeoutMs: 10_000 });
}

export interface MyWorkPayload {
  share_url?: string;
  platform_work_id?: string;
  title?: string;
  publish_time?: string | null;
  duration_sec?: number | string | null;
  play_count?: number | string | null;
  digg_count?: number | string | null;
  comment_count?: number | string | null;
  collect_count?: number | string | null;
  share_count?: number | string | null;
  follower_gain?: number | string | null;
  completion_rate?: number | string | null;
  avg_watch_sec?: number | string | null;
  bounce_2s_rate?: number | string | null;
  attribution_tags?: string[];
}

export function createMyWork(payload: MyWorkPayload): Promise<MyWorkDetail> {
  return apiFetch<MyWorkDetail>("/api/me/works", { method: "POST", body: JSON.stringify(payload) });
}

export function updateMyWork(id: string, payload: MyWorkPayload): Promise<MyWorkDetail> {
  return apiFetch<MyWorkDetail>(`/api/me/works/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(payload) });
}

export function deleteMyWork(id: string): Promise<{ deleted: boolean; id: string }> {
  return apiFetch(`/api/me/works/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export interface MyWorksImportResult {
  kind: string;
  total_rows: number;
  created: number;
  updated: number;
  imported: number;
  failed: number;
  source: string;
  imported_at: string;
}

export function buildMyWorksTemplateUrl(): string {
  return `${API_BASE_URL}/api/me/works/template`;
}

export function importMyWorks(file: File): Promise<MyWorksImportResult> {
  const form = new FormData();
  form.append("file", file, file.name);
  return apiFetch<MyWorksImportResult>("/api/me/works/import", { method: "POST", body: form }, { timeoutMs: 60_000 });
}

export interface MyWorkSnapshotInput {
  stage: MyWorkStage;
  captured_at?: string;
  play_count?: number | string;
  digg_count?: number | string;
  comment_count?: number | string;
  collect_count?: number | string;
  share_count?: number | string;
  follower_gain?: number | string;
  completion_rate?: number | string;
}

export function addMyWorkSnapshot(
  id: string,
  input: MyWorkSnapshotInput,
): Promise<{ snapshot: MyWorkSnapshot; baseline: MyWorkBaseline }> {
  return apiFetch(`/api/me/works/${encodeURIComponent(id)}/snapshots`, { method: "POST", body: JSON.stringify(input) });
}

export function recomputeMyBaseline(id: string): Promise<MyWorkBaseline & { work_id: string }> {
  return apiFetch(`/api/me/works/${encodeURIComponent(id)}/baseline/recompute`, { method: "POST" });
}

export function getMyWorkBenchmark(id: string): Promise<MyWorkBenchmark> {
  return apiFetch<MyWorkBenchmark>(`/api/me/works/${encodeURIComponent(id)}/benchmark`, {}, { timeoutMs: 10_000 });
}

// --------------------------------------------------------------------------- T+3/T+7 复盘计划（P1-F7）

export type ReviewSlotStatus = "pending" | "due" | "filled" | "missed";
export type ReviewSlotStage = "3d" | "7d";

export interface ReviewSummary {
  pending: number;
  due: number;
  filled: number;
  missed: number;
}

export interface ReviewSlotItem {
  id: number;
  my_work_id: string;
  my_work_title: string;
  publish_time: string | null;
  stage: ReviewSlotStage;
  stage_label: string;
  due_at: string;
  status: ReviewSlotStatus;
  status_label: string;
  engagement: number | null;
  baseline_median: number | null;
  baseline_sample_size: number | null;
  ratio: number | null;
  verdict: BaselineState | null;
  verdict_label: string | null;
  filled_at: string | null;
  filled_source: string | null;
  snapshot_id: number | null;
}

export interface ReviewListResult {
  account_id: string | null;
  items: ReviewSlotItem[];
  summary: ReviewSummary;
  generated_at: string;
}

export interface ReviewScanResult {
  ensured: number;
  marked_due: number;
  marked_missed: number;
  scanned_at: string;
  reviews_summary: ReviewSummary;
}

export function getMyReviews(query: { status?: ReviewSlotStatus | ""; stage?: ReviewSlotStage | "" } = {}): Promise<ReviewListResult> {
  const params = new URLSearchParams();
  if (query.status) params.set("status", query.status);
  if (query.stage) params.set("stage", query.stage);
  const qs = params.toString();
  return apiFetch<ReviewListResult>(`/api/me/reviews${qs ? `?${qs}` : ""}`, {}, { timeoutMs: 10_000 });
}

export function scanMyReviews(): Promise<ReviewScanResult> {
  return apiFetch<ReviewScanResult>("/api/me/reviews/scan", { method: "POST" }, { timeoutMs: 30_000 });
}

// --------------------------------------------------------------------------- 周报与推送（P1-F4）

export interface WeeklyReportHotWord {
  word: string;
  mentions: number;
  growth: number | null;
  is_new: boolean;
  track_id: string | null;
}

export interface WeeklyReportRisingWork {
  work_id: string;
  rank: number;
  title: string | null;
  platform: string;
  platform_work_id: string | null;
  account_nickname: string | null;
  digg: number | null;
  engagement: number | null;
  rising_score: number | null;
  viral_index: number | null;
}

export interface WeeklyReportDemand {
  label: string;
  demand_type: string;
  demand_type_label: string;
  mention_count: number;
  work_count: number;
}

export interface WeeklyReportPublishedTopic {
  id: string;
  title: string;
  published_at: string | null;
  my_work_title: string | null;
}

export interface WeeklyReportTopics {
  created_count: number;
  published_count: number;
  status_counts: Record<string, number>;
  published: WeeklyReportPublishedTopic[];
}

export interface WeeklyReportKeywordHit {
  keyword: string;
  hits: number;
}

export interface WeeklyReportPayload {
  hot_words: WeeklyReportHotWord[];
  rising_works: WeeklyReportRisingWork[];
  demands: WeeklyReportDemand[];
  topics: WeeklyReportTopics;
  keyword_hits: WeeklyReportKeywordHit[];
}

export interface WeeklyReportDelivery {
  at: string;
  channel: string;
  status: "sent" | "failed" | "skipped" | string;
  detail: string;
}

export interface WeeklyReport {
  id: string;
  week_start: string;
  week_end: string;
  status: "generated" | "pushed" | string;
  payload: WeeklyReportPayload;
  summary: string;
  deliveries: WeeklyReportDelivery[];
  created_at: string;
  updated_at: string;
  created?: boolean;
  last_delivery?: WeeklyReportDelivery | null;
}

export interface WeeklyReportListResult {
  items: WeeklyReport[];
  total: number;
}

export interface WeeklyReportPushResult {
  week_start: string;
  week_end: string;
  results: Array<{ channel: string; status: string; detail: string }>;
  deliveries: WeeklyReportDelivery[];
}

export function getWeeklyReports(limit = 52): Promise<WeeklyReportListResult> {
  return apiFetch<WeeklyReportListResult>(`/api/reports/weekly?limit=${limit}`, {}, { timeoutMs: 10_000 });
}

export function getWeeklyReport(weekStart: string): Promise<WeeklyReport> {
  return apiFetch<WeeklyReport>(`/api/reports/weekly/${encodeURIComponent(weekStart)}`, {}, { timeoutMs: 10_000 });
}

export function generateWeeklyReport(weekStart?: string): Promise<WeeklyReport> {
  return apiFetch<WeeklyReport>(
    "/api/reports/weekly/generate",
    { method: "POST", body: JSON.stringify(weekStart ? { week_start: weekStart } : {}) },
    { timeoutMs: 60_000 },
  );
}

export function pushWeeklyReport(weekStart: string, channels?: Array<"feishu" | "wecom">): Promise<WeeklyReportPushResult> {
  return apiFetch<WeeklyReportPushResult>(
    `/api/reports/weekly/${encodeURIComponent(weekStart)}/push`,
    { method: "POST", body: JSON.stringify(channels ? { channels } : {}) },
    { timeoutMs: 60_000 },
  );
}

// --------------------------------------------------------------------------- AI 脚本大纲（P1-F5）

export interface ScriptOutlineItem {
  part: string;
  content: string;
}

export interface TopicScriptDraft {
  hooks: string[];
  outline: ScriptOutlineItem[];
  script: string;
  title_variants: string[];
  shooting_notes: string[];
}

export interface TopicScript {
  topic_id: string;
  status: "none" | "draft" | "edited" | "final" | string;
  draft: TopicScriptDraft | null;
  ai_original: TopicScriptDraft | null;
  requirements: string | null;
  duration_sec: number | null;
  model: string | null;
  prompt_version: string | null;
  edited_by_user: boolean;
  generated_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export function getTopicScript(topicId: string): Promise<TopicScript> {
  return apiFetch<TopicScript>(`/api/topics/${encodeURIComponent(topicId)}/script`, {}, { timeoutMs: 10_000 });
}

export function generateTopicScript(
  topicId: string,
  payload: { requirements?: string; duration_sec?: number | null; confirm?: boolean } = {},
): Promise<TopicScript> {
  return apiFetch<TopicScript>(
    `/api/topics/${encodeURIComponent(topicId)}/script/generate`,
    { method: "POST", body: JSON.stringify(payload) },
    { timeoutMs: 90_000 },
  );
}

export function saveTopicScript(topicId: string, draft: TopicScriptDraft): Promise<TopicScript> {
  return apiFetch<TopicScript>(`/api/topics/${encodeURIComponent(topicId)}/script`, {
    method: "PUT",
    body: JSON.stringify({ draft }),
  });
}
