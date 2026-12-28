"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import clsx from "clsx";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorBlock } from "@/components/ui/AsyncStates";
import {
  ApiError,
  createWorkInspiration,
  getMetricDefinitions,
  getWorkFilterOptions,
  listWorks,
  updateWorkMarks,
  type AnalysisMark,
  type InspirationCard,
  type MetricDefinitions,
  type WorkFilterOptions,
  type WorkListItem,
  type WorkListQuery,
  type WorkListResult,
  type WorkSort,
} from "@/lib/api";
import {
  ANALYSIS_MARK_LABELS,
  ANALYSIS_STATUS_LABELS,
  errorMessage,
  formatCompact,
  formatCount,
  formatDuration,
  formatRatioPercent,
  formatScore,
  formatTime,
} from "@/lib/format";

const SELECT_CLS =
  "rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-50";
const INPUT_CLS =
  "rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs text-ink placeholder:text-ink-3 outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring";

const SORT_OPTIONS: { value: WorkSort; label: string }[] = [
  { value: "publish_time", label: "发布时间" },
  { value: "first_seen_at", label: "首次发现" },
  { value: "viral_index", label: "爆款指数" },
  { value: "rising_score", label: "起飞指数" },
  { value: "engagement", label: "互动量 E" },
  { value: "interaction_rate", label: "互动率 IR" },
  { value: "digg", label: "点赞" },
  { value: "comment_count", label: "评论" },
  { value: "collect_count", label: "收藏" },
  { value: "share_count", label: "分享" },
  { value: "duration_sec", label: "时长" },
];

const PUBLISH_RANGES: { value: string; label: string; days?: number }[] = [
  { value: "", label: "不限时间" },
  { value: "3", label: "近 3 天", days: 3 },
  { value: "7", label: "近 7 天", days: 7 },
  { value: "30", label: "近 30 天", days: 30 },
  { value: "90", label: "近 90 天", days: 90 },
];

const BI_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "爆款指数不限" },
  { value: "90", label: "BI ≥ 90（爆款）" },
  { value: "95", label: "BI ≥ 95" },
  { value: "80", label: "BI ≥ 80" },
];

const DURATION_OPTIONS: { value: string; label: string; min?: number; max?: number }[] = [
  { value: "", label: "时长不限" },
  { value: "0-15", label: "≤ 15 秒", max: 15 },
  { value: "15-60", label: "15–60 秒", min: 15, max: 60 },
  { value: "60-180", label: "1–3 分钟", min: 60, max: 180 },
  { value: "180-", label: "> 3 分钟", min: 180 },
];

const MARK_OPTIONS: { value: AnalysisMark; label: string }[] = [
  { value: "none", label: "未标记" },
  { value: "pending", label: "待拆解" },
  { value: "done", label: "已拆解" },
  { value: "referenced", label: "已参考" },
];

interface FiltersState {
  q: string;
  qInput: string;
  accountId: string;
  groupId: string;
  tagId: string;
  tagMatch: "any" | "all";
  publishRange: string;
  durationRange: string;
  biRange: string;
  engagementMin: string;
  engagementMax: string;
  analysisStatus: string;
  analysisMark: string;
  isViral: boolean;
  isRising: boolean;
  isLowFanViral: boolean;
  favorite: boolean;
  hasInspiration: boolean;
  sort: WorkSort;
  order: "" | "asc" | "desc";
  view: "card" | "table";
  moreOpen: boolean;
}

const DEFAULT_FILTERS: FiltersState = {
  q: "",
  qInput: "",
  accountId: "",
  groupId: "",
  tagId: "",
  tagMatch: "any",
  publishRange: "",
  durationRange: "",
  biRange: "",
  engagementMin: "",
  engagementMax: "",
  analysisStatus: "",
  analysisMark: "",
  isViral: false,
  isRising: false,
  isLowFanViral: false,
  favorite: false,
  hasInspiration: false,
  sort: "publish_time",
  order: "",
  view: "card",
  moreOpen: false,
};

function parsePositiveNumber(raw: string): number | undefined {
  const trimmed = raw.trim();
  if (!trimmed) return undefined;
  const value = Number(trimmed);
  return Number.isFinite(value) && value >= 0 ? value : undefined;
}

function toggled<T>(list: T[], value: T): T[] {
  return list.includes(value) ? list.filter((item) => item !== value) : [...list, value];
}

