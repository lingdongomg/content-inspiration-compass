"use client";

import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import Link from "next/link";
import clsx from "clsx";
import { ErrorBlock } from "@/components/ui/AsyncStates";
import { WorkAnalysisPanel } from "@/components/works/WorkAnalysisPanel";
import {
  ApiError,
  createJob,
  createWorkInspiration,
  getWork,
  triggerCommentSync,
  updateWorkMarks,
  type AnalysisMark,
  type InspirationCard,
  type WorkDetail,
  type WorkInspirationInput,
  type WorkSnapshot,
} from "@/lib/api";
import {
  ANALYSIS_MARK_LABELS,
  ANALYSIS_STATUS_LABELS,
  errorMessage,
  formatCompact,
  formatCount,
  formatDateTime,
  formatDuration,
  formatRatioPercent,
  formatScore,
  formatTime,
} from "@/lib/format";

const SELECT_CLS =
  "rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring";
const INPUT_CLS =
  "w-full rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs text-ink placeholder:text-ink-3 outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring";

const MARK_OPTIONS: { value: AnalysisMark; label: string }[] = [
  { value: "none", label: "未标记" },
  { value: "pending", label: "待拆解" },
  { value: "done", label: "已拆解" },
  { value: "referenced", label: "已参考" },
];

const INSIGHT_OPTIONS = [
  { value: "topic", label: "选题方向 topic" },
  { value: "hook", label: "钩子 hook" },
  { value: "structure", label: "结构 structure" },
  { value: "golden_line", label: "金句 golden_line" },
  { value: "counter_example", label: "反例 counter_example" },
  { value: "other", label: "其他 other" },
] as const;

type InsightType = (typeof INSIGHT_OPTIONS)[number]["value"];

const CHART_SERIES = [
  { key: "digg", label: "点赞", color: "#2563eb" },
  { key: "comment_count", label: "评论", color: "#059669" },
  { key: "collect_count", label: "收藏", color: "#d97706" },
  { key: "share_count", label: "分享", color: "#7c3aed" },
  { key: "play_count", label: "播放", color: "#0891b2" },
] as const;

type ChartKey = (typeof CHART_SERIES)[number]["key"];

const CHART_W = 720;
const CHART_H = 260;
const PAD = { left: 56, right: 20, top: 18, bottom: 34 };

function niceNumber(value: number): string {
  if (value >= 100_000_000) return `${(value / 100_000_000).toFixed(1)}亿`;
  if (value >= 10_000) return `${(value / 10_000).toFixed(1)}万`;
  return value.toLocaleString("zh-CN");
}

/**
 * 快照曲线：按快照时间升序绘制；缺失值（null）断线，不补零也不插值连接。
 * 系列全部为 null 或没有快照时返回 null，由调用方显示空态。
 */
