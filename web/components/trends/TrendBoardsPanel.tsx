"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import clsx from "clsx";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorBlock } from "@/components/ui/AsyncStates";
import {
  ApiError,
  createWorkInspiration,
  getTrendBoard,
  getTrendBoardOptions,
  type TrendBoardItem,
  type TrendBoardMeta,
  type TrendBoardOptions,
  type TrendBoardResult,
  type TrendBoardType,
} from "@/lib/api";
import {
  errorMessage,
  formatCompact,
  formatDuration,
  formatRatioPercent,
  formatScore,
  formatTime,
} from "@/lib/format";

const SELECT_CLS =
  "rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring";

const FALLBACK_BOARDS: TrendBoardMeta[] = [
  { type: "rising", title: "起飞榜", short: "起飞", description: "近 48 小时内起飞指数 ≥ 95 的作品，按起飞指数降序。", criteria: "" },
  { type: "low_fan_viral", title: "低粉爆款榜", short: "低粉爆款", description: "作者粉丝数 < 5w 且爆款指数 ≥ 95 的作品，按爆款指数降序。", criteria: "" },
  { type: "high_interaction", title: "高互动榜", short: "高互动", description: "按互动率 IR 降序，限定最小互动量门槛，适合发掘小账号的大爆款。", criteria: "" },
  { type: "top_comments", title: "神评榜", short: "神评", description: "进入评论总点赞前列的主评论及其所属作品。", criteria: "" },
];

function BoardCover({ item }: { item: TrendBoardItem }) {
  const [broken, setBroken] = useState(false);
  const work = item.work;
  if (work.cover_url && !broken) {
    return (
      // eslint-disable-next-line @next/next/no-img-element
      <img
        src={work.cover_url}
        alt={work.title || "作品封面"}
        loading="lazy"
        className="h-full w-full object-cover transition-transform duration-200 hover:scale-[1.02]"
        onError={() => setBroken(true)}
      />
    );
  }
  return (
    <div className="flex h-full w-full items-center justify-center bg-gradient-to-br from-slate-100 to-slate-200 text-xs text-slate-500">
      {item.kind === "comment" ? "神评所属作品 · 暂无封面" : work.work_type === "image" ? "图文" : "暂无封面"}
    </div>
  );
}

function metricBadge(board: TrendBoardType, item: TrendBoardItem): { label: string; className: string } {
  const work = item.work;
  if (board === "rising") {
    return { label: `起飞指数 ${formatScore(work.rising_score)}`, className: "border-amber-200 bg-amber-50 text-amber-800" };
  }
  if (board === "low_fan_viral") {
    return { label: `BI ${formatScore(work.viral_index)}`, className: "border-rose-200 bg-rose-50 text-rose-700" };
  }
  if (board === "high_interaction") {
    return { label: `IR ${formatRatioPercent(work.interaction_rate)}`, className: "border-emerald-200 bg-emerald-50 text-emerald-700" };
  }
  return {
    label: item.comment ? `神评赞 ${formatCompact(item.comment.digg_count)}` : "神评",
    className: "border-brand/30 bg-brand-soft text-brand-strong",
  };
}

function MiniMetric({ label, value }: { label: string; value: string }) {
  return (
    <div className="text-center">
      <div className="text-[10px] text-ink-3">{label}</div>
      <div className="text-[13px] font-semibold text-ink">{value}</div>
    </div>
  );
}

