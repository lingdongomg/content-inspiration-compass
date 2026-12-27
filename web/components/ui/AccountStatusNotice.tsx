import clsx from "clsx";

/**
 * 账号采集状态提示（T1-F4）：login_required / error / paused 的徽标与处理指引。
 * 真实数据来自 GET /api/accounts/{id}/collect-status；恢复采集走 POST /api/accounts/{id}/resume。
 */
const STATUS_META: Record<
  string,
  { label: string; badge: string; tone: string; fallbackHint: string }
> = {
  active: {
    label: "采集中",
    badge: "bg-emerald-50 text-emerald-700 ring-emerald-600/20",
    tone: "border-emerald-200 bg-emerald-50/60",
    fallbackHint: "账号状态正常，采集任务会按计划执行。",
  },
  login_required: {
    label: "需重新登录",
    badge: "bg-rose-50 text-rose-700 ring-rose-600/20",
    tone: "border-rose-200 bg-rose-50/70",
    fallbackHint:
      "登录态已失效或触发风控：请在采集器控制台重新导入登录态 Cookie，确认身份池可用后再恢复采集。",
  },
  paused: {
    label: "已暂停",
    badge: "bg-slate-100 text-slate-600 ring-slate-500/20",
    tone: "border-line bg-surface-2/70",
    fallbackHint: "采集已暂停：可在账号池中恢复采集。",
  },
  error: {
    label: "采集异常",
    badge: "bg-amber-50 text-amber-800 ring-amber-600/20",
    tone: "border-amber-200 bg-amber-50/70",
    fallbackHint: "采集异常：请检查采集任务中心与采集器状态。",
  },
};

export function AccountStatusNotice({
  status,
  hint,
  onResumeHref,
}: {
  status: string;
  hint?: string | null;
  onResumeHref?: string;
}) {
  const meta = STATUS_META[status] ?? {
    label: status || "未知状态",
    badge: "bg-slate-100 text-slate-600 ring-slate-500/20",
    tone: "border-line bg-surface-2/70",
    fallbackHint: "未知状态：请检查采集任务中心。",
  };

  return (
    <div className={clsx("rounded-xl border px-4 py-3", meta.tone)}>
      <div className="flex flex-wrap items-center gap-2">
        <span className={clsx("chip ring-1 ring-inset", meta.badge)}>{meta.label}</span>
        <span className="text-[13px] leading-6 text-ink-2">{hint || meta.fallbackHint}</span>
      </div>
      {status === "login_required" && onResumeHref ? (
        <p className="mt-2 text-xs text-ink-3">
          恢复入口：
          <a
            className="font-medium text-brand-strong underline-offset-2 hover:underline"
            href={onResumeHref}
          >
            已重新登录，恢复采集
          </a>
        </p>
      ) : null}
    </div>
  );
}