function MetricBadge({ item }: { item: WorkListItem }) {
  if (item.metrics_state === "pending") {
    return (
      <span className="chip bg-slate-100 text-slate-600" title="该作品尚未完成指标计算（等待指标引擎）">
        BI 待指标
      </span>
    );
  }
  if (item.metrics_state === "insufficient" || item.viral_index === null) {
    return (
      <span className="chip bg-slate-100 text-slate-600" title="同赛道 / 同池样本不足 30 条，不输出爆款指数">
        BI 样本不足
      </span>
    );
  }
  return (
    <span
      className={clsx(
        "chip",
        item.is_viral ? "bg-rose-50 text-rose-700" : "bg-slate-100 text-slate-700",
      )}
      title={`爆款指数 BI（样本池已计算）`}
    >
      BI {formatScore(item.viral_index)}
    </span>
  );
}

function RatingFlags({ item }: { item: WorkListItem }) {
  return (
    <>
      {item.is_viral ? <span className="chip bg-rose-50 text-rose-700">爆款</span> : null}
      {item.is_rising ? (
        <span className="chip bg-amber-50 text-amber-800" title={`起飞指数 ${formatScore(item.rising_score)}`}>
          起飞中
        </span>
      ) : null}
      {item.is_low_fan_viral ? <span className="chip bg-violet-50 text-violet-700">低粉爆款</span> : null}
    </>
  );
}

function Cover({ item, className }: { item: WorkListItem; className?: string }) {
  const [broken, setBroken] = useState(false);
  if (item.cover_url && !broken) {
    return (
      // eslint-disable-next-line @next/next/no-img-element
      <img
        src={item.cover_url}
        alt={item.title || "作品封面"}
        loading="lazy"
        className={clsx("h-full w-full object-cover", className)}
        onError={() => setBroken(true)}
      />
    );
  }
  return (
    <div
      className={clsx(
        "flex h-full w-full items-center justify-center bg-gradient-to-br from-slate-100 to-slate-200 text-xs text-slate-500",
        className,
      )}
    >
      {item.work_type === "image" ? "图文" : "暂无封面"}
    </div>
  );
}

