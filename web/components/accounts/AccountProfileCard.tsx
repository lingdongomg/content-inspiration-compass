"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import clsx from "clsx";
import {
  ApiError,
  createJob,
  getProfileCard,
  type AccountSnapshotPoint,
  type FollowerTrend,
  type ProfileCard,
  type PublishHours,
} from "@/lib/api";

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const suffix = error.requestId ? ` · request_id=${error.requestId}` : "";
    return `${error.message}（${error.code}）${suffix}`;
  }
  if (error instanceof Error) return error.message;
  return "请求失败，请检查 API 是否可用";
}

function formatCount(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return value.toLocaleString("zh-CN");
}

function formatTime(value: string | null | undefined): string {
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

function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  // stat_date 为 YYYY-MM-DD（业务日），直接截取避免时区偏移
  return value.length >= 10 ? value.slice(5, 10) : value;
}

const ROLE_LABELS: Record<string, string> = {
  me: "我的账号",
  benchmark: "对标",
  cross: "跨界参考",
  observe: "观察",
  dropped: "已弃用",
};

const STATUS_LABELS: Record<string, string> = {
  active: "采集中",
  paused: "已暂停",
  login_required: "需重新登录",
  error: "采集异常",
};

const TREND_OPTIONS: (7 | 30 | 90)[] = [7, 30, 90];
const BRAND_RGB = "47, 91, 234";

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="meta-label">{label}</dt>
      <dd className="mt-1 text-[17px] font-semibold tabular-nums text-ink">{value}</dd>
    </div>
  );
}

function TrendChart({ trend }: { trend: FollowerTrend }) {
  const width = 680;
  const height = 220;
  const left = 58;
  const right = 16;
  const top = 16;
  const bottom = 30;
  const plotW = width - left - right;
  const plotH = height - top - bottom;

  const points = trend.points.filter(
    (point): point is AccountSnapshotPoint & { followers: number } => point.followers !== null,
  );

  if (trend.point_count === 0) {
    return (
      <div className="mt-3 rounded-lg border border-dashed border-line bg-surface-2/30 px-4 py-8 text-center text-[13px] text-ink-3">
        暂无快照数据；每日采集或快照任务执行后，这里会按真实记录绘制走势（缺失日期不补点）。
      </div>
    );
  }
  if (points.length === 0) {
    return (
      <div className="mt-3 rounded-lg border border-dashed border-line bg-surface-2/30 px-4 py-8 text-center text-[13px] text-ink-3">
        快照中暂无有效粉丝数。
      </div>
    );
  }

  const dayMs = (date: string) => new Date(`${date}T00:00:00Z`).getTime();
  const startMs = dayMs(trend.start_date);
  const endMs = dayMs(trend.end_date);
  const x = (date: string) => {
    if (endMs <= startMs) return left + plotW / 2;
    const ratio = (dayMs(date) - startMs) / (endMs - startMs);
    return left + ratio * plotW;
  };
  const rawValues = points.map((point) => point.followers);
  let minValue = Math.min(...rawValues);
  let maxValue = Math.max(...rawValues);
  if (minValue === maxValue) {
    const pad = Math.max(1, Math.abs(minValue) * 0.01);
    minValue -= pad;
    maxValue += pad;
  } else {
    const pad = (maxValue - minValue) * 0.08;
    minValue = Math.max(0, minValue - pad);
    maxValue += pad;
  }
  const y = (value: number) => top + plotH - ((value - minValue) / (maxValue - minValue)) * plotH;
  const coords = points.map((point) => ({ point, cx: x(point.stat_date), cy: y(point.followers) }));
  const polyline = coords.map((item) => `${item.cx.toFixed(1)},${item.cy.toFixed(1)}`).join(" ");
  const gridValues = [maxValue, (maxValue + minValue) / 2, minValue];
  const latest = points[points.length - 1];

  return (
    <div className="mt-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-ink-3">
        <span>
          窗口 {trend.start_date} ~ {trend.end_date}，真实快照点 {trend.point_count} 个（缺失日期不补造数据点）
        </span>
        <span>
          最新：{latest.stat_date} · 粉丝 {formatCount(latest.followers)}
          {latest.delta_followers !== null
            ? `（较上一快照 ${latest.delta_followers >= 0 ? "+" : ""}${formatCount(latest.delta_followers)}）`
            : ""}
        </span>
      </div>
      <svg viewBox={`0 0 ${width} ${height}`} className="mt-2 h-auto w-full" role="img" aria-label="粉丝走势折线图">
        {gridValues.map((value, index) => {
          const gy = y(value);
          return (
            <g key={index}>
              <line x1={left} x2={width - right} y1={gy} y2={gy} stroke="#e2e8f0" strokeDasharray={index === 0 ? undefined : "4 4"} />
              <text x={left - 8} y={gy + 4} textAnchor="end" fontSize="11" fill="#64748b">
                {formatCount(Math.round(value))}
              </text>
            </g>
          );
        })}
        {points.length >= 2 ? (
          <polyline points={polyline} fill="none" stroke={`rgb(${BRAND_RGB})`} strokeWidth="2.2" strokeLinejoin="round" strokeLinecap="round" />
        ) : null}
        {coords.map(({ point, cx, cy }) => (
          <g key={point.stat_date}>
            <circle cx={cx} cy={cy} r="4.5" fill="#ffffff" stroke={`rgb(${BRAND_RGB})`} strokeWidth="2.2">
              <title>
                {point.stat_date} 粉丝 {formatCount(point.followers)}
                {point.delta_followers !== null
                  ? `（较上一快照 ${point.delta_followers >= 0 ? "+" : ""}${formatCount(point.delta_followers)}）`
                  : ""}
              </title>
            </circle>
          </g>
        ))}
        <text x={left} y={height - 8} fontSize="11" fill="#64748b">
          {trend.start_date}
        </text>
        <text x={width - right} y={height - 8} fontSize="11" fill="#64748b" textAnchor="end">
          {trend.end_date}
        </text>
      </svg>
    </div>
  );
}

