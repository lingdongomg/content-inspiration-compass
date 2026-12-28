"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import clsx from "clsx";
import { ErrorBlock, LoadingBlock } from "@/components/ui/AsyncStates";
import {
  generateWeeklyReport,
  getWeeklyReport,
  getWeeklyReports,
  pushWeeklyReport,
  type WeeklyReport,
} from "@/lib/api";
import { errorMessage, formatDateTime } from "@/lib/format";

const TOPIC_STATUS_LABEL: Record<string, string> = {
  backlog: "待评估",
  planned: "已排期",
  scripting: "脚本中",
  published: "已发布",
  reviewed: "已复盘",
  dropped: "已放弃",
};

const DELIVERY_BADGE: Record<string, string> = {
  sent: "bg-emerald-50 text-emerald-700 border-emerald-200",
  failed: "bg-rose-50 text-rose-700 border-rose-200",
  skipped: "bg-slate-50 text-slate-600 border-slate-200",
};

const CHANNEL_LABEL: Record<string, string> = { feishu: "飞书", wecom: "企业微信" };

export function ReportsWorkspace() {
  const [items, setItems] = useState<WeeklyReport[] | null>(null);
  const [selectedWeek, setSelectedWeek] = useState<string | null>(null);
  const [detail, setDetail] = useState<WeeklyReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [generating, setGenerating] = useState(false);
  const [pushing, setPushing] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ text: string; tone: "ok" | "error" } | null>(null);

  const loadList = useCallback(async (preferWeek?: string | null) => {
    setLoading(true);
    try {
      const result = await getWeeklyReports();
      setItems(result.items);
      setError(null);
      const nextWeek =
        preferWeek && result.items.some((item) => item.week_start === preferWeek)
          ? preferWeek
          : result.items[0]?.week_start ?? null;
      setSelectedWeek(nextWeek);
      setDetail(result.items.find((item) => item.week_start === nextWeek) ?? null);
    } catch (err) {
      setError(err);
      setItems([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadList();
  }, [loadList]);

  const selectWeek = useCallback(
    async (weekStart: string) => {
      setSelectedWeek(weekStart);
      setNotice(null);
      setDetailLoading(true);
      try {
        const report = await getWeeklyReport(weekStart);
        setDetail(report);
      } catch (err) {
        setNotice({ text: `加载周报详情失败：${errorMessage(err)}`, tone: "error" });
      } finally {
        setDetailLoading(false);
      }
    },
    [],
  );

  const handleGenerate = useCallback(async () => {
    if (generating) return;
    setGenerating(true);
    setNotice(null);
    try {
      const report = await generateWeeklyReport();
      setNotice({
        text: report.created
          ? `已生成 ${report.week_start} ~ ${report.week_end} 周报`
          : `已更新 ${report.week_start} ~ ${report.week_end} 周报`,
        tone: "ok",
      });
      await loadList(report.week_start);
    } catch (err) {
      setNotice({ text: `生成失败：${errorMessage(err)}`, tone: "error" });
    } finally {
      setGenerating(false);
    }
  }, [generating, loadList]);

  const handlePush = useCallback(
    async (label: string, channels?: Array<"feishu" | "wecom">) => {
      if (!detail || pushing) return;
      setPushing(label);
      setNotice(null);
      try {
        const result = await pushWeeklyReport(detail.week_start, channels);
        const summaryText = result.results
          .map((item) => `${CHANNEL_LABEL[item.channel] ?? item.channel}：${item.status}${item.status === "skipped" ? "（未配置 Webhook）" : ""}`)
          .join("；");
        setDetail({ ...detail, deliveries: result.deliveries });
        setItems((prev) =>
          (prev ?? []).map((item) =>
            item.week_start === detail.week_start ? { ...item, deliveries: result.deliveries } : item,
          ),
        );
        setNotice({ text: `推送完成 — ${summaryText}`, tone: result.results.some((r) => r.status === "failed") ? "error" : "ok" });
      } catch (err) {
        setNotice({ text: `推送失败：${errorMessage(err)}`, tone: "error" });
      } finally {
        setPushing(null);
      }
    },
    [detail, pushing],
  );

  const copySummary = useCallback(async () => {
    if (!detail) return;
    try {
      await navigator.clipboard.writeText(detail.summary);
      setNotice({ text: "摘要已复制到剪贴板", tone: "ok" });
    } catch {
      setNotice({ text: "复制失败，请手动选择文本复制", tone: "error" });
    }
  }, [detail]);

  const payload = detail?.payload;

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-ink">周报</h1>
          <p className="mt-1 text-[13px] text-ink-2">
            每周汇总热词、起飞榜、评论需求、选题进展与关键词命中；可推送飞书 / 企业微信 Webhook，每周一 08:30 自动生成上周周报。
          </p>
        </div>
        <button
          type="button"
          onClick={() => void handleGenerate()}
          disabled={generating}
          className="rounded-lg bg-brand px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50"
        >
          {generating ? "生成中…" : "生成上周周报"}
        </button>
      </div>

      {notice ? (
        <div
          className={clsx(
            "flex items-start justify-between gap-2 rounded-lg border px-3 py-2 text-xs",
            notice.tone === "error"
              ? "border-rose-200 bg-rose-50/70 text-rose-700"
              : "border-brand/30 bg-brand-soft/50 text-brand-strong",
          )}
        >
          <span>{notice.text}</span>
          <button type="button" className="shrink-0 text-ink-2 hover:text-ink" onClick={() => setNotice(null)}>
            关闭
          </button>
        </div>
      ) : null}

      {loading ? (
        <LoadingBlock rows={6} className="rounded-xl border border-line bg-surface p-5" />
      ) : error ? (
        <ErrorBlock
          message={errorMessage(error)}
          action={
            <button
              type="button"
              onClick={() => void loadList()}
              className="rounded-lg border border-rose-300 bg-white px-3 py-1.5 text-xs text-rose-700"
            >
              重试
            </button>
          }
        />
      ) : !items || items.length === 0 ? (
        <div className="rounded-xl border border-dashed border-line bg-surface p-8 text-center">
          <p className="text-sm font-medium text-ink">还没有周报</p>
          <p className="mt-1 text-xs text-ink-2">点击右上角「生成上周周报」，或等每周一 08:30 自动生成后再回来查看。</p>
        </div>
      ) : (
        <div className="grid gap-4 md:grid-cols-[220px_1fr]">
          <aside className="flex flex-col gap-1.5 rounded-xl border border-line bg-surface p-2">
            {items.map((item) => (
              <button
                key={item.week_start}
                type="button"
                onClick={() => void selectWeek(item.week_start)}
                className={clsx(
                  "rounded-lg border px-2.5 py-2 text-left transition-colors",
                  selectedWeek === item.week_start
                    ? "border-brand bg-brand-soft/40"
                    : "border-transparent hover:bg-slate-50",
                )}
              >
                <div className="text-xs font-medium text-ink">{item.week_start} ~ {item.week_end}</div>
                <div className="mt-1 flex items-center gap-1.5 text-[10px] text-ink-3">
                  <span
                    className={clsx(
                      "rounded-full border px-1.5 py-0.5",
                      item.status === "pushed"
                        ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                        : "border-slate-200 bg-slate-50 text-slate-600",
                    )}
                  >
                    {item.status === "pushed" ? "已推送" : "已生成"}
                  </span>
                  {item.last_delivery ? (
                    <span>
                      {CHANNEL_LABEL[item.last_delivery.channel] ?? item.last_delivery.channel} {item.last_delivery.status}
                    </span>
                  ) : null}
                </div>
              </button>
            ))}
          </aside>

          <section className="flex flex-col gap-4">
            {detailLoading && !detail ? (
              <LoadingBlock rows={5} className="rounded-xl border border-line bg-surface p-5" />
            ) : !detail || !payload ? (
              <div className="rounded-xl border border-line bg-surface p-6 text-xs text-ink-2">请选择左侧某一周查看周报详情。</div>
            ) : (
              <>
                <div className="rounded-xl border border-line bg-surface p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h2 className="text-sm font-semibold text-ink">
                        {detail.week_start} ~ {detail.week_end} 周报
                      </h2>
                      <p className="mt-0.5 text-[11px] text-ink-3">
                        更新于 {formatDateTime(detail.updated_at)} · 状态：{detail.status === "pushed" ? "已推送" : "已生成"}
                      </p>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      <button
                        type="button"
                        onClick={() => void copySummary()}
                        className="rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs text-ink-2 hover:border-brand hover:text-brand"
                      >
                        复制摘要
                      </button>
                      <button
                        type="button"
                        disabled={pushing !== null}
                        onClick={() => void handlePush("all")}
                        className="rounded-lg bg-brand px-2.5 py-1.5 text-xs font-medium text-white disabled:opacity-50"
                      >
                        {pushing === "all" ? "推送中…" : "全部推送"}
                      </button>
                      <button
                        type="button"
                        disabled={pushing !== null}
                        onClick={() => void handlePush("feishu", ["feishu"])}
                        className="rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs text-ink-2 hover:border-brand hover:text-brand disabled:opacity-50"
                      >
                        {pushing === "feishu" ? "推送中…" : "推送飞书"}
                      </button>
                      <button
                        type="button"
                        disabled={pushing !== null}
                        onClick={() => void handlePush("wecom", ["wecom"])}
                        className="rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs text-ink-2 hover:border-brand hover:text-brand disabled:opacity-50"
                      >
                        {pushing === "wecom" ? "推送中…" : "推送企业微信"}
                      </button>
                    </div>
                  </div>
                  <pre className="mt-3 whitespace-pre-wrap rounded-lg bg-slate-50 p-3 font-sans text-xs leading-5 text-ink">
                    {detail.summary}
                  </pre>
                  {detail.deliveries.length > 0 ? (
                    <div className="mt-3">
                      <p className="text-[11px] font-medium text-ink-3">推送记录</p>
                      <ul className="mt-1 space-y-1">
                        {detail.deliveries.map((delivery, index) => (
                          <li key={`${delivery.at}-${index}`} className="flex flex-wrap items-center gap-2 text-[11px] text-ink-2">
                            <span className="text-ink-3">{formatDateTime(delivery.at)}</span>
                            <span>{CHANNEL_LABEL[delivery.channel] ?? delivery.channel}</span>
                            <span
                              className={clsx(
                                "rounded-full border px-1.5 py-0.5",
                                DELIVERY_BADGE[delivery.status] ?? DELIVERY_BADGE.skipped,
                              )}
                            >
                              {delivery.status}
                            </span>
                            <span className="text-ink-3">{delivery.detail}</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  ) : null}
                </div>

                <div className="grid gap-4 lg:grid-cols-2">
                  <div className="rounded-xl border border-line bg-surface p-4">
                    <h3 className="text-sm font-semibold text-ink">热词 Top 10</h3>
                    {payload.hot_words.length === 0 ? (
                      <p className="mt-2 text-xs text-ink-3">本周暂无热词数据。</p>
                    ) : (
                      <ul className="mt-2 space-y-1.5">
                        {payload.hot_words.map((word, index) => (
                          <li key={`${word.word}-${index}`} className="flex items-center justify-between gap-2 text-xs">
                            <span className="text-ink">
                              <span className="mr-1.5 text-ink-3">{index + 1}.</span>
                              {word.word}
                              {word.is_new ? (
                                <span className="ml-1.5 rounded-full border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-[10px] text-amber-700">
                                  新词
                                </span>
                              ) : null}
                            </span>
                            <span className="tabular-nums text-ink-2">
                              {word.mentions} 次
                              {word.growth !== null ? ` · ${(word.growth * 100).toFixed(0)}%` : ""}
                            </span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>

                  <div className="rounded-xl border border-line bg-surface p-4">
                    <h3 className="text-sm font-semibold text-ink">起飞榜 Top 10</h3>
                    {payload.rising_works.length === 0 ? (
                      <p className="mt-2 text-xs text-ink-3">本周暂无起飞作品。</p>
                    ) : (
                      <ul className="mt-2 space-y-1.5">
                        {payload.rising_works.map((work) => (
                          <li key={work.work_id} className="flex items-start justify-between gap-2 text-xs">
                            <Link href={`/works/${work.work_id}`} className="text-ink hover:text-brand">
                              <span className="mr-1.5 text-ink-3">{work.rank}.</span>
                              {work.title || "未命名作品"}
                              <span className="ml-1 text-[11px] text-ink-3">@{work.account_nickname || "—"}</span>
                            </Link>
                            <span className="shrink-0 tabular-nums text-ink-2">起飞指数 {work.rising_score ?? "—"}</span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>

                  <div className="rounded-xl border border-line bg-surface p-4">
                    <h3 className="text-sm font-semibold text-ink">评论需求 Top 10</h3>
                    {payload.demands.length === 0 ? (
                      <p className="mt-2 text-xs text-ink-3">本周暂无聚合需求。</p>
                    ) : (
                      <ul className="mt-2 space-y-1.5">
                        {payload.demands.map((demand, index) => (
                          <li key={`${demand.label}-${index}`} className="flex items-start justify-between gap-2 text-xs">
                            <span className="text-ink">
                              <span className="mr-1.5 text-ink-3">{index + 1}.</span>
                              {demand.label}
                              <span className="ml-1.5 rounded-full border border-line bg-slate-50 px-1.5 py-0.5 text-[10px] text-ink-2">
                                {demand.demand_type_label}
                              </span>
                            </span>
                            <span className="shrink-0 tabular-nums text-ink-2">
                              {demand.mention_count} 次 / {demand.work_count} 作品
                            </span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>

                  <div className="rounded-xl border border-line bg-surface p-4">
                    <h3 className="text-sm font-semibold text-ink">选题进展</h3>
                    <p className="mt-2 text-xs text-ink-2">
                      本周新增 <b className="tabular-nums text-ink">{payload.topics.created_count}</b> 篇 · 发布{" "}
                      <b className="tabular-nums text-ink">{payload.topics.published_count}</b> 篇
                    </p>
                    {Object.keys(payload.topics.status_counts).length > 0 ? (
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {Object.entries(payload.topics.status_counts).map(([status, count]) => (
                          <span key={status} className="rounded-full border border-line bg-slate-50 px-2 py-0.5 text-[11px] text-ink-2">
                            {TOPIC_STATUS_LABEL[status] ?? status} {count}
                          </span>
                        ))}
                      </div>
                    ) : null}
                    {payload.topics.published.length > 0 ? (
                      <ul className="mt-2 space-y-1">
                        {payload.topics.published.map((topic) => (
                          <li key={topic.id} className="text-xs text-ink-2">
                            <Link href={`/inspirations?topic=${encodeURIComponent(topic.id)}`} className="text-ink hover:text-brand">
                              {topic.title}
                            </Link>
                            {topic.my_work_title ? <span className="ml-1.5 text-ink-3">→ {topic.my_work_title}</span> : null}
                            <span className="ml-1.5 text-[11px] text-ink-3">{formatDateTime(topic.published_at)}</span>
                          </li>
                        ))}
                      </ul>
                    ) : null}
                  </div>

                  <div className="rounded-xl border border-line bg-surface p-4 lg:col-span-2">
                    <h3 className="text-sm font-semibold text-ink">关键词命中 Top 10</h3>
                    {payload.keyword_hits.length === 0 ? (
                      <p className="mt-2 text-xs text-ink-3">本周暂无热榜关键词命中。</p>
                    ) : (
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {payload.keyword_hits.map((hit) => (
                          <span key={hit.keyword} className="rounded-full border border-line bg-slate-50 px-2 py-1 text-xs text-ink-2">
                            {hit.keyword}
                            <span className="ml-1 tabular-nums text-ink-3">×{hit.hits}</span>
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              </>
            )}
          </section>
        </div>
      )}
    </div>
  );
}