export function WorksLibrary() {
  const [filters, setFilters] = useState<FiltersState>(DEFAULT_FILTERS);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(24);
  const [reloadKey, setReloadKey] = useState(0);
  const [result, setResult] = useState<WorkListResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [options, setOptions] = useState<WorkFilterOptions>({ accounts: [], groups: [], tags: [] });
  const [notice, setNotice] = useState<{ text: string; href?: string } | null>(null);
  const [busy, setBusy] = useState<{ id: string; action: "fav" | "insp" | "mark" } | null>(null);
  const [defs, setDefs] = useState<MetricDefinitions | null>(null);
  const [defsOpen, setDefsOpen] = useState(false);
  const requestSeq = useRef(0);

  const updateFilter = useCallback(<K extends keyof FiltersState>(key: K, value: FiltersState[K]) => {
    setFilters((prev) => ({ ...prev, [key]: value }));
    setPage(1);
  }, []);

  // 筛选项联动：标签/分组变化时重新取候选范围；失效的选项自动清空
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const next = await getWorkFilterOptions({
          group: filters.groupId || undefined,
          tag: filters.tagId || undefined,
          tag_match: filters.tagMatch,
        });
        if (cancelled) return;
        setOptions(next);
        setFilters((prev) => {
          const patch: Partial<FiltersState> = {};
          if (prev.accountId && !next.accounts.some((a) => a.id === prev.accountId)) patch.accountId = "";
          if (prev.groupId && !next.groups.some((g) => g.id === prev.groupId)) patch.groupId = "";
          if (prev.tagId && !next.tags.some((t) => t.id === prev.tagId)) patch.tagId = "";
          return Object.keys(patch).length ? { ...prev, ...patch } : prev;
        });
      } catch {
        // 筛选项加载失败不阻断列表
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [filters.groupId, filters.tagId, filters.tagMatch]);

  useEffect(() => {
    if (!defsOpen || defs) return;
    let cancelled = false;
    void getMetricDefinitions()
      .then((data) => {
        if (!cancelled) setDefs(data);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [defsOpen, defs]);

  const query = useMemo<WorkListQuery>(() => {
    const range = PUBLISH_RANGES.find((item) => item.value === filters.publishRange);
    const publish_from = range?.days
      ? new Date(Date.now() - range.days * 86_400_000).toISOString()
      : undefined;
    const duration = DURATION_OPTIONS.find((item) => item.value === filters.durationRange);
    const biMin = parsePositiveNumber(filters.biRange);
    return {
      q: filters.q || undefined,
      account: filters.accountId || undefined,
      group: filters.groupId || undefined,
      tag: filters.tagId || undefined,
      tag_match: filters.tagId ? filters.tagMatch : undefined,
      publish_from,
      duration_min: duration?.min,
      duration_max: duration?.max,
      viral_min: biMin,
      engagement_min: parsePositiveNumber(filters.engagementMin),
      engagement_max: parsePositiveNumber(filters.engagementMax),
      analysis_status: filters.analysisStatus || undefined,
      analysis_mark: filters.analysisMark || undefined,
      is_viral: filters.isViral ? true : undefined,
      is_rising: filters.isRising ? true : undefined,
      is_low_fan_viral: filters.isLowFanViral ? true : undefined,
      favorite: filters.favorite ? true : undefined,
      has_inspiration: filters.hasInspiration ? true : undefined,
      sort: filters.sort,
      order: filters.order || undefined,
      page,
      page_size: pageSize,
    };
  }, [filters, page, pageSize]);

  useEffect(() => {
    const seq = ++requestSeq.current;
    setLoading(true);
    setError(null);
    listWorks(query)
      .then((data) => {
        if (seq !== requestSeq.current) return;
        setResult(data);
      })
      .catch((err: unknown) => {
        if (seq !== requestSeq.current) return;
        setError(err);
      })
      .finally(() => {
        if (seq === requestSeq.current) setLoading(false);
      });
  }, [query, reloadKey]);

  const hasActiveFilters =
    Boolean(filters.q) ||
    Boolean(filters.accountId) ||
    Boolean(filters.groupId) ||
    Boolean(filters.tagId) ||
    Boolean(filters.publishRange) ||
    Boolean(filters.durationRange) ||
    Boolean(filters.biRange) ||
    Boolean(filters.engagementMin) ||
    Boolean(filters.engagementMax) ||
    Boolean(filters.analysisStatus) ||
    Boolean(filters.analysisMark) ||
    filters.isViral ||
    filters.isRising ||
    filters.isLowFanViral ||
    filters.favorite ||
    filters.hasInspiration;

  const resetFilters = useCallback(() => {
    setFilters((prev) => ({ ...DEFAULT_FILTERS, view: prev.view, moreOpen: prev.moreOpen }));
    setPage(1);
  }, []);

  const patchItem = useCallback((id: string, patch: Partial<WorkListItem>) => {
    setResult((prev) =>
      prev ? { ...prev, items: prev.items.map((item) => (item.id === id ? { ...item, ...patch } : item)) } : prev,
    );
  }, []);

  const handleFavorite = useCallback(
    async (item: WorkListItem) => {
      setBusy({ id: item.id, action: "fav" });
      setNotice(null);
      try {
        const res = await updateWorkMarks(item.id, { is_favorited: !item.is_favorited });
        patchItem(item.id, { is_favorited: res.is_favorited });
      } catch (err) {
        setNotice({ text: `收藏操作失败：${errorMessage(err)}` });
      } finally {
        setBusy(null);
      }
    },
    [patchItem],
  );

  const handleMark = useCallback(
    async (item: WorkListItem, mark: AnalysisMark) => {
      setBusy({ id: item.id, action: "mark" });
      setNotice(null);
      try {
        const res = await updateWorkMarks(item.id, { analysis_mark: mark });
        patchItem(item.id, { analysis_mark: res.analysis_mark });
      } catch (err) {
        setNotice({ text: `标记更新失败：${errorMessage(err)}` });
      } finally {
        setBusy(null);
      }
    },
    [patchItem],
  );

  const handleInspiration = useCallback(
    async (item: WorkListItem) => {
      setBusy({ id: item.id, action: "insp" });
      setNotice(null);
      try {
        const card: InspirationCard = await createWorkInspiration(item.id, {});
        patchItem(item.id, {
          has_inspiration: true,
          inspiration_id: card.id,
          analysis_mark: card.work_marks?.analysis_mark ?? "referenced",
        });
        setNotice({
          text: card.created
            ? `已加入灵感库（${card.insight_type}），来源与摘录已自动记录`
            : "该作品已在灵感库中，未重复创建",
          href: `/inspirations?highlight=${card.id}`,
        });
      } catch (err) {
        setNotice({ text: `转灵感失败：${errorMessage(err)}` });
      } finally {
        setBusy(null);
      }
    },
    [patchItem],
  );

  const items = result?.items ?? [];
  const showInitialLoading = loading && !result;

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-ink">作品库</h1>
          <p className="mt-1 text-[13px] text-ink-2">
            对标作品检索与指标底座：按账号、分组、标签、爆款指数筛选；点开看快照曲线，值得研究的作品一键转灵感。
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            className="btn-ghost px-3 py-1.5 text-xs"
            onClick={() => setDefsOpen((open) => !open)}
            aria-expanded={defsOpen}
          >
            {defsOpen ? "收起口径说明" : "指标口径说明"}
          </button>
          <div className="flex overflow-hidden rounded-lg border border-line">
            {(["card", "table"] as const).map((view) => (
              <button
                key={view}
                type="button"
                onClick={() => updateFilter("view", view)}
                className={clsx(
                  "px-3 py-1.5 text-xs font-medium",
                  filters.view === view ? "bg-brand text-white" : "bg-surface text-ink-2 hover:bg-slate-50",
                )}
              >
                {view === "card" ? "卡片" : "表格"}
              </button>
            ))}
          </div>
        </div>
      </div>

      {defsOpen ? (
        <div className="panel p-4 text-xs leading-6 text-ink-2">
          {defs ? (
            <>
              <p className="text-[13px] font-semibold text-ink">
                指标口径 · 版本 v{defs.metric_version}
                <span className="ml-2 font-normal text-ink-3">
                  同池 = 同平台近 {defs.thresholds.pool_window_days} 天已采作品（带赛道账号取同赛道池，否则全局池）；
                  最小样本 {defs.thresholds.min_pool_sample} 条
                </span>
              </p>
              <ul className="mt-2 grid gap-1.5 md:grid-cols-2">
                {defs.definitions.map((def) => (
                  <li key={def.key}>
                    <span className="font-medium text-ink">{def.name}</span>：{def.formula}
                  </li>
                ))}
              </ul>
              <p className="mt-2 text-ink-3">
                爆款阈值 BI ≥ {defs.thresholds.viral_threshold}；低粉爆款 = 粉丝 &lt; {formatCompact(defs.thresholds.low_fan_followers)} 且 BI ≥{" "}
                {defs.thresholds.low_fan_viral_threshold}；起飞阈值 ≥ {defs.thresholds.rising_threshold}；起飞速度窗口近{" "}
                {defs.thresholds.rising_window_hours} 小时。
              </p>
            </>
          ) : (
            <p className="text-ink-3">正在加载口径说明…</p>
          )}
        </div>
      ) : null}

      {/* 筛选区 */}
      <div className="panel p-4">
        <form
          className="flex flex-wrap items-center gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            updateFilter("q", filters.qInput);
          }}
        >
          <input
            value={filters.qInput}
            onChange={(event) => setFilters((prev) => ({ ...prev, qInput: event.target.value }))}
            placeholder="搜索标题或文案关键词…"
            className={clsx(INPUT_CLS, "w-52")}
          />
          <button type="submit" className="btn-primary px-3 py-1.5 text-xs">
            搜索
          </button>
          <label className="flex items-center gap-1 text-xs text-ink-2">
            账号
            <select
              value={filters.accountId}
              onChange={(event) => updateFilter("accountId", event.target.value)}
              className={clsx(SELECT_CLS, "max-w-40")}
            >
              <option value="">全部账号</option>
              {options.accounts.map((acc) => (
                <option key={acc.id} value={acc.id}>
                  {acc.nickname}（{acc.work_count}）
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-1 text-xs text-ink-2">
            分组
            <select
              value={filters.groupId}
              onChange={(event) => updateFilter("groupId", event.target.value)}
              className={clsx(SELECT_CLS, "max-w-40")}
            >
              <option value="">全部分组</option>
              {options.groups.map((group) => (
                <option key={group.id} value={group.id}>
                  {group.name}（{group.account_count}）
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-1 text-xs text-ink-2">
            标签
            <select
              value={filters.tagId}
              onChange={(event) => updateFilter("tagId", event.target.value)}
              className={clsx(SELECT_CLS, "max-w-44")}
            >
              <option value="">全部标签</option>
              {options.tags.map((tag) => (
                <option key={tag.id} value={tag.id}>
                  {tag.name}（{tag.account_count}）
                </option>
              ))}
            </select>
          </label>
          <select
            value={filters.tagMatch}
            onChange={(event) => updateFilter("tagMatch", event.target.value as "any" | "all")}
            aria-label="标签匹配方式"
            disabled={!filters.tagId}
            className={SELECT_CLS}
          >
            <option value="any">命中任一</option>
            <option value="all">同时命中</option>
          </select>
          <select
            value={filters.publishRange}
            onChange={(event) => updateFilter("publishRange", event.target.value)}
            aria-label="发布时间范围"
            className={SELECT_CLS}
          >
            {PUBLISH_RANGES.map((range) => (
              <option key={range.value} value={range.value}>
                {range.label}
              </option>
            ))}
          </select>
          <select
            value={filters.biRange}
            onChange={(event) => updateFilter("biRange", event.target.value)}
            aria-label="爆款指数下限"
            className={SELECT_CLS}
          >
            {BI_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
          <select
            value={filters.sort}
            onChange={(event) => updateFilter("sort", event.target.value as WorkSort)}
            aria-label="排序字段"
            className={SELECT_CLS}
          >
            {SORT_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                按{option.label}
              </option>
            ))}
          </select>
          <select
            value={filters.order}
            onChange={(event) => updateFilter("order", event.target.value as FiltersState["order"])}
            aria-label="排序方向"
            className={SELECT_CLS}
          >
            <option value="">默认方向</option>
            <option value="desc">降序</option>
            <option value="asc">升序</option>
          </select>
          <select
            value={pageSize}
            onChange={(event) => {
              setPageSize(Number(event.target.value));
              setPage(1);
            }}
            aria-label="每页条数"
            className={SELECT_CLS}
          >
            {[12, 24, 48, 96].map((size) => (
              <option key={size} value={size}>
                每页 {size}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="btn-ghost px-2.5 py-1.5 text-xs"
            onClick={() => setFilters((prev) => ({ ...prev, moreOpen: !prev.moreOpen }))}
            aria-expanded={filters.moreOpen}
          >
            {filters.moreOpen ? "收起更多筛选" : "更多筛选"}
          </button>
          {hasActiveFilters ? (
            <button type="button" className="btn-ghost px-2.5 py-1.5 text-xs" onClick={resetFilters}>
              重置筛选
            </button>
          ) : null}
        </form>

        {filters.moreOpen ? (
          <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-line pt-3">
            <label className="flex items-center gap-1 text-xs text-ink-2">
              时长
              <select
                value={filters.durationRange}
                onChange={(event) => updateFilter("durationRange", event.target.value)}
                className={SELECT_CLS}
              >
                {DURATION_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex items-center gap-1 text-xs text-ink-2">
              互动量 E
              <input
                value={filters.engagementMin}
                onChange={(event) => updateFilter("engagementMin", event.target.value)}
                inputMode="numeric"
                placeholder="最小"
                className={clsx(INPUT_CLS, "w-20")}
              />
              –
              <input
                value={filters.engagementMax}
                onChange={(event) => updateFilter("engagementMax", event.target.value)}
                inputMode="numeric"
                placeholder="最大"
                className={clsx(INPUT_CLS, "w-20")}
              />
            </label>
            <label className="flex items-center gap-1 text-xs text-ink-2">
              拆解状态
              <select
                value={filters.analysisStatus}
                onChange={(event) => updateFilter("analysisStatus", event.target.value)}
                className={SELECT_CLS}
              >
                <option value="">全部</option>
                {Object.entries(ANALYSIS_STATUS_LABELS).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex items-center gap-1 text-xs text-ink-2">
              拆解标记
              <select
                value={filters.analysisMark}
                onChange={(event) => updateFilter("analysisMark", event.target.value)}
                className={SELECT_CLS}
              >
                <option value="">全部</option>
                {MARK_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
            <span className="text-[11px] text-ink-3">提示：带赛道账号走同赛道池，其余账号走全平台池；样本不足 30 条不输出 BI。</span>
          </div>
        ) : null}

        <div className="mt-3 flex flex-wrap items-center gap-2">
          {(
            [
              ["isViral", "仅爆款", "爆款（BI ≥ 90）"],
              ["isRising", "起飞中", "起飞中（起飞指数 ≥ 95）"],
              ["isLowFanViral", "低粉爆款", "低粉爆款（粉丝 < 5w 且 BI ≥ 95）"],
              ["favorite", "已收藏", "已收藏"],
              ["hasInspiration", "已入灵感", "已入灵感"],
            ] as const
          ).map(([key, label, title]) => (
            <button
              key={key}
              type="button"
              title={title}
              onClick={() => updateFilter(key, !filters[key])}
              className={clsx(
                "chip border transition-colors",
                filters[key]
                  ? "border-brand bg-brand-soft text-brand-strong"
                  : "border-line bg-surface text-ink-2 hover:bg-slate-50",
              )}
              aria-pressed={filters[key]}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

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

      {error ? (
        <ErrorBlock
          message={errorMessage(error)}
          code={error instanceof ApiError ? error.code : null}
          requestId={error instanceof ApiError ? error.requestId : null}
          action={
            <button type="button" className="btn-primary px-3 py-1.5 text-xs" onClick={() => setReloadKey((key) => key + 1)}>
              重试
            </button>
          }
        />
      ) : null}

      {showInitialLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 6 }).map((_, index) => (
            <div key={index} className="panel overflow-hidden">
              <div className="skeleton aspect-video w-full rounded-none" />
              <div className="space-y-2 p-4">
                <div className="skeleton h-4 w-4/5" />
                <div className="skeleton h-3 w-1/2" />
                <div className="skeleton h-3 w-full" />
              </div>
            </div>
          ))}
        </div>
      ) : null}

      {!showInitialLoading && result && result.total === 0 ? (
        <EmptyState
          icon="works"
          title={hasActiveFilters ? "没有符合条件的作品" : "作品库还没有数据"}
          description={
            hasActiveFilters
              ? "当前筛选组合下没有作品。可以放宽爆款指数、时间范围或清除部分筛选后重试。"
              : "先在账号池添加对标账号并等待自动采集；新作品入库后会自动出现在这里。"
          }
          action={
            hasActiveFilters ? (
              <button type="button" className="btn-primary px-3.5 py-2 text-sm" onClick={resetFilters}>
                清空筛选条件
              </button>
            ) : (
              <Link href="/accounts" className="btn-primary px-3.5 py-2 text-sm">
                前往账号池
              </Link>
            )
          }
        />
      ) : null}

      {!showInitialLoading && result && result.total > 0 ? (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-ink-2">
            <span>
              共 <span className="font-semibold text-ink">{formatCount(result.total)}</span> 条作品 · 第 {result.page} /{" "}
              {result.pages} 页
              {loading ? <span className="ml-2 text-ink-3">刷新中…</span> : null}
            </span>
            <span className="text-ink-3">
              排序：{SORT_OPTIONS.find((option) => option.value === result.sort)?.label ?? result.sort}（
              {result.order === "asc" ? "升序" : "降序"}）
            </span>
          </div>

          {filters.view === "card" ? (
            <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
              {items.map((item) => {
                const favBusy = busy?.id === item.id && busy.action === "fav";
                const inspBusy = busy?.id === item.id && busy.action === "insp";
                return (
                  <article key={item.id} className="panel flex flex-col overflow-hidden">
                    <div className="relative aspect-video w-full overflow-hidden bg-slate-100">
                      <Link href={`/works/${item.id}`} className="block h-full w-full" aria-label={item.title || "查看作品详情"}>
                        <Cover item={item} className="transition-transform duration-200 hover:scale-[1.02]" />
                      </Link>
                      <div className="absolute left-2 top-2 flex flex-wrap gap-1">
                        <MetricBadge item={item} />
                        <RatingFlags item={item} />
                      </div>
                      <button
                        type="button"
                        onClick={() => void handleFavorite(item)}
                        disabled={favBusy}
                        aria-label={item.is_favorited ? "取消收藏" : "收藏"}
                        title={item.is_favorited ? "取消收藏" : "收藏"}
                        className={clsx(
                          "absolute right-2 top-2 flex h-8 w-8 items-center justify-center rounded-full text-base shadow-sm transition-colors",
                          item.is_favorited ? "bg-amber-400 text-white" : "bg-white/90 text-slate-500 hover:text-amber-500",
                        )}
                      >
                        {item.is_favorited ? "★" : "☆"}
                      </button>
                      {item.duration_sec !== null ? (
                        <span className="absolute bottom-2 right-2 rounded bg-black/60 px-1.5 py-0.5 text-[11px] text-white">
                          {formatDuration(item.duration_sec)}
                        </span>
                      ) : null}
                    </div>

                    <div className="flex flex-1 flex-col gap-2 p-3.5">
                      <Link
                        href={`/works/${item.id}`}
                        className="line-clamp-2 text-sm font-semibold leading-5 text-ink hover:text-brand-strong"
                        title={item.title || item.description || "未命名作品"}
                      >
                        {item.title || item.description || "（无标题）"}
                      </Link>
                      {item.source === "import" || item.source === "manual" ? (
                        <span
                          className={clsx(
                            "chip w-fit",
                            item.source === "import" ? "bg-sky-50 text-sky-700" : "bg-slate-100 text-slate-700",
                          )}
                          title={item.source === "import" ? "来源：批量导入（CSV / Excel）" : "来源：手动录入"}
                        >
                          {item.source === "import" ? "导入" : "手动"}
                        </span>
                      ) : null}
                      {item.description && item.description !== item.title ? (
                        <p className="line-clamp-2 text-xs leading-5 text-ink-2">{item.description}</p>
                      ) : null}

                      <div className="flex items-center justify-between gap-2 text-xs text-ink-2">
                        <span className="truncate" title={item.author.nickname ?? undefined}>
                          {item.author.nickname ?? "未知作者"}
                          {item.author.followers !== null ? (
                            <span className="ml-1 text-ink-3">· {formatCompact(item.author.followers)} 粉</span>
                          ) : null}
                        </span>
                        <span className="shrink-0 text-ink-3">{formatTime(item.publish_time)}</span>
                      </div>

                      <div className="grid grid-cols-3 gap-1.5 rounded-lg bg-surface-2/70 px-2 py-2 text-center">
                        <div>
                          <div className="text-[10px] text-ink-3">互动量 E</div>
                          <div className="text-[13px] font-semibold text-ink">{formatCompact(item.engagement)}</div>
                        </div>
                        <div>
                          <div className="text-[10px] text-ink-3">互动率 IR</div>
                          <div className="text-[13px] font-semibold text-ink">{formatRatioPercent(item.interaction_rate)}</div>
                        </div>
                        <div>
                          <div className="text-[10px] text-ink-3">起飞指数</div>
                          <div className="text-[13px] font-semibold text-ink">{formatScore(item.rising_score)}</div>
                        </div>
                      </div>

                      <div className="flex items-center gap-3 text-[11px] text-ink-2">
                        <span>赞 {formatCompact(item.digg)}</span>
                        <span>评 {formatCompact(item.comment_count)}</span>
                        <span>藏 {formatCompact(item.collect_count)}</span>
                        <span>转 {formatCompact(item.share_count)}</span>
                      </div>

                      <div className="mt-auto flex items-center justify-between gap-2 pt-1">
                        <div className="flex min-w-0 flex-wrap items-center gap-1">
                          {item.analysis_mark !== "none" ? (
                            <span className="chip bg-emerald-50 text-emerald-700">{ANALYSIS_MARK_LABELS[item.analysis_mark]}</span>
                          ) : null}
                          {item.has_inspiration ? <span className="chip bg-brand-soft text-brand-strong">已入灵感</span> : null}
                        </div>
                        <div className="flex shrink-0 items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => void handleInspiration(item)}
                            disabled={inspBusy}
                            className="btn-primary px-2.5 py-1 text-xs disabled:opacity-60"
                            title="从该作品创建 source_type=work 的灵感卡"
                          >
                            {inspBusy ? "处理中…" : item.has_inspiration ? "再转灵感" : "+ 灵感"}
                          </button>
                          <Link href={`/works/${item.id}`} className="btn-ghost px-2 py-1 text-xs">
                            详情
                          </Link>
                        </div>
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          ) : (
            <div className="overflow-x-auto rounded-xl border border-line bg-surface">
              <table className="w-full min-w-[1180px] text-left text-[13px]">
                <thead className="bg-surface-2/60 text-xs text-ink-2">
                  <tr>
                    <th className="px-3 py-2 font-medium">作品</th>
                    <th className="px-3 py-2 font-medium">作者</th>
                    <th className="px-3 py-2 font-medium">发布时间</th>
                    <th className="px-3 py-2 text-right font-medium">时长</th>
                    <th className="px-3 py-2 text-right font-medium">赞 / 评 / 藏 / 转</th>
                    <th className="px-3 py-2 text-right font-medium">E</th>
                    <th className="px-3 py-2 text-right font-medium">IR</th>
                    <th className="px-3 py-2 text-right font-medium">BI</th>
                    <th className="px-3 py-2 text-right font-medium">起飞</th>
                    <th className="px-3 py-2 font-medium">拆解标记</th>
                    <th className="px-3 py-2 font-medium">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {items.map((item) => (
                    <tr key={item.id} className="align-middle hover:bg-surface-2/40">
                      <td className="max-w-72 px-3 py-2.5">
                        <div className="flex items-center gap-2.5">
                          <Link
                            href={`/works/${item.id}`}
                            className="block h-12 w-16 shrink-0 overflow-hidden rounded-md bg-slate-100"
                          >
                            <Cover item={item} />
                          </Link>
                          <div className="min-w-0">
                            <Link
                              href={`/works/${item.id}`}
                              className="line-clamp-2 font-medium text-ink hover:text-brand-strong"
                              title={item.title || item.description || undefined}
                            >
                              {item.title || item.description || "（无标题）"}
                            </Link>
                            <div className="mt-1 flex flex-wrap gap-1">
                              <MetricBadge item={item} />
                              <RatingFlags item={item} />
                              {item.has_inspiration ? <span className="chip bg-brand-soft text-brand-strong">已入灵感</span> : null}
                              {item.source === "import" ? <span className="chip bg-sky-50 text-sky-700">导入</span> : null}
                              {item.source === "manual" ? <span className="chip bg-slate-100 text-slate-700">手动</span> : null}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="max-w-28 truncate text-ink" title={item.author.nickname ?? undefined}>
                          {item.author.nickname ?? "—"}
                        </div>
                        <div className="text-[11px] text-ink-3">
                          {item.author.followers !== null ? `${formatCompact(item.author.followers)} 粉` : "粉丝未知"}
                        </div>
                      </td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-ink-2">{formatTime(item.publish_time)}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right text-ink-2">{formatDuration(item.duration_sec)}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right text-ink-2">
                        {formatCompact(item.digg)} / {formatCompact(item.comment_count)} / {formatCompact(item.collect_count)} /{" "}
                        {formatCompact(item.share_count)}
                      </td>
                      <td className="px-3 py-2.5 text-right font-medium text-ink">{formatCompact(item.engagement)}</td>
                      <td className="px-3 py-2.5 text-right text-ink-2">{formatRatioPercent(item.interaction_rate)}</td>
                      <td className="px-3 py-2.5 text-right font-semibold text-ink">{formatScore(item.viral_index)}</td>
                      <td className="px-3 py-2.5 text-right text-ink-2">{formatScore(item.rising_score)}</td>
                      <td className="px-3 py-2.5">
                        <select
                          value={item.analysis_mark}
                          disabled={busy?.id === item.id && busy.action === "mark"}
                          onChange={(event) => void handleMark(item, event.target.value as AnalysisMark)}
                          aria-label="拆解标记"
                          className={clsx(SELECT_CLS, "py-1")}
                        >
                          {MARK_OPTIONS.map((option) => (
                            <option key={option.value} value={option.value}>
                              {option.label}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td className="whitespace-nowrap px-3 py-2.5">
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => void handleFavorite(item)}
                            disabled={busy?.id === item.id && busy.action === "fav"}
                            title={item.is_favorited ? "取消收藏" : "收藏"}
                            className={clsx(
                              "rounded-md border px-2 py-1 text-xs",
                              item.is_favorited
                                ? "border-amber-300 bg-amber-50 text-amber-700"
                                : "border-line text-ink-2 hover:bg-slate-50",
                            )}
                          >
                            {item.is_favorited ? "★ 已收藏" : "☆ 收藏"}
                          </button>
                          <button
                            type="button"
                            onClick={() => void handleInspiration(item)}
                            disabled={busy?.id === item.id && busy.action === "insp"}
                            className="btn-primary px-2 py-1 text-xs disabled:opacity-60"
                          >
                            {busy?.id === item.id && busy.action === "insp" ? "…" : "+ 灵感"}
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {result.pages > 1 ? (
            <div className="flex items-center justify-center gap-3 text-xs text-ink-2">
              <button
                type="button"
                className="btn-ghost px-3 py-1.5 text-xs disabled:opacity-40"
                disabled={page <= 1 || loading}
                onClick={() => setPage((current) => Math.max(1, current - 1))}
              >
                上一页
              </button>
              <span>
                第 {result.page} / {result.pages} 页
              </span>
              <button
                type="button"
                className="btn-ghost px-3 py-1.5 text-xs disabled:opacity-40"
                disabled={page >= result.pages || loading}
                onClick={() => setPage((current) => Math.min(result.pages, current + 1))}
              >
                下一页
              </button>
            </div>
          ) : null}
        </>
      ) : null}
    </div>
  );
}
