"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import clsx from "clsx";
import { ErrorBlock, LoadingBlock } from "@/components/ui/AsyncStates";
import {
  demandClusterToInspiration,
  getDemandAggregate,
  getDemandTrend,
  getKeywordsConfig,
  type DemandAggregateResult,
  type DemandCluster,
  type DemandTrendResult,
  type TrackKeywordItem,
} from "@/lib/api";
import { errorMessage } from "@/lib/format";

const DAY_OPTIONS = [7, 30, 90] as const;
const TYPE_BADGE: Record<string, string> = {
  tutorial: "bg-sky-50 text-sky-700 border-sky-200",
  link: "bg-emerald-50 text-emerald-700 border-emerald-200",
  review: "bg-violet-50 text-violet-700 border-violet-200",
  same_style: "bg-amber-50 text-amber-700 border-amber-200",
  reason: "bg-rose-50 text-rose-700 border-rose-200",
  other: "bg-slate-50 text-slate-700 border-slate-200",
};

function shortWeek(weekStart: string): string {
  return weekStart.slice(5);
}

export function DemandBoard() {
  const [tracks, setTracks] = useState<TrackKeywordItem[]>([]);
  const [trackId, setTrackId] = useState("");
  const [days, setDays] = useState<number>(30);
  const [data, setData] = useState<DemandAggregateResult | null>(null);
  const [trend, setTrend] = useState<DemandTrendResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [reloadTick, setReloadTick] = useState(0);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ text: string; tone: "ok" | "error"; href?: string } | null>(null);

  useEffect(() => {
    let cancelled = false;
    getKeywordsConfig()
      .then((config) => {
        if (!cancelled) setTracks(config.tracks ?? []);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    const track = trackId || undefined;
    Promise.all([
      getDemandAggregate({ track_id: track, days, limit: 20 }),
      getDemandTrend({ track_id: track, weeks: 8 }),
    ])
      .then(([aggregate, trendResult]) => {
        if (cancelled) return;
        setData(aggregate);
        setTrend(trendResult);
      })
      .catch((err) => {
        if (!cancelled) setError(err);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [trackId, days, reloadTick]);

  const maxWeekTotal = useMemo(() => {
    if (!trend) return 0;
    return Math.max(1, ...trend.weeks.map((week) => week.total));
  }, [trend]);

  const convertToInspiration = useCallback(
    async (cluster: DemandCluster) => {
      const key = `${cluster.demand_type}:${cluster.label}`;
      const commentId = cluster.sample_comment_ids[0] ?? cluster.sample_comments[0]?.comment_id;
      if (!commentId) {
        setNotice({ text: "该需求簇没有关联评论，无法转为评论来源灵感卡。", tone: "error" });
        return;
      }
      setBusyKey(key);
      setNotice(null);
      try {
        const result = await demandClusterToInspiration({
          comment_id: commentId,
          demand_text: cluster.label,
          track_id: trackId || undefined,
        });
        setNotice({
          text: result.created
            ? `已转为灵感卡：「${cluster.label}」`
            : `灵感卡已存在，复用已有卡片：「${cluster.label}」`,
          tone: "ok",
          href: `/inspirations?highlight=${encodeURIComponent(result.inspiration.id)}`,
        });
      } catch (err) {
        setNotice({ text: errorMessage(err), tone: "error" });
      } finally {
        setBusyKey(null);
      }
    },
    [trackId],
  );

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-ink">需求榜</h1>
          <p className="mt-1 text-[13px] text-ink-2">
            跨作品聚合评论区需求：同类型内相似需求自动成簇，查看提及次数、涉及作品与近 8 周趋势，一键转灵感。
          </p>
        </div>
        <button
          type="button"
          onClick={() => setReloadTick((tick) => tick + 1)}
          className="rounded-lg border border-line bg-surface px-3 py-1.5 text-xs font-medium text-ink-2 hover:border-brand hover:text-brand"
        >
          刷新
        </button>
      </div>

      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-line bg-surface px-4 py-3">
        <label className="flex items-center gap-2 text-xs text-ink-2">
          <span>赛道</span>
          <select
            value={trackId}
            onChange={(event) => setTrackId(event.target.value)}
            className="rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
          >
            <option value="">全部赛道</option>
            {tracks.map((track) => (
              <option key={track.id} value={track.id}>
                {track.name}
              </option>
            ))}
          </select>
        </label>
        <div className="flex items-center gap-1 rounded-lg border border-line bg-surface p-1">
          {DAY_OPTIONS.map((option) => (
            <button
              key={option}
              type="button"
              onClick={() => setDays(option)}
              aria-pressed={days === option}
              className={clsx(
                "rounded-md px-2.5 py-1 text-xs font-medium transition-colors",
                days === option ? "bg-brand text-white" : "text-ink-2 hover:bg-slate-50",
              )}
            >
              近 {option} 天
            </button>
          ))}
        </div>
        {data ? (
          <div className="ml-auto flex flex-wrap items-center gap-3 text-xs text-ink-2">
            <span>需求条目 <b className="tabular-nums text-ink">{data.totals.demands}</b></span>
            <span>涉及作品 <b className="tabular-nums text-ink">{data.totals.works}</b></span>
            <span>需求簇 <b className="tabular-nums text-ink">{data.totals.clusters}</b></span>
          </div>
        ) : null}
      </div>

      {notice ? (
        <div
          className={clsx(
            "flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-xs",
            notice.tone === "error"
              ? "border-rose-200 bg-rose-50/70 text-rose-700"
              : "border-brand/30 bg-brand-soft/50 text-brand-strong",
          )}
        >
          <span>
            {notice.text}
            {notice.href ? (
              <Link href={notice.href} className="ml-2 underline underline-offset-2">
                查看
              </Link>
            ) : null}
          </span>
          <button type="button" className="text-ink-2 hover:text-ink" onClick={() => setNotice(null)}>
            关闭
          </button>
        </div>
      ) : null}

      {trend ? (
        <div className="rounded-xl border border-line bg-surface p-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-ink">近 8 周需求趋势</h2>
            {trackId ? <span className="text-[11px] text-ink-3">仅统计所选赛道</span> : null}
          </div>
          <div className="mt-3 flex items-end gap-2">
            {trend.weeks.map((week) => (
              <div key={week.week_start} className="flex flex-1 flex-col items-center gap-1">
                <span className="text-[10px] tabular-nums text-ink-2">{week.total}</span>
                <div className="flex h-16 w-full items-end rounded-md bg-slate-100">
                  <div
                    className="w-full rounded-md bg-brand/70"
                    style={{ height: `${Math.max(week.total ? 8 : 2, Math.round((week.total / maxWeekTotal) * 100))}%` }}
                    title={`${week.week_start} 起这一周：${week.total} 条需求`}
                  />
                </div>
                <span className="text-[10px] text-ink-3">{shortWeek(week.week_start)}</span>
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {error ? (
        <ErrorBlock
          message={errorMessage(error)}
          action={
            <button
              type="button"
              onClick={() => setReloadTick((tick) => tick + 1)}
              className="rounded-lg border border-rose-300 bg-white px-3 py-1.5 text-xs text-rose-700"
            >
              重试
            </button>
          }
        />
      ) : loading ? (
        <LoadingBlock rows={5} className="rounded-xl border border-line bg-surface p-5" />
      ) : !data || data.clusters.length === 0 ? (
        <div className="rounded-xl border border-dashed border-line bg-surface p-8 text-center">
          <p className="text-sm font-medium text-ink">当前窗口内还没有聚合需求</p>
          <p className="mt-1 text-xs text-ink-2">
            先到「评论洞察」对作品完成评论采集与需求聚类，或切换更长的统计窗口 / 全部赛道再试。
          </p>
          <Link
            href="/comments"
            className="mt-3 inline-block rounded-lg bg-brand px-3 py-1.5 text-xs font-medium text-white"
          >
            前往评论洞察
          </Link>
        </div>
      ) : (
        <div className="flex flex-col gap-3">
          {data.clusters.map((cluster) => {
            const key = `${cluster.demand_type}:${cluster.label}`;
            const maxPoint = Math.max(1, ...cluster.weekly_trend.map((point) => point.mentions));
            return (
              <article key={key} className="rounded-xl border border-line bg-surface p-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={clsx(
                          "rounded-full border px-2 py-0.5 text-[11px]",
                          TYPE_BADGE[cluster.demand_type] ?? TYPE_BADGE.other,
                        )}
                      >
                        {cluster.demand_type_label}
                      </span>
                      <h2 className="text-sm font-semibold text-ink">{cluster.label}</h2>
                    </div>
                    <p className="mt-1 text-xs text-ink-2">
                      提及 <b className="tabular-nums text-ink">{cluster.mention_count}</b> 次 · 涉及{" "}
                      <b className="tabular-nums text-ink">{cluster.work_count}</b> 个作品
                    </p>
                  </div>
                  <button
                    type="button"
                    disabled={busyKey === key}
                    onClick={() => void convertToInspiration(cluster)}
                    className="rounded-lg bg-brand px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50"
                  >
                    {busyKey === key ? "转换中…" : "转灵感"}
                  </button>
                </div>

                <div className="mt-3 grid gap-3 md:grid-cols-[1.2fr_1fr]">
                  <div className="flex flex-col gap-2">
                    <div>
                      <p className="text-[11px] font-medium text-ink-3">代表作品</p>
                      <div className="mt-1 flex flex-wrap gap-1.5">
                        {cluster.works.map((work) => (
                          <Link
                            key={work.work_id}
                            href={`/works/${work.work_id}`}
                            className="rounded-md border border-line bg-slate-50 px-2 py-1 text-[11px] text-ink-2 hover:border-brand hover:text-brand"
                          >
                            {work.title}
                            <span className="ml-1 text-ink-3">×{work.mention_count}</span>
                          </Link>
                        ))}
                      </div>
                    </div>
                    {cluster.sample_comments.length > 0 ? (
                      <div>
                        <p className="text-[11px] font-medium text-ink-3">评论摘录</p>
                        <ul className="mt-1 space-y-1">
                          {cluster.sample_comments.slice(0, 3).map((comment) => (
                            <li key={comment.comment_id} className="rounded-md bg-slate-50 px-2 py-1 text-[11px] text-ink-2">
                              “{comment.content}”
                              <span className="ml-1 text-ink-3">赞 {comment.digg_count}</span>
                            </li>
                          ))}
                        </ul>
                      </div>
                    ) : null}
                  </div>

                  <div className="flex flex-col justify-end">
                    <p className="text-[11px] font-medium text-ink-3">近 8 周提及</p>
                    <div className="mt-1 flex h-14 items-end gap-1">
                      {cluster.weekly_trend.map((point) => (
                        <div
                          key={point.week_start}
                          className="flex-1 rounded-sm bg-brand/50"
                          style={{ height: `${Math.max(point.mentions ? 10 : 3, Math.round((point.mentions / maxPoint) * 100))}%` }}
                          title={`${point.week_start} 起：${point.mentions} 次`}
                        />
                      ))}
                    </div>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}