function PublishHoursChart({ data }: { data: PublishHours }) {
  const max = Math.max(1, ...data.hours);
  const matrixMax = Math.max(1, ...data.by_weekday_hour.flat());
  return (
    <div>
      {data.basis_works === 0 ? (
        <p className="text-xs text-ink-3">暂无带发布时间的作品，采集后显示发布时段分布。</p>
      ) : (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-ink-3">
            <span>样本 {data.basis_works} 条作品（Asia/Shanghai 时区）</span>
            <span>
              {data.peak_hour !== null
                ? `高峰时段：${String(data.peak_hour).padStart(2, "0")}:00–${String(data.peak_hour).padStart(2, "0")}:59（${data.peak_count} 条）`
                : ""}
            </span>
          </div>
          <div className="mt-3 flex h-28 items-end gap-1">
            {data.hours.map((count, hour) => (
              <div key={hour} className="flex h-full min-w-0 flex-1 flex-col items-center justify-end gap-1">
                <div
                  className={clsx("w-full rounded-t", count > 0 ? "bg-brand/75" : "bg-slate-200/70")}
                  style={{ height: `${Math.max(2, (count / max) * 100)}%` }}
                  title={`${String(hour).padStart(2, "0")}:00–${String(hour).padStart(2, "0")}:59：${count} 条`}
                />
                <span className="text-[9px] leading-none text-ink-3">{hour % 3 === 0 ? hour : ""}</span>
              </div>
            ))}
          </div>
          <div className="mt-4">
            <p className="mb-2 text-xs text-ink-3">星期 × 小时热力（颜色越深作品越多）</p>
            <div className="flex flex-col gap-1">
              {data.by_weekday_hour.map((row, weekday) => (
                <div key={weekday} className="flex items-center gap-1.5">
                  <span className="w-7 shrink-0 text-[10px] text-ink-3">{data.weekday_labels[weekday] ?? weekday}</span>
                  <div className="grid min-w-0 flex-1 gap-0.5" style={{ gridTemplateColumns: "repeat(24, minmax(0, 1fr))" }}>
                    {row.map((count, hour) => {
                      const alpha = count === 0 ? 0.05 : 0.18 + 0.82 * (count / matrixMax);
                      return (
                        <div
                          key={hour}
                          className="aspect-square rounded-[2px]"
                          style={{ backgroundColor: `rgba(${BRAND_RGB}, ${alpha})` }}
                          title={`${data.weekday_labels[weekday] ?? ""} ${String(hour).padStart(2, "0")}:00：${count} 条`}
                        />
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </>
      )}
    </div>
  );
}

export function AccountProfileCard({ accountId }: { accountId: string }) {
  const [days, setDays] = useState<7 | 30 | 90>(30);
  const [card, setCard] = useState<ProfileCard | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [syncBusy, setSyncBusy] = useState(false);
  const [syncNotice, setSyncNotice] = useState<{ text: string; tone: "ok" | "error" } | null>(null);

  const triggerSync = useCallback(async () => {
    if (syncBusy) return;
    setSyncBusy(true);
    setSyncNotice(null);
    try {
      const res = await createJob({ job_type: "account_sync", target_id: accountId });
      setSyncNotice({
        text: res.created
          ? `已提交账号同步任务（${res.job_id}），可在采集任务中心查看进度；完成后刷新本页查看最新画像。`
          : "已有同账号的同步任务在排队/运行中，未重复入队。",
        tone: "ok",
      });
    } catch (err) {
      setSyncNotice({ text: `提交同步任务失败：${errorMessage(err)}`, tone: "error" });
    } finally {
      setSyncBusy(false);
    }
  }, [accountId, syncBusy]);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await getProfileCard(accountId, days);
      setCard(data);
      setError(null);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, [accountId, days]);

  useEffect(() => {
    void load();
  }, [load]);

  if (!card && loading) {
    return (
      <section className="panel p-6">
        <p className="text-sm text-ink-3">正在读取账号画像卡…</p>
      </section>
    );
  }

  if (!card) {
    return (
      <section className="panel p-6">
        <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-[13px] leading-6 text-rose-700">
          {error ?? "加载画像卡失败"}
        </div>
        <div className="mt-3 flex items-center gap-2">
          <button type="button" className="btn-primary px-3 py-1.5 text-xs" onClick={() => void load()}>
            重试
          </button>
          <Link href="/accounts" className="btn-ghost px-3 py-1.5 text-xs">
            返回账号池
          </Link>
        </div>
      </section>
    );
  }

  const account = card.account;
  const trend = card.trend;
  const freq = card.update_frequency;
  const burst = card.burst;
  const confirmedForms = card.content_forms.filter((item) => item.confirmed);
  const pendingForms = card.content_forms.filter((item) => !item.confirmed);

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Link href="/accounts" className="btn-ghost px-3 py-1.5 text-xs">
          ← 返回账号池
        </Link>
        <div className="flex items-center gap-2">
          {loading ? <span className="text-xs text-ink-3">刷新中…</span> : null}
          <button type="button" className="btn-ghost px-3 py-1.5 text-xs" disabled={loading} onClick={() => void load()}>
            刷新画像卡
          </button>
          <button
            type="button"
            className="btn-primary px-3 py-1.5 text-xs"
            disabled={syncBusy}
            onClick={() => void triggerSync()}
            title="手动触发 account_sync：同步账号资料、最近作品并写入当日快照"
          >
            {syncBusy ? "提交中…" : "立即同步采集"}
          </button>
          <Link href="/jobs" className="btn-ghost px-3 py-1.5 text-xs">
            任务中心 →
          </Link>
        </div>
      </div>

      {syncNotice ? (
        <div
          className={clsx(
            "rounded-lg border px-3 py-2 text-xs",
            syncNotice.tone === "error"
              ? "border-rose-200 bg-rose-50/70 text-rose-700"
              : "border-brand/30 bg-brand-soft/50 text-brand-strong",
          )}
        >
          {syncNotice.text}
        </div>
      ) : null}

      {error ? (
        <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-[13px] leading-6 text-rose-700">
          {error}
        </div>
      ) : null}

      {/* 基础信息 */}
      <section className="panel p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex min-w-0 items-start gap-4">
            {account.avatar_url ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img
                src={account.avatar_url}
                alt=""
                className="h-16 w-16 shrink-0 rounded-full border border-line object-cover"
                referrerPolicy="no-referrer"
              />
            ) : (
              <span className="flex h-16 w-16 shrink-0 items-center justify-center rounded-full bg-brand-soft text-lg font-semibold text-brand-strong">
                {(account.nickname ?? "?").slice(0, 1)}
              </span>
            )}
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-xl font-semibold tracking-tight text-ink">{account.nickname || "未命名账号"}</h1>
                <span className="chip bg-brand-soft text-brand-strong">{ROLE_LABELS[account.role] ?? account.role}</span>
                <span className="chip bg-slate-100 text-ink-2">{STATUS_LABELS[account.status] ?? account.status}</span>
                {account.verified ? <span className="chip bg-emerald-50 text-emerald-700">已认证</span> : null}
              </div>
              <p className="mt-1 text-xs text-ink-3">
                抖音号：{account.douyin_id || "—"} · sec_uid：<span className="font-mono">{account.sec_uid}</span>
              </p>
              {account.bio ? <p className="mt-2 max-w-2xl text-[13px] leading-6 text-ink-2">简介：{account.bio}</p> : null}
              {account.note ? (
                <p className="mt-1 max-w-2xl text-[13px] leading-6 text-ink-2">备注：{account.note}</p>
              ) : null}
            </div>
          </div>
        </div>
        <dl className="mt-5 grid grid-cols-2 gap-4 border-t border-line pt-4 sm:grid-cols-5">
          <Stat label="粉丝" value={formatCount(account.followers)} />
          <Stat label="获赞" value={formatCount(account.total_likes)} />
          <Stat label="作品数（平台）" value={formatCount(account.works_count)} />
          <Stat label="关注" value={formatCount(account.following_count)} />
          <Stat label="最近同步" value={formatTime(account.last_synced_at)} />
        </dl>
      </section>

      {/* 粉丝走势 */}
      <section className="panel p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-ink">粉丝走势</h2>
            <p className="mt-1 text-xs text-ink-3">每日快照至少 1 次；查询 7 / 30 / 90 日窗口，点数与快照记录一一对应。</p>
          </div>
          <div className="flex items-center gap-1.5">
            {TREND_OPTIONS.map((option) => (
              <button
                key={option}
                type="button"
                className={clsx(
                  "rounded-lg px-3 py-1.5 text-xs font-medium ring-1 ring-inset transition",
                  days === option
                    ? "bg-brand text-white ring-brand"
                    : "bg-surface text-ink-2 ring-line hover:bg-surface-2",
                )}
                onClick={() => setDays(option)}
              >
                {option} 日
              </button>
            ))}
          </div>
        </div>
        {trend.hint ? (
          <div className="mt-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[13px] leading-6 text-amber-800">
            {trend.hint}（当前窗口内仅 {trend.point_count} 个快照点）
          </div>
        ) : null}
        <TrendChart trend={trend} />
      </section>

      {/* 关键指标 */}
      <section className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <div className="panel p-5">
          <h3 className="text-sm font-semibold text-ink">更新频率</h3>
          <p className="mt-2 text-2xl font-semibold text-ink">{freq.label}</p>
          <p className="mt-1 text-[13px] text-ink-2">
            近 30 天发布 {freq.posts_30d} 条，周均 {freq.weekly_posts} 条
          </p>
          <p className="mt-1 text-xs text-ink-3">最近发布：{formatTime(freq.last_publish_at)}</p>
          <p className="mt-2 text-xs text-ink-3">口径：近 30 天作品数 × 7 / 30；日更 ≥6，周更 3+ [3,6)，周更 1–2 [1,3)，断更 &lt;1。</p>
        </div>
        <div className="panel p-5">
          <h3 className="text-sm font-semibold text-ink">近 30 天爆款率</h3>
          <p className="mt-2 text-2xl font-semibold text-ink">
            {burst.rate_percent !== null ? `${burst.rate_percent}%` : "样本不足"}
          </p>
          <p className="mt-1 text-[13px] text-ink-2">
            爆款 {burst.viral} / 有效样本 {burst.sample}
            {burst.label ? ` · 分层：${burst.label}` : ""}
          </p>
          {burst.insufficient_sample ? (
            <p className="mt-1 text-xs text-amber-700">样本少于 5 条，暂不下爆款率结论（显示为空）。</p>
          ) : null}
          <p className="mt-2 text-xs text-ink-3">口径：爆款 = is_viral 或 viral_index ≥ 90；高 ≥30%，中 10%–30%，低 &lt;10%。</p>
        </div>
      </section>

      <section className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <div className="panel p-5">
          <h3 className="text-sm font-semibold text-ink">内容形式分布</h3>
          {card.content_forms.length === 0 ? (
            <p className="mt-2 text-[13px] leading-6 text-ink-3">
              尚未设置内容形式：可在账号卡片「标签」区点击「AI 初判内容形式」或手动选择。
            </p>
          ) : (
            <div className="mt-3 flex flex-col gap-2">
              {confirmedForms.map((item) => (
                <div key={`${item.form}-confirmed`} className="flex items-center gap-2">
                  <span className="chip bg-violet-50 text-violet-700 ring-1 ring-inset ring-violet-600/20">
                    {item.form}
                  </span>
                  <div className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-slate-100">
                    <div className="h-full rounded-full bg-violet-500" style={{ width: `${Math.round(item.ratio * 100)}%` }} />
                  </div>
                  <span className="w-12 text-right text-xs tabular-nums text-ink-2">
                    {Math.round(item.ratio * 100)}%
                  </span>
                  <span className="text-xs text-ink-3">{item.source === "manual" ? "人工设置" : "AI 已确认"}</span>
                </div>
              ))}
              {pendingForms.map((item) => (
                <p key={`${item.form}-pending`} className="text-xs leading-5 text-amber-700">
                  AI 建议待确认：{item.form}
                  {item.confidence !== null ? `（置信度 ${Math.round(item.confidence * 100)}%）` : ""}
                </p>
              ))}
              <p className="text-xs text-ink-3">当前按账号级「内容形式」标签展示已确认分布；可在账号卡片「标签」区执行 AI 初判或手动设置。</p>
            </div>
          )}
        </div>
        <div className="panel p-5">
          <h3 className="text-sm font-semibold text-ink">作品类型分布</h3>
          {card.work_types.length === 0 ? (
            <p className="mt-2 text-[13px] text-ink-3">暂无作品数据。</p>
          ) : (
            <div className="mt-3 flex flex-col gap-2">
              {card.work_types.map((item) => (
                <div key={item.work_type} className="flex items-center gap-2">
                  <span className="w-12 shrink-0 text-xs text-ink-2">{item.label}</span>
                  <div className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-slate-100">
                    <div className="h-full rounded-full bg-brand/70" style={{ width: `${Math.round(item.ratio * 100)}%` }} />
                  </div>
                  <span className="w-20 text-right text-xs tabular-nums text-ink-2">
                    {item.count} 条 · {Math.round(item.ratio * 100)}%
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      </section>

      {/* 发布时段 */}
      <section className="panel p-6">
        <h2 className="text-base font-semibold text-ink">发布时段分布</h2>
        <p className="mt-1 text-xs text-ink-3">按发布时间换算到 Asia/Shanghai 后的 24 小时分布与「星期 × 小时」热力。</p>
        <div className="mt-3">
          <PublishHoursChart data={card.publish_hours} />
        </div>
      </section>

      {/* 高频热词 */}
      <section className="panel p-6">
        <h2 className="text-base font-semibold text-ink">高频热词（Top {card.top_words.length}）</h2>
        <p className="mt-1 text-xs text-ink-3">
          话题标签（#话题）优先加权；标题/文案中文 2–4 字 n-gram 与英文词需在至少 2 条作品中重复出现（已过滤停用词）。
        </p>
        {card.top_words.length === 0 ? (
          <p className="mt-3 text-[13px] text-ink-3">暂无可统计的热词（作品过少或标题/话题为空）。</p>
        ) : (
          <div className="mt-3 flex flex-wrap gap-1.5">
            {card.top_words.map((item) => (
              <span
                key={item.word}
                className={clsx(
                  "chip ring-1 ring-inset",
                  item.kind === "hashtag"
                    ? "bg-brand-soft text-brand-strong ring-brand/20"
                    : "bg-slate-100 text-ink-2 ring-slate-300/60",
                )}
                title={`${item.kind === "hashtag" ? "话题标签" : "正文/标题高频词"}：出现于 ${item.count} 条作品，score=${item.score}`}
              >
                {item.kind === "hashtag" ? "#" : ""}
                {item.word}
                <span className="ml-1 text-[10px] opacity-70">{item.count}</span>
              </span>
            ))}
          </div>
        )}
      </section>

      {/* 最近作品 */}
      <section className="panel p-6">
        <h2 className="text-base font-semibold text-ink">最近作品（{card.recent_works.length} / 最多 20 条）</h2>
        {card.recent_works.length === 0 ? (
          <p className="mt-3 text-[13px] text-ink-3">暂未采集到作品；可在账号池卡片点击「重试建档」重新拉取。</p>
        ) : (
          <ul className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-2">
            {card.recent_works.map((work) => (
              <li key={work.work_id} className="flex gap-3 rounded-lg border border-line bg-surface-2/40 p-2.5">
                {work.cover_url ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img
                    src={work.cover_url}
                    alt=""
                    className="h-16 w-12 shrink-0 rounded-md border border-line object-cover"
                    referrerPolicy="no-referrer"
                  />
                ) : (
                  <span className="flex h-16 w-12 shrink-0 items-center justify-center rounded-md bg-slate-100 text-[10px] text-ink-3">
                    无封面
                  </span>
                )}
                <div className="min-w-0 flex-1">
                  <p className="line-clamp-2 text-[13px] leading-5 text-ink" title={work.title ?? undefined}>
                    {work.title || "（无标题）"}
                  </p>
                  <p className="mt-1 text-[11px] text-ink-3">
                    {formatTime(work.publish_time)} · {work.work_type === "image" ? "图文" : work.work_type === "video" ? "视频" : "其他"}
                    {work.duration_sec ? ` · ${work.duration_sec}s` : ""}
                  </p>
                  <p className="mt-0.5 text-[11px] text-ink-2">
                    赞 {formatCount(work.stats.digg)} · 评 {formatCount(work.stats.comment)} · 藏{" "}
                    {formatCount(work.stats.collect)} · 转 {formatCount(work.stats.share)}
                  </p>
                </div>
                {work.web_url ? (
                  <a
                    href={work.web_url}
                    target="_blank"
                    rel="noreferrer"
                    className="self-start text-xs text-brand hover:underline"
                  >
                    打开
                  </a>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </section>

      <p className="pb-2 text-center text-[11px] text-ink-3">
        数据生成时间：{formatTime(card.generated_at)} · 快照趋势基于 account_snapshots，最近作品最多展示 20 条 ·{" "}
        {formatDate(trend.end_date)} 窗口
      </p>
    </div>
  );
}