function SnapshotChart({ snapshots, metric }: { snapshots: WorkSnapshot[]; metric: ChartKey }) {
  const chart = useMemo(() => {
    const values = snapshots.map((snap) => snap[metric]);
    const nonNull = values.filter((value): value is number => value !== null && value !== undefined);
    if (snapshots.length === 0 || nonNull.length === 0) return null;
    const minValue = Math.min(...nonNull);
    const maxValue = Math.max(...nonNull);
    const low = minValue === maxValue ? Math.max(0, minValue * 0.9) : minValue;
    const high = minValue === maxValue ? maxValue + Math.max(1, maxValue * 0.1) : maxValue;
    const span = high - low || 1;
    const innerW = CHART_W - PAD.left - PAD.right;
    const innerH = CHART_H - PAD.top - PAD.bottom;
    const stepX = snapshots.length > 1 ? innerW / (snapshots.length - 1) : 0;
    const xOf = (index: number) => (snapshots.length > 1 ? PAD.left + index * stepX : PAD.left + innerW / 2);
    const yOf = (value: number) => PAD.top + innerH - ((value - low) / span) * innerH;

    let path = "";
    let drawing = false;
    const dots: { x: number; y: number; value: number; time: string; index: number }[] = [];
    values.forEach((value, index) => {
      if (value === null || value === undefined) {
        drawing = false; // 断点：下一个有效点重新起笔，不跨缺口连线
        return;
      }
      const x = xOf(index);
      const y = yOf(value);
      path += `${drawing ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)} `;
      drawing = true;
      dots.push({ x, y, value, time: snapshots[index].captured_at, index });
    });

    const ticks = [high, low + span / 2, low];
    return { path: path.trim(), dots, ticks, yOf, low, high, count: snapshots.length };
  }, [snapshots, metric]);

  if (!chart) {
    return (
      <div className="flex h-48 items-center justify-center rounded-lg bg-surface-2/60 text-xs text-ink-3">
        该指标暂无快照数据（缺失不补零）
      </div>
    );
  }

  return (
    <svg
      viewBox={`0 0 ${CHART_W} ${CHART_H}`}
      className="h-64 w-full"
      role="img"
      aria-label={`快照曲线：${CHART_SERIES.find((item) => item.key === metric)?.label}`}
    >
      {chart.ticks.map((tick, index) => {
        const y = PAD.top + (CHART_H - PAD.top - PAD.bottom) - ((tick - chart.low) / (chart.high - chart.low || 1)) * (CHART_H - PAD.top - PAD.bottom);
        return (
          <g key={index}>
            <line x1={PAD.left} x2={CHART_W - PAD.right} y1={y} y2={y} stroke="#e2e8f0" strokeDasharray="4 4" />
            <text x={PAD.left - 8} y={y + 4} textAnchor="end" fontSize="11" fill="#64748b">
              {niceNumber(Math.round(tick))}
            </text>
          </g>
        );
      })}
      {chart.path.split(" M").map((segment, index) => (
        <path
          key={index}
          d={index === 0 ? segment : `M${segment}`}
          fill="none"
          stroke={CHART_SERIES.find((item) => item.key === metric)?.color ?? "#2563eb"}
          strokeWidth="2.2"
          strokeLinejoin="round"
          strokeLinecap="round"
        />
      ))}
      {chart.dots.map((dot) => (
        <g key={dot.index}>
          <circle cx={dot.x} cy={dot.y} r="4" fill="#fff" stroke={CHART_SERIES.find((item) => item.key === metric)?.color ?? "#2563eb"} strokeWidth="2">
            <title>{`${formatDateTime(dot.time)} · ${niceNumber(dot.value)}`}</title>
          </circle>
        </g>
      ))}
      <text x={PAD.left} y={CHART_H - 10} fontSize="11" fill="#64748b">
        {formatTime(snapshots[0]?.captured_at)}
      </text>
      <text x={CHART_W - PAD.right} y={CHART_H - 10} textAnchor="end" fontSize="11" fill="#64748b">
        {formatTime(snapshots[snapshots.length - 1]?.captured_at)}
      </text>
    </svg>
  );
}

function MetricCard({ label, value, hint, tone = "default" }: { label: string; value: string; hint?: string; tone?: "default" | "accent" | "warn" }) {
  return (
    <div
      className={clsx(
        "rounded-xl border px-3.5 py-3",
        tone === "accent"
          ? "border-rose-200 bg-rose-50/60"
          : tone === "warn"
            ? "border-amber-200 bg-amber-50/60"
            : "border-line bg-surface",
      )}
    >
      <div className="text-[11px] text-ink-3">{label}</div>
      <div className="mt-1 text-lg font-semibold text-ink">{value}</div>
      {hint ? <div className="mt-0.5 text-[11px] text-ink-3">{hint}</div> : null}
    </div>
  );
}

