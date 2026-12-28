import { ApiError } from "./api";

/** 统一错误文案（业务错误带 code 与 request_id，便于排查）。 */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const suffix = error.requestId ? ` · request_id=${error.requestId}` : "";
    return `${error.message}（${error.code}）${suffix}`;
  }
  if (error instanceof Error) return error.message;
  return "请求失败，请检查 API 是否可用";
}

export function formatCount(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return value.toLocaleString("zh-CN");
}

/** 粉丝/互动量简写：≥1 亿 → 亿，≥1 万 → 万（保留 1 位小数）。 */
export function formatCompact(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  if (Math.abs(value) >= 100_000_000) return `${(value / 100_000_000).toFixed(1)}亿`;
  if (Math.abs(value) >= 10_000) return `${(value / 10_000).toFixed(1)}万`;
  return value.toLocaleString("zh-CN");
}

/** 短日期：MM-DD HH:mm（本地时区）。 */
export function formatTime(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

/** 完整日期时间：YYYY-MM-DD HH:mm。 */
export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

/** 0–1 比例 → 百分比字符串；缺失返回「—」。 */
export function formatRatioPercent(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined) return "—";
  return `${(value * 100).toFixed(digits)}%`;
}

/** 0–100 分制指数（BI / 起飞指数）；缺失返回「—」。 */
export function formatScore(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return value.toFixed(1);
}

/** 秒 → m:ss 或 h:mm:ss。 */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "—";
  const total = Math.max(0, Math.round(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  return `${m}:${String(s).padStart(2, "0")}`;
}

export const ANALYSIS_MARK_LABELS: Record<string, string> = {
  none: "未标记",
  pending: "待拆解",
  done: "已拆解",
  referenced: "已参考",
};

export const ANALYSIS_STATUS_LABELS: Record<string, string> = {
  none: "未拆解",
  pending: "排队中",
  running: "拆解中",
  done: "已拆解",
  failed: "拆解失败",
};

export const ROLE_LABELS: Record<string, string> = {
  me: "我的账号",
  benchmark: "对标",
  cross: "跨界参考",
  observe: "观察",
  dropped: "已弃用",
};