export function TrendBoardsPanel() {
  const [options, setOptions] = useState<TrendBoardOptions | null>(null);
  const [board, setBoard] = useState<TrendBoardType>("rising");
  const [trackId, setTrackId] = useState("");
  const [groupId, setGroupId] = useState("");
  const [limit, setLimit] = useState(50);
  const [result, setResult] = useState<TrendBoardResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [notice, setNotice] = useState<{ text: string; href?: string } | null>(null);
  const [inspired, setInspired] = useState<Record<string, string>>({});
  const [busyInspId, setBusyInspId] = useState<string | null>(null);
  const seqRef = useRef(0);

  useEffect(() => {
    let cancelled = false;
    void getTrendBoardOptions()
      .then((data) => {
        if (!cancelled) setOptions(data);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  // 深链：/trends?board=top_comments 直接打开对应榜单（仅客户端执行，SSR 安全）
  useEffect(() => {
    const raw = new URLSearchParams(window.location.search).get("board");
    if (raw && FALLBACK_BOARDS.some((item) => item.type === raw)) {
      setBoard(raw as TrendBoardType);
    }
  }, []);

  const selectBoard = useCallback((next: TrendBoardType) => {
    setBoard(next);
    const url = new URL(window.location.href);
    url.searchParams.set("board", next);
    window.history.replaceState(null, "", url);
  }, []);

  useEffect(() => {
    const seq = ++seqRef.current;
    setLoading(true);
    setError(null);
    getTrendBoard(board, {
      track: trackId || undefined,
      group: groupId || undefined,
      limit,
    })
      .then((data) => {
        if (seq !== seqRef.current) return;
        setResult(data);
      })
      .catch((err: unknown) => {
        if (seq !== seqRef.current) return;
        setError(err);
      })
      .finally(() => {
        if (seq === seqRef.current) setLoading(false);
      });
  }, [board, trackId, groupId, limit, reloadKey]);

  const boards = useMemo(() => options?.boards ?? FALLBACK_BOARDS, [options]);
  const activeMeta = boards.find((item) => item.type === board) ?? boards[0];
  const hasScopeFilter = Boolean(trackId || groupId);

  const clearScope = useCallback(() => {
    setTrackId("");
    setGroupId("");
  }, []);

  const handleWorkInspiration = useCallback(async (work: TrendBoardItem["work"]) => {
    setBusyInspId(work.id);
    setNotice(null);
    try {
      const card = await createWorkInspiration(work.id, {});
      setInspired((prev) => ({ ...prev, [work.id]: card.id }));
      setResult((prev) =>
        prev
          ? {
              ...prev,
              items: prev.items.map((item) =>
                item.work.id === work.id
                  ? {
                      ...item,
                      work: {
                        ...item.work,
                        has_inspiration: true,
                        inspiration_id: card.id,
                        analysis_mark: card.work_marks?.analysis_mark ?? item.work.analysis_mark,
                      },
                    }
                  : item,
              ),
            }
          : prev,
      );
      setNotice({
        text: card.created
          ? `已将作品「${work.title || "未命名作品"}」转为灵感卡（source_type=work，摘录取作品文案，并回填拆解标记为已参考）`
          : "该作品对应类型的灵感卡已存在，未重复创建（已返回已有卡片）",
        href: `/inspirations?highlight=${card.id}`,
      });
    } catch (err) {
      setNotice({ text: `转灵感失败：${errorMessage(err)}` });
    } finally {
      setBusyInspId(null);
    }
  }, []);

  const items = result?.items ?? [];
  const showInitialLoading = loading && !result;

  const emptyDescription = useMemo(() => {
    if (hasScopeFilter) {
      return "当前赛道 / 分组下没有符合该榜口径的条目。可以清空筛选查看全部，或换一个分组再试。";
    }
    if (board === "top_comments") {
      return "神评榜依赖评论采集：目前还没有符合「主评论、非作者回复、点赞 ≥ 50 且 ≥ 作品点赞 × 5%」的评论。可先到作品库挑选高价值作品；评论采集上线后神评会自动进入榜单。";
    }
    return "还没有符合该榜口径的作品。先去账号池添加对标账号，等作品发现、详情与指标任务完成后，符合条件的作品会自动出现在这里。";
  }, [board, hasScopeFilter]);

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-ink">自建榜 · 同赛道</h1>
          <p className="mt-1 text-[13px] text-ink-2">
            基于已采作品与指标实时计算：起飞榜、低粉爆款榜、高互动榜、神评榜；支持按赛道、分组筛选，卡片指标与作品库同源。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-1 text-xs text-ink-2">
            赛道
            <select
              value={trackId}
              onChange={(event) => setTrackId(event.target.value)}
              className={clsx(SELECT_CLS, "max-w-40")}
              aria-label="按赛道筛选"
            >
              <option value="">全部赛道</option>
              {(options?.tracks ?? []).map((track) => (
                <option key={track.id} value={track.id}>
                  {track.name}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-1 text-xs text-ink-2">
            分组
            <select
              value={groupId}
              onChange={(event) => setGroupId(event.target.value)}
              className={clsx(SELECT_CLS, "max-w-40")}
              aria-label="按分组筛选"
            >
              <option value="">全部分组</option>
              {(options?.groups ?? []).map((group) => (
                <option key={group.id} value={group.id}>
                  {group.name}
                </option>
              ))}
            </select>
          </label>
          <select
            value={limit}
            onChange={(event) => setLimit(Number(event.target.value))}
            className={SELECT_CLS}
            aria-label="每榜条数"
          >
            {[20, 50, 100].map((size) => (
              <option key={size} value={size}>
                前 {size} 条
              </option>
            ))}
          </select>
          <button type="button" className="btn-ghost px-3 py-1.5 text-xs" onClick={() => setReloadKey((key) => key + 1)} disabled={loading}>
            {loading ? "刷新中…" : "刷新"}
          </button>
          {hasScopeFilter ? (
            <button type="button" className="btn-ghost px-2.5 py-1.5 text-xs" onClick={clearScope}>
              清空筛选
            </button>
          ) : null}
        </div>
      </div>

      {notice ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-brand/30 bg-brand-soft/60 px-3 py-2 text-[13px] text-brand-strong">
          <span>{notice.text}</span>
          <span className="flex shrink-0 items-center gap-3">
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

      {/* 榜单切换 */}
      <div className="flex flex-wrap gap-1.5">
        {boards.map((meta) => (
          <button
            key={meta.type}
            type="button"
            onClick={() => selectBoard(meta.type)}
            className={clsx(
              "rounded-lg border px-3.5 py-2 text-sm font-medium transition-colors",
              board === meta.type
                ? "border-brand bg-brand text-white"
                : "border-line bg-surface text-ink-2 hover:bg-slate-50",
            )}
            aria-pressed={board === meta.type}
          >
            {meta.title}
          </button>
        ))}
      </div>

      {activeMeta ? (
        <div className="panel p-4 text-xs leading-6 text-ink-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[13px] font-semibold text-ink">{activeMeta.title}</span>
            {result ? (
              <span className="text-ink-3">
                共 <span className="font-semibold text-ink">{result.total}</span> 条符合口径
                {trackId ? " · 已按赛道筛选" : ""}
                {groupId ? " · 已按分组筛选" : ""}
                {result.total > result.items.length ? ` · 展示前 ${result.items.length} 条` : ""}
              </span>
            ) : null}
          </div>
          <p className="mt-1">{activeMeta.description}</p>
          {activeMeta.criteria ? <p className="mt-0.5 text-ink-3">口径：{activeMeta.criteria}</p> : null}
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
                <div className="skeleton h-10 w-full" />
              </div>
            </div>
          ))}
        </div>
      ) : null}

      {!showInitialLoading && result && result.total === 0 ? (
        <EmptyState
          icon="trends"
          title={`${result.title}暂无符合条件的内容`}
          description={emptyDescription}
          action={
            hasScopeFilter ? (
              <button type="button" className="btn-primary px-3.5 py-2 text-sm" onClick={clearScope}>
                查看全部赛道
              </button>
            ) : (
              <Link href={board === "top_comments" ? "/works" : "/accounts"} className="btn-primary px-3.5 py-2 text-sm">
                {board === "top_comments" ? "前往作品库" : "前往账号池"}
              </Link>
            )
          }
        />
      ) : null}

      {!showInitialLoading && result && result.total > 0 ? (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {items.map((item) => {
            const work = item.work;
            const badge = metricBadge(board, item);
            return (
              <article key={`${board}-${item.rank}-${work.id}-${item.comment?.id ?? ""}`} className="panel flex flex-col overflow-hidden">
                <div className="relative aspect-video w-full overflow-hidden bg-slate-100">
                  <Link href={`/works/${work.id}`} className="block h-full w-full" aria-label={work.title || "查看作品详情"}>
                    <BoardCover item={item} />
                  </Link>
                  <span
                    className={clsx(
                      "absolute left-2 top-2 inline-flex h-6 min-w-6 items-center justify-center rounded-md px-1.5 text-xs font-bold shadow-sm",
                      item.rank <= 3 ? "bg-amber-400 text-white" : "bg-white/90 text-slate-600",
                    )}
                    title={`当前榜单第 ${item.rank} 名`}
                  >
                    #{item.rank}
                  </span>
                  <span className={clsx("absolute right-2 top-2 chip border", badge.className)}>{badge.label}</span>
                  {work.duration_sec !== null ? (
                    <span className="absolute bottom-2 right-2 rounded bg-black/60 px-1.5 py-0.5 text-[11px] text-white">
                      {formatDuration(work.duration_sec)}
                    </span>
                  ) : null}
                </div>

                <div className="flex flex-1 flex-col gap-2 p-3.5">
                  {item.kind === "comment" && item.comment ? (
                    <div className="rounded-lg border border-brand/20 bg-brand-soft/40 p-2.5">
                      <div className="flex items-center justify-between gap-2 text-[11px] text-brand-strong">
                        <span className="truncate">神评 · {item.comment.author_name ?? "匿名用户"}</span>
                        <span className="shrink-0">
                          {formatCompact(item.comment.digg_count)} 赞
                          {item.comment.ratio_to_work_digg !== null
                            ? ` · 占作品赞 ${(item.comment.ratio_to_work_digg * 100).toFixed(1)}%`
                            : ""}
                        </span>
                      </div>
                      <p className="mt-1 line-clamp-3 text-[13px] leading-5 text-ink" title={item.comment.content}>
                        {item.comment.content}
                      </p>
                    </div>
                  ) : null}

                  <Link
                    href={`/works/${work.id}`}
                    className="line-clamp-2 text-sm font-semibold leading-5 text-ink hover:text-brand-strong"
                    title={work.title || work.description || "未命名作品"}
                  >
                    {work.title || work.description || "（无标题）"}
                  </Link>

                  <div className="flex items-center justify-between gap-2 text-xs text-ink-2">
                    <span className="truncate" title={work.author.nickname ?? undefined}>
                      {work.author.nickname ?? "未知作者"}
                      {work.author.followers !== null ? (
                        <span className="ml-1 text-ink-3">· {formatCompact(work.author.followers)} 粉</span>
                      ) : null}
                    </span>
                    <span className="shrink-0 text-ink-3">{formatTime(work.publish_time)}</span>
                  </div>

                  {work.tags.length ? (
                    <div className="flex flex-wrap gap-1">
                      {work.tags.slice(0, 4).map((tag) => (
                        <span
                          key={tag.id}
                          className={clsx(
                            "chip max-w-full truncate",
                            tag.kind === "system" ? "bg-slate-100 text-slate-700" : "bg-brand-soft text-brand-strong",
                          )}
                          title={tag.category ? `${tag.category} · ${tag.name}` : tag.name}
                        >
                          {tag.name}
                        </span>
                      ))}
                      {work.tags.length > 4 ? <span className="text-[11px] text-ink-3">+{work.tags.length - 4}</span> : null}
                    </div>
                  ) : null}

                  <div className="grid grid-cols-4 gap-1 rounded-lg bg-surface-2/70 px-1.5 py-2">
                    <MiniMetric label="互动量 E" value={formatCompact(work.engagement)} />
                    <MiniMetric label="互动率 IR" value={formatRatioPercent(work.interaction_rate)} />
                    <MiniMetric label="爆款指数 BI" value={formatScore(work.viral_index)} />
                    <MiniMetric label="起飞指数" value={formatScore(work.rising_score)} />
                  </div>

                  <div className="flex items-center gap-3 text-[11px] text-ink-2">
                    <span>赞 {formatCompact(work.digg)}</span>
                    <span>评 {formatCompact(work.comment_count)}</span>
                    <span>藏 {formatCompact(work.collect_count)}</span>
                    <span>转 {formatCompact(work.share_count)}</span>
                  </div>

                  <div className="mt-auto flex items-center justify-between gap-2 pt-1">
                    <div className="flex min-w-0 flex-wrap items-center gap-1">
                      {work.is_viral ? <span className="chip bg-rose-50 text-rose-700">爆款</span> : null}
                      {work.is_rising ? <span className="chip bg-amber-50 text-amber-800">起飞中</span> : null}
                      {work.is_low_fan_viral ? <span className="chip bg-violet-50 text-violet-700">低粉爆款</span> : null}
                      {work.has_inspiration ? <span className="chip bg-brand-soft text-brand-strong">已入灵感</span> : null}
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      {item.kind === "comment" ? (
                        <Link href={`/comments?work=${work.id}`} className="btn-primary px-2.5 py-1 text-xs">
                          评论洞察
                        </Link>
                      ) : null}
                      {inspired[work.id] ? (
                        <Link href={`/inspirations?highlight=${inspired[work.id]}`} className="btn-ghost px-2 py-1 text-xs">
                          查看灵感
                        </Link>
                      ) : (
                        <button
                          type="button"
                          onClick={() => void handleWorkInspiration(work)}
                          disabled={busyInspId === work.id}
                          className="btn-primary px-2.5 py-1 text-xs disabled:opacity-60"
                          title="将该作品写入灵感库（source_type=work，摘录取作品文案）"
                        >
                          {busyInspId === work.id ? "处理中…" : "＋ 灵感"}
                        </button>
                      )}
                      <Link href={`/works/${work.id}`} className={clsx(item.kind === "comment" ? "btn-ghost px-2 py-1 text-xs" : "btn-ghost px-2 py-1 text-xs")}>
                        作品详情
                      </Link>
                    </div>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      ) : null}

      {result ? (
        <p className="text-right text-[11px] text-ink-3">
          榜单为实时查询（不物化），口径版本与指标引擎一致；生成时间 {formatTime(result.generated_at)}
        </p>
      ) : null}
    </div>
  );
}