export function WorkDetailView({ workId }: { workId: string }) {
  const [detail, setDetail] = useState<WorkDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [metric, setMetric] = useState<ChartKey>("digg");
  const [busy, setBusy] = useState<"fav" | "mark" | "insp" | "job" | null>(null);
  const [notice, setNotice] = useState<{ text: string; href?: string } | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [inspOpen, setInspOpen] = useState(false);
  const [insightType, setInsightType] = useState<InsightType>("topic");
  const [excerpt, setExcerpt] = useState("");
  const [judgment, setJudgment] = useState("");
  const [tagsInput, setTagsInput] = useState("");

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    getWork(workId)
      .then((data) => {
        if (cancelled) return;
        setDetail(data);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setError(err);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [workId, reloadKey]);

  const defaultExcerpt = useMemo(() => {
    if (!detail) return "";
    const source = detail.description || detail.title || "";
    return source.slice(0, 200);
  }, [detail]);

  const openInspirationForm = useCallback(() => {
    setInspOpen(true);
    setActionError(null);
    setExcerpt((current) => current || defaultExcerpt);
  }, [defaultExcerpt]);

  const handleFavorite = useCallback(async () => {
    if (!detail) return;
    setBusy("fav");
    setActionError(null);
    try {
      const res = await updateWorkMarks(detail.id, { is_favorited: !detail.is_favorited });
      setDetail((prev) => (prev ? { ...prev, is_favorited: res.is_favorited, analysis_mark: res.analysis_mark } : prev));
    } catch (err) {
      setActionError(`收藏操作失败：${errorMessage(err)}`);
    } finally {
      setBusy(null);
    }
  }, [detail]);

  const handleMark = useCallback(
    async (mark: AnalysisMark) => {
      if (!detail) return;
      setBusy("mark");
      setActionError(null);
      try {
        const res = await updateWorkMarks(detail.id, { analysis_mark: mark });
        setDetail((prev) => (prev ? { ...prev, analysis_mark: res.analysis_mark } : prev));
      } catch (err) {
        setActionError(`标记更新失败：${errorMessage(err)}`);
      } finally {
        setBusy(null);
      }
    },
    [detail],
  );

  const submitInspiration = useCallback(
    async (event: FormEvent) => {
      event.preventDefault();
      if (!detail) return;
      setBusy("insp");
      setActionError(null);
      const input: WorkInspirationInput = { insight_type: insightType };
      if (excerpt.trim()) input.excerpt = excerpt.trim();
      if (judgment.trim()) input.my_judgment = judgment.trim();
      const tags = tagsInput
        .split(/[,，]/)
        .map((item) => item.trim())
        .filter(Boolean);
      if (tags.length) input.tags = tags;
      try {
        const card = await createWorkInspiration(detail.id, input);
        setDetail((prev) =>
          prev
            ? {
                ...prev,
                has_inspiration: true,
                inspiration_id: card.id,
                analysis_mark: card.work_marks?.analysis_mark ?? "referenced",
                entries: {
                  ...prev.entries,
                  inspiration: { id: card.id, insight_type: card.insight_type, status: card.status, created_at: card.created_at },
                },
              }
            : prev,
        );
        setNotice({
          text: card.created
            ? "已生成灵感卡并回填作品标记「已参考」"
            : "该作品同类型的灵感卡已存在，未重复创建（已返回已有卡片）",
          href: `/inspirations?highlight=${card.id}`,
        });
        setInspOpen(false);
        setJudgment("");
        setTagsInput("");
      } catch (err) {
        setActionError(`转灵感失败：${errorMessage(err)}`);
      } finally {
        setBusy(null);
      }
    },
    [detail, excerpt, insightType, judgment, tagsInput],
  );

  const handleManualJob = useCallback(
    async (jobType: "work_detail" | "work_snapshot" | "work_metrics", label: string) => {
      if (!detail || busy) return;
      setBusy("job");
      setActionError(null);
      setNotice(null);
      try {
        const res = await createJob({ job_type: jobType, target_id: detail.id });
        setNotice({
          text: res.created
            ? `已提交「${label}」任务（${res.job_id}），可在采集任务中心查看尝试记录与结果。`
            : `该作品已有活跃的「${label}」任务，未重复入队。`,
          href: "/jobs",
        });
      } catch (err) {
        setActionError(`提交采集任务失败：${errorMessage(err)}`);
      } finally {
        setBusy(null);
      }
    },
    [busy, detail],
  );

  const handleCollectComments = useCallback(async () => {
    if (!detail || busy) return;
    setBusy("job");
    setActionError(null);
    setNotice(null);
    try {
      const res = await triggerCommentSync(detail.id);
      setNotice({
        text: res.already_running
          ? "该作品的评论采集任务已在进行中，可在评论洞察页查看进度。"
          : "已提交评论采集任务（主评论 Top N + 二级回复，回复端点不可用时自动降级并标注缺口）；完成后可在评论洞察页查看洞察。",
        href: `/comments?work=${detail.id}`,
      });
    } catch (err) {
      setActionError(`提交评论采集失败：${errorMessage(err)}`);
    } finally {
      setBusy(null);
    }
  }, [busy, detail]);

  const handleBreakdownInspiration = useCallback((card: InspirationCard) => {
    setDetail((prev) =>
      prev
        ? {
            ...prev,
            has_inspiration: true,
            inspiration_id: card.id,
            analysis_mark: card.work_marks?.analysis_mark ?? "referenced",
            entries: {
              ...prev.entries,
              inspiration: {
                id: card.id,
                insight_type: card.insight_type,
                status: card.status,
                created_at: card.created_at,
              },
            },
          }
        : prev,
    );
  }, []);

  if (loading && !detail) {
    return (
      <div className="space-y-4">
        <div className="skeleton h-6 w-48" />
        <div className="skeleton h-48 w-full" />
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {Array.from({ length: 4 }).map((_, index) => (
            <div key={index} className="skeleton h-20 w-full" />
          ))}
        </div>
      </div>
    );
  }

  if (error) {
    const notFound = error instanceof ApiError && error.status === 404;
    return (
      <div className="space-y-3">
        <Link href="/works" className="btn-ghost px-2 py-1 text-xs">
          ← 返回作品库
        </Link>
        <ErrorBlock
          title={notFound ? "作品不存在" : "加载作品失败"}
          message={notFound ? "该作品可能已被删除，或链接中的作品 ID 不存在。" : errorMessage(error)}
          code={error instanceof ApiError ? error.code : null}
          requestId={error instanceof ApiError ? error.requestId : null}
          action={
            notFound ? (
              <Link href="/works" className="btn-primary px-3 py-1.5 text-xs">
                回到作品库
              </Link>
            ) : (
              <button type="button" className="btn-primary px-3 py-1.5 text-xs" onClick={() => setReloadKey((key) => key + 1)}>
                重试
              </button>
            )
          }
        />
      </div>
    );
  }

  if (!detail) return null;

  const metricsPending = detail.metrics_state === "pending";
  const metricsInsufficient = detail.metrics_state === "insufficient";
  const snapshotCount = detail.snapshots.length;
  const missingSnapshots = detail.snapshots.filter((snap) => snap[metric] === null).length;

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Link href="/works" className="btn-ghost px-2 py-1 text-xs">
          ← 返回作品库
        </Link>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void handleFavorite()}
            disabled={busy === "fav"}
            className={clsx(
              "rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors",
              detail.is_favorited
                ? "border-amber-300 bg-amber-50 text-amber-700"
                : "border-line bg-surface text-ink-2 hover:bg-slate-50",
            )}
          >
            {detail.is_favorited ? "★ 已收藏" : "☆ 收藏"}
          </button>
          <label className="flex items-center gap-1.5 text-xs text-ink-2">
            拆解标记
            <select
              value={detail.analysis_mark}
              disabled={busy === "mark"}
              onChange={(event) => void handleMark(event.target.value as AnalysisMark)}
              className={SELECT_CLS}
              aria-label="拆解标记"
            >
              {MARK_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <button type="button" className="btn-primary px-3 py-1.5 text-xs" onClick={openInspirationForm}>
            + 转灵感
          </button>
        </div>
      </div>

      {actionError ? <ErrorBlock title="操作失败" message={actionError} /> : null}
      {notice ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-brand/30 bg-brand-soft/60 px-3 py-2 text-[13px] text-brand-strong">
          <span>{notice.text}</span>
          <span className="flex items-center gap-3">
            {notice.href ? (
              <Link href={notice.href} className="underline underline-offset-2">
                查看灵感卡
              </Link>
            ) : null}
            <button type="button" className="text-xs text-ink-2 hover:text-ink" onClick={() => setNotice(null)}>
              关闭
            </button>
          </span>
        </div>
      ) : null}

      {inspOpen ? (
        <form onSubmit={(event) => void submitInspiration(event)} className="panel space-y-3 p-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-ink">转为灵感卡</h2>
            <button type="button" className="text-xs text-ink-3 hover:text-ink" onClick={() => setInspOpen(false)}>
              取消
            </button>
          </div>
          <div className="grid gap-3 md:grid-cols-3">
            <label className="block text-xs text-ink-2">
              灵感类型
              <select
                value={insightType}
                onChange={(event) => setInsightType(event.target.value as InsightType)}
                className={clsx(SELECT_CLS, "mt-1 w-full")}
              >
                {INSIGHT_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="block text-xs text-ink-2 md:col-span-2">
              标签（逗号分隔，最多 20 个）
              <input value={tagsInput} onChange={(event) => setTagsInput(event.target.value)} placeholder="例如：钩子, 家装, 口播" className={clsx(INPUT_CLS, "mt-1")} />
            </label>
          </div>
          <label className="block text-xs text-ink-2">
            原文摘录（默认取作品文案前 200 字）
            <textarea
              value={excerpt}
              onChange={(event) => setExcerpt(event.target.value)}
              rows={3}
              maxLength={2000}
              className={clsx(INPUT_CLS, "mt-1 resize-y")}
            />
          </label>
          <label className="block text-xs text-ink-2">
            我的判断（可选）
            <input value={judgment} onChange={(event) => setJudgment(event.target.value)} maxLength={1000} placeholder="为什么值得参考？" className={clsx(INPUT_CLS, "mt-1")} />
          </label>
          <div className="flex items-center gap-2">
            <button type="submit" className="btn-primary px-3.5 py-2 text-xs" disabled={busy === "insp"}>
              {busy === "insp" ? "生成中…" : "生成灵感卡"}
            </button>
            <span className="text-[11px] text-ink-3">同来源同类型重复提交会返回已有卡片，不会产生重复数据。</span>
          </div>
        </form>
      ) : null}

      {/* 基础信息 */}
      <section className="panel overflow-hidden">
        <div className="grid gap-0 md:grid-cols-[280px_1fr]">
          <div className="relative aspect-video w-full bg-slate-100 md:aspect-auto md:h-full md:min-h-52">
            {detail.cover_url ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={detail.cover_url} alt={detail.title || "作品封面"} className="h-full w-full object-cover" />
            ) : (
              <div className="flex h-full w-full items-center justify-center text-sm text-slate-500">
                {detail.work_type === "image" ? "图文作品" : "暂无封面"}
              </div>
            )}
          </div>
          <div className="flex flex-col gap-3 p-5">
            <div className="flex flex-wrap items-center gap-1.5">
              {detail.is_viral ? <span className="chip bg-rose-50 text-rose-700">爆款</span> : null}
              {detail.is_rising ? <span className="chip bg-amber-50 text-amber-800">起飞中</span> : null}
              {detail.is_low_fan_viral ? <span className="chip bg-violet-50 text-violet-700">低粉爆款</span> : null}
              <span className="chip bg-slate-100 text-slate-700">
                {detail.work_type === "video" ? "视频" : detail.work_type === "image" ? "图文" : "其他"}
              </span>
              {detail.analysis_mark !== "none" ? (
                <span className="chip bg-emerald-50 text-emerald-700">{ANALYSIS_MARK_LABELS[detail.analysis_mark]}</span>
              ) : null}
              {detail.has_inspiration ? <span className="chip bg-brand-soft text-brand-strong">已入灵感</span> : null}
              {detail.source === "import" ? <span className="chip bg-sky-50 text-sky-700">导入</span> : null}
              {detail.source === "manual" ? <span className="chip bg-slate-100 text-slate-700">手动</span> : null}
            </div>
            <div>
              <h1 className="text-lg font-semibold leading-7 text-ink">{detail.title || "（无标题）"}</h1>
              {detail.description ? <p className="mt-1.5 whitespace-pre-wrap text-[13px] leading-6 text-ink-2">{detail.description}</p> : null}
            </div>
            {detail.hashtags.length ? (
              <div className="flex flex-wrap gap-1.5">
                {detail.hashtags.map((tag) => (
                  <span key={tag} className="chip bg-slate-100 text-slate-700">
                    #{tag}
                  </span>
                ))}
              </div>
            ) : null}
            <div className="grid gap-x-6 gap-y-1.5 text-xs text-ink-2 sm:grid-cols-2">
              <div>
                作者：
                {detail.author.id ? (
                  <Link href={`/accounts/${detail.author.id}`} className="font-medium text-brand-strong hover:underline">
                    {detail.author.nickname ?? "未知"}
                  </Link>
                ) : (
                  detail.author.nickname ?? "未知"
                )}
                {detail.author.followers !== null ? ` · ${formatCompact(detail.author.followers)} 粉` : ""}
              </div>
              <div>发布时间：{formatDateTime(detail.publish_time)}</div>
              <div>时长：{formatDuration(detail.duration_sec)}</div>
              <div>
                音乐：{detail.music_title ?? "—"}
                {detail.music_author ? ` · ${detail.music_author}` : ""}
              </div>
              <div>首次发现：{formatDateTime(detail.first_seen_at)}</div>
              <div>最近同步：{formatDateTime(detail.last_synced_at)}</div>
            </div>
            <div className="flex flex-wrap items-center gap-2 pt-1">
              {detail.share_url ? (
                <a href={detail.share_url} target="_blank" rel="noreferrer" className="btn-ghost px-3 py-1.5 text-xs">
                  打开原作品链接 ↗
                </a>
              ) : null}
              <span className="text-[11px] text-ink-3">平台作品 ID：{detail.platform_work_id}</span>
            </div>
          </div>
        </div>
      </section>

      {/* 指标 */}
      <section>
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-ink">派生指标</h2>
          <span className="text-[11px] text-ink-3">
            {metricsPending
              ? "等待指标引擎计算（作品详情或快照写入后自动计算）"
              : metricsInsufficient
                ? `同池样本不足 30 条，不输出爆款指数（metric v${detail.metric_version}）`
                : `口径版本 v${detail.metric_version} · 计算于 ${formatDateTime(detail.metrics_computed_at)}`}
          </span>
        </div>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <MetricCard
            label="爆款指数 BI"
            value={metricsPending ? "待指标" : metricsInsufficient ? "样本不足" : formatScore(detail.viral_index)}
            hint={metricsPending ? "尚未计算" : metricsInsufficient ? "同池样本 < 30" : `≥ 90 记爆款${detail.is_low_fan_viral ? " · 低粉爆款" : ""}`}
            tone={detail.is_viral ? "accent" : "default"}
          />
          <MetricCard
            label="起飞指数"
            value={detail.rising_score === null ? "—" : formatScore(detail.rising_score)}
            hint={detail.rising_score === null ? "快照不足，暂不可算" : "≥ 95 进起飞榜"}
            tone={detail.is_rising ? "warn" : "default"}
          />
          <MetricCard label="互动量 E" value={formatCompact(detail.engagement)} hint="点赞 + 评论 + 收藏 + 分享" />
          <MetricCard label="互动率 IR" value={formatRatioPercent(detail.interaction_rate)} hint="E ÷ max(粉丝数, 1000)" />
        </div>
        <div className="mt-3 grid gap-3 sm:grid-cols-3 lg:grid-cols-5">
          <MetricCard label="点赞" value={formatCount(detail.digg)} />
          <MetricCard label="评论" value={formatCount(detail.comment_count)} />
          <MetricCard label="收藏" value={formatCount(detail.collect_count)} />
          <MetricCard label="分享" value={formatCount(detail.share_count)} />
          <MetricCard label="播放" value={detail.play_count === null ? "—" : formatCount(detail.play_count)} hint={detail.play_count === null ? "对标作品通常不可得" : undefined} />
        </div>
      </section>

      {/* 快照曲线 */}
      <section className="panel p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-ink">快照曲线</h2>
            <p className="mt-0.5 text-[11px] text-ink-3">
              共 {snapshotCount} 个快照点；缺失值断线显示（不补零、不跨缺口连线）
              {missingSnapshots > 0 ? ` · 当前指标缺失 ${missingSnapshots} 个点` : ""}
            </p>
          </div>
          <div className="flex flex-wrap gap-1">
            {CHART_SERIES.map((series) => (
              <button
                key={series.key}
                type="button"
                onClick={() => setMetric(series.key)}
                className={clsx(
                  "chip border",
                  metric === series.key ? "border-brand bg-brand-soft text-brand-strong" : "border-line bg-surface text-ink-2 hover:bg-slate-50",
                )}
                aria-pressed={metric === series.key}
              >
                {series.label}
              </button>
            ))}
          </div>
        </div>
        <div className="mt-3">
          {snapshotCount === 0 ? (
            <div className="flex h-48 flex-col items-center justify-center gap-1 rounded-lg border border-dashed border-line-strong bg-surface-2/50 text-center text-xs text-ink-2">
              <span>还没有快照记录</span>
              <span className="text-ink-3">快照任务按 0–72 小时每 6 小时、3–7 天每日一次自动采集；先登记作品后会在下一次窗口出现。</span>
            </div>
          ) : (
            <SnapshotChart snapshots={detail.snapshots} metric={metric} />
          )}
        </div>
        {snapshotCount > 0 ? (
          <div className="mt-3 overflow-x-auto rounded-lg border border-line">
            <table className="w-full min-w-[640px] text-left text-xs">
              <thead className="bg-surface-2/60 text-ink-2">
                <tr>
                  <th className="px-3 py-1.5 font-medium">快照时间</th>
                  <th className="px-3 py-1.5 text-right font-medium">点赞</th>
                  <th className="px-3 py-1.5 text-right font-medium">评论</th>
                  <th className="px-3 py-1.5 text-right font-medium">收藏</th>
                  <th className="px-3 py-1.5 text-right font-medium">分享</th>
                  <th className="px-3 py-1.5 text-right font-medium">播放</th>
                  <th className="px-3 py-1.5 text-right font-medium">点赞增量</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {detail.snapshots.map((snap) => (
                  <tr key={snap.captured_at}>
                    <td className="whitespace-nowrap px-3 py-1.5 text-ink-2">{formatDateTime(snap.captured_at)}</td>
                    <td className="px-3 py-1.5 text-right">{formatCount(snap.digg)}</td>
                    <td className="px-3 py-1.5 text-right">{formatCount(snap.comment_count)}</td>
                    <td className="px-3 py-1.5 text-right">{formatCount(snap.collect_count)}</td>
                    <td className="px-3 py-1.5 text-right">{formatCount(snap.share_count)}</td>
                    <td className="px-3 py-1.5 text-right">{formatCount(snap.play_count)}</td>
                    <td className="px-3 py-1.5 text-right">
                      {snap.delta_digg === null ? "—" : `${snap.delta_digg >= 0 ? "+" : ""}${formatCount(snap.delta_digg)}`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </section>

      {/* 下游入口 */}
      <section className="panel p-4">
        <h2 className="text-sm font-semibold text-ink">后续处理入口</h2>
        <p className="mt-1 text-xs text-ink-2">围绕这条作品继续做转写、拆解、评论洞察，或沉淀为灵感卡。</p>
        <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-ink-2">
          <span className="text-[11px] text-ink-3">手动采集：</span>
          <button type="button" className="btn-ghost px-2.5 py-1 text-xs" disabled={busy === "job"} onClick={() => void handleManualJob("work_detail", "详情补全")}>
            详情补全
          </button>
          <button type="button" className="btn-ghost px-2.5 py-1 text-xs" disabled={busy === "job"} onClick={() => void handleManualJob("work_snapshot", "写入快照")}>
            写入快照
          </button>
          <button type="button" className="btn-ghost px-2.5 py-1 text-xs" disabled={busy === "job"} onClick={() => void handleManualJob("work_metrics", "指标重算")}>
            指标重算
          </button>
          <Link href="/jobs" className="text-[11px] text-brand-strong underline underline-offset-2">
            前往任务中心查看进度 →
          </Link>
        </div>
        <div className="mt-3 grid gap-3 md:grid-cols-2 xl:grid-cols-4">
          <div className="rounded-lg border border-line p-3">
            <div className="flex items-center justify-between">
              <span className="text-[13px] font-medium text-ink">文案转写</span>
              <span className={clsx("chip", detail.entries.transcript.available ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-600")}>
                {detail.entries.transcript.available ? "已有转写" : "尚未转写"}
              </span>
            </div>
            <p className="mt-1.5 text-xs text-ink-3">本地 Whisper 转写视频口播文案并缓存，结果可编辑；重复触发命中缓存不重转。</p>
            <a href="#work-analysis-transcript" className="btn-ghost mt-2 inline-block px-2.5 py-1 text-xs">
              {detail.entries.transcript.available ? "查看 / 编辑文案 ↓" : "前往提取文案 ↓"}
            </a>
          </div>
          <div className="rounded-lg border border-line p-3">
            <div className="flex items-center justify-between">
              <span className="text-[13px] font-medium text-ink">爆款拆解</span>
              <span className={clsx("chip", detail.entries.analysis.available ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-600")}>
                {detail.entries.analysis.available
                  ? `${detail.entries.analysis.status === "final" ? "最终稿" : "草稿"} · ${ANALYSIS_STATUS_LABELS[detail.analysis_status] ?? detail.analysis_status}`
                  : "尚未拆解"}
              </span>
            </div>
            <p className="mt-1.5 text-xs text-ink-3">
              {detail.entries.analysis.available
                ? `模型 ${detail.entries.analysis.model ?? "—"} · Prompt ${detail.entries.analysis.prompt_version ?? "—"}`
                : "拆解维度：选题类型 / 目标人群 / 前 3 秒钩子 / 结构分段 / 可复用套路 / 风险点。"}
            </p>
            <a href="#work-analysis-breakdown" className="btn-ghost mt-2 inline-block px-2.5 py-1 text-xs">
              {detail.entries.analysis.available ? "查看 / 修订拆解 ↓" : "前往生成拆解 ↓"}
            </a>
          </div>
          <div className="rounded-lg border border-line p-3">
            <div className="flex items-center justify-between">
              <span className="text-[13px] font-medium text-ink">评论洞察</span>
              <span className={clsx("chip", detail.entries.comments.collected > 0 ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-600")}>
                {detail.entries.comments.collected > 0 ? `已采 ${formatCount(detail.entries.comments.collected)} 条` : "未采集"}
              </span>
            </div>
            <p className="mt-1.5 text-xs text-ink-3">聚类、需求清单、神评与带引用问答；未采集时可先点击「采集评论」入队。</p>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <button type="button" className="btn-primary px-2.5 py-1 text-xs" disabled={busy === "job"} onClick={() => void handleCollectComments()}>
                采集评论
              </button>
              <Link href={`/comments?work=${detail.id}`} className="btn-ghost px-2.5 py-1 text-xs">
                前往评论洞察 →
              </Link>
            </div>
          </div>
          <div className="rounded-lg border border-line p-3">
            <div className="flex items-center justify-between">
              <span className="text-[13px] font-medium text-ink">灵感卡</span>
              <span className={clsx("chip", detail.entries.inspiration ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-600")}>
                {detail.entries.inspiration ? `已生成（${detail.entries.inspiration.insight_type}）` : "尚未生成"}
              </span>
            </div>
            <p className="mt-1.5 text-xs text-ink-3">把这条作品沉淀到灵感库，保留原文摘录与来源链接，便于后续合并成选题。</p>
            <button type="button" className="btn-primary mt-2 px-2.5 py-1 text-xs" onClick={openInspirationForm}>
              + 转灵感
            </button>
          </div>
        </div>
      </section>

      {/* T5：文案转写与爆款拆解 */}
      <WorkAnalysisPanel
        workId={detail.id}
        onInspirationCreated={handleBreakdownInspiration}
        onRefreshWork={() => setReloadKey((key) => key + 1)}
      />
    </div>
  );
}
