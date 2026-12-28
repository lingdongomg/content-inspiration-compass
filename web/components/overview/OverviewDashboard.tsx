"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Icon } from "@/components/icons";
import { EmptyState } from "@/components/ui/EmptyState";
import {
  getDemandAggregate,
  getTopicBoard,
  getWeeklyReports,
  listAccounts,
  listJobs,
  listWorks,
  type AccountListResult,
  type DemandAggregateResult,
  type JobListResult,
  type TopicBoardResult,
  type TopicItem,
  type WeeklyReport,
  type WorkListResult,
} from "@/lib/api";
import { errorMessage, formatCompact, formatCount, formatScore, formatTime, ROLE_LABELS } from "@/lib/format";

function MetricCard({
  href,
  label,
  icon,
  value,
  hint,
  loading,
}: {
  href: string;
  label: string;
  icon: "accounts" | "works" | "demand" | "inspirations";
  value: string;
  hint: string;
  loading: boolean;
}) {
  return (
    <Link
      href={href}
      className="panel group flex flex-col p-5 transition-colors hover:border-brand/40 hover:bg-brand-soft/20"
    >
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium text-ink-2">{label}</span>
        <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-brand-soft text-brand transition-colors group-hover:bg-brand group-hover:text-white">
          <Icon name={icon} className="h-4 w-4" />
        </span>
      </div>
      <p className="mt-3 text-2xl font-semibold tabular-nums tracking-tight text-ink">
        {loading ? "…" : value}
      </p>
      <p className="mt-1.5 text-xs leading-5 text-ink-3">{loading ? "正在汇总数据…" : hint}</p>
    </Link>
  );
}

function topicTitle(topic: TopicItem): string {
  return topic.title_candidates.find((item) => item.trim()) || "未命名选题";
}

function plannedDateLabel(topic: TopicItem): string {
  if (!topic.planned_date) return "未排期";
  const date = new Date(`${topic.planned_date}T00:00:00`);
  if (Number.isNaN(date.getTime())) return topic.planned_date;
  return date.toLocaleDateString("zh-CN", { month: "2-digit", day: "2-digit" });
}

export function OverviewDashboard() {
  const [accounts, setAccounts] = useState<AccountListResult | null>(null);
  const [topWorks, setTopWorks] = useState<WorkListResult | null>(null);
  const [viralWorks, setViralWorks] = useState<WorkListResult | null>(null);
  const [demands, setDemands] = useState<DemandAggregateResult | null>(null);
  const [topics, setTopics] = useState<TopicBoardResult | null>(null);
  const [jobs, setJobs] = useState<JobListResult | null>(null);
  const [latestReport, setLatestReport] = useState<WeeklyReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [todayText, setTodayText] = useState("");

  useEffect(() => {
    setTodayText(
      new Date().toLocaleDateString("zh-CN", {
        month: "long",
        day: "numeric",
        weekday: "long",
      }),
    );
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    const results = await Promise.allSettled([
      listAccounts({ page_size: 100, sort: "followers", order: "desc" }),
      listWorks({ page_size: 5, sort: "viral_index", order: "desc" }),
      listWorks({ page_size: 1, is_viral: true }),
      getDemandAggregate({ days: 7, limit: 5 }),
      getTopicBoard(),
      listJobs({ page_size: 1 }),
      getWeeklyReports(1),
    ]);
    const errors: unknown[] = [];
    const [accountsRes, topWorksRes, viralRes, demandsRes, topicsRes, jobsRes, reportsRes] = results;
    if (accountsRes.status === "fulfilled") setAccounts(accountsRes.value);
    else errors.push(accountsRes.reason);
    if (topWorksRes.status === "fulfilled") setTopWorks(topWorksRes.value);
    else errors.push(topWorksRes.reason);
    if (viralRes.status === "fulfilled") setViralWorks(viralRes.value);
    else errors.push(viralRes.reason);
    if (demandsRes.status === "fulfilled") setDemands(demandsRes.value);
    else errors.push(demandsRes.reason);
    if (topicsRes.status === "fulfilled") setTopics(topicsRes.value);
    else errors.push(topicsRes.reason);
    if (jobsRes.status === "fulfilled") setJobs(jobsRes.value);
    else errors.push(jobsRes.reason);
    if (reportsRes.status === "fulfilled") setLatestReport(reportsRes.value.items[0] ?? null);
    else errors.push(reportsRes.reason);
    if (errors.length > 0) {
      setLoadError(`部分数据未能加载：${errorMessage(errors[0])}`);
    }
    setLoading(false);
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const activeAccounts = accounts
    ? accounts.items.filter((account) => account.status === "active" && account.role !== "dropped").length
    : null;
  const pendingBuilds = accounts
    ? accounts.items.filter((account) => account.build_status === "pending").length
    : 0;

  const topicColumns = topics?.columns ?? [];
  const topicCount = (statuses: string[]) =>
    topicColumns
      .filter((column) => statuses.includes(column.status))
      .reduce((sum, column) => sum + column.count, 0);
  const ongoingTopics = topicCount(["backlog", "planned", "scripting"]);
  const publishedTopics = topicCount(["published", "reviewed"]);
  const allTopics = topicColumns.flatMap((column) => column.items);
  const upcomingTopics = allTopics
    .filter((topic) => ["backlog", "planned", "scripting"].includes(topic.status))
    .sort((a, b) => (a.planned_date ?? "9999-12-31").localeCompare(b.planned_date ?? "9999-12-31"))
    .slice(0, 4);

  const clusters = demands?.clusters ?? [];
  const jobsSummary = jobs?.summary;
  const workItems = topWorks?.items ?? [];

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-5">
      <section className="panel p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-xl font-semibold tracking-tight text-ink">今日概览</h2>
              {todayText ? (
                <span className="chip bg-brand-soft text-brand-strong">{todayText}</span>
              ) : null}
            </div>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-ink-2">
              汇总账号池、作品库、评论需求与选题推进的当前状态，快速定位今天值得关注的内容与待处理事项。
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Link href="/accounts" className="btn-primary px-3.5 py-2 text-xs">
              添加对标账号
            </Link>
            <Link href="/inspirations" className="btn-ghost px-3.5 py-2 text-xs">
              新建灵感
            </Link>
            <button
              type="button"
              className="btn-ghost px-3.5 py-2 text-xs"
              disabled={loading}
              onClick={() => void load()}
            >
              {loading ? "刷新中…" : "刷新概览"}
            </button>
          </div>
        </div>
        {loadError ? (
          <div
            role="alert"
            className="mt-4 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[13px] leading-6 text-amber-800"
          >
            {loadError}
          </div>
        ) : null}
      </section>

      <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard
          href="/accounts"
          label="账号池"
          icon="accounts"
          value={formatCount(accounts?.total)}
          hint={
            accounts
              ? `活跃采集 ${activeAccounts ?? 0} 个${pendingBuilds > 0 ? ` · 建档中 ${pendingBuilds} 个` : ""}`
              : "暂无账号数据"
          }
          loading={loading && !accounts}
        />
        <MetricCard
          href="/works"
          label="作品库"
          icon="works"
          value={formatCount(topWorks?.total)}
          hint={
            topWorks
              ? `已识别爆款 ${formatCount(viralWorks?.total)} 条`
              : "暂无作品数据"
          }
          loading={loading && !topWorks}
        />
        <MetricCard
          href="/demands"
          label="近 7 天评论需求"
          icon="demand"
          value={formatCount(demands?.totals.demands)}
          hint={
            demands
              ? demands.totals.demands > 0
                ? `${demands.totals.clusters} 个需求簇 · 来自 ${demands.totals.works} 条作品`
                : "近 7 天暂无聚合需求"
              : "暂无需求数据"
          }
          loading={loading && !demands}
        />
        <MetricCard
          href="/inspirations"
          label="选题推进"
          icon="inspirations"
          value={formatCount(topics ? ongoingTopics + publishedTopics : null)}
          hint={
            topics
              ? `推进中 ${ongoingTopics} 个 · 已发布 ${publishedTopics} 个`
              : "暂无选题数据"
          }
          loading={loading && !topics}
        />
      </section>

      <section className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <div className="panel flex flex-col p-6">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-ink">近期高价值作品</h3>
              <p className="mt-1 text-xs text-ink-3">按爆款指数排序，可点击进入作品详情查看快照与拆解。</p>
            </div>
            <Link href="/works" className="shrink-0 text-xs font-medium text-brand-strong hover:underline">
              全部作品 →
            </Link>
          </div>

          {loading && workItems.length === 0 ? (
            <p className="mt-5 text-xs text-ink-3">正在读取作品数据…</p>
          ) : workItems.length === 0 ? (
            <EmptyState
              className="mt-4"
              icon="works"
              title="还没有作品数据"
              description="到账号池添加 3–5 个对标账号，采集完成后作品会自动出现在这里。"
              action={
                <Link href="/accounts" className="btn-primary px-3.5 py-1.5 text-xs">
                  前往账号池
                </Link>
              }
            />
          ) : (
            <ul className="mt-4 divide-y divide-line">
              {workItems.map((work) => (
                <li key={work.id}>
                  <Link
                    href={`/works/${work.id}`}
                    className="group flex items-start justify-between gap-3 py-3 first:pt-0 last:pb-0"
                  >
                    <div className="min-w-0">
                      <p className="truncate text-[13px] font-medium text-ink group-hover:text-brand-strong">
                        {work.title || "未命名作品"}
                      </p>
                      <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-ink-3">
                        <span className="truncate">{work.author.nickname || "未知作者"}</span>
                        {work.author.role ? (
                          <span>{ROLE_LABELS[work.author.role] ?? work.author.role}</span>
                        ) : null}
                        <span>点赞 {formatCompact(work.digg)}</span>
                        <span>{formatTime(work.publish_time)}</span>
                      </p>
                    </div>
                    <div className="flex shrink-0 flex-col items-end gap-1">
                      <span
                        className={
                          work.is_viral
                            ? "chip bg-rose-50 text-rose-700"
                            : "chip bg-slate-100 text-slate-700"
                        }
                      >
                        {work.metrics_state === "pending"
                          ? "BI 待算"
                          : work.metrics_state === "insufficient" || work.viral_index === null
                            ? "BI 样本不足"
                            : `BI ${formatScore(work.viral_index)}`}
                      </span>
                      {work.is_rising ? (
                        <span className="chip bg-amber-50 text-amber-800">起飞中</span>
                      ) : null}
                    </div>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="panel flex flex-col p-6">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-ink">近 7 天评论需求 Top</h3>
              <p className="mt-1 text-xs text-ink-3">跨作品聚合的高频评论需求，可直接到需求榜转为灵感。</p>
            </div>
            <Link href="/demands" className="shrink-0 text-xs font-medium text-brand-strong hover:underline">
              需求榜 →
            </Link>
          </div>

          {loading && clusters.length === 0 ? (
            <p className="mt-5 text-xs text-ink-3">正在读取评论需求…</p>
          ) : clusters.length === 0 ? (
            <EmptyState
              className="mt-4"
              icon="demand"
              title="近 7 天还没有聚合需求"
              description="先在评论洞察中对高价值作品采集评论并完成聚类，这里会自动汇总评论区需求。"
              action={
                <Link href="/comments" className="btn-primary px-3.5 py-1.5 text-xs">
                  前往评论洞察
                </Link>
              }
            />
          ) : (
            <ul className="mt-4 divide-y divide-line">
              {clusters.map((cluster, index) => (
                <li key={`${cluster.label}-${index}`} className="flex items-start gap-3 py-3 first:pt-0 last:pb-0">
                  <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-brand-soft text-xs font-semibold text-brand-strong">
                    {index + 1}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <p className="text-[13px] font-medium text-ink">{cluster.label}</p>
                      <span className="chip bg-sky-50 text-sky-700">{cluster.demand_type_label}</span>
                    </div>
                    <p className="mt-1 text-xs text-ink-3">
                      提及 {formatCount(cluster.mention_count)} 次 · 涉及 {formatCount(cluster.work_count)} 条作品
                    </p>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>

      <section className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <div className="panel flex flex-col p-6">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-ink">选题排期</h3>
              <p className="mt-1 text-xs text-ink-3">按计划日期展示待推进选题，点击可进入灵感选题看板。</p>
            </div>
            <Link href="/inspirations" className="shrink-0 text-xs font-medium text-brand-strong hover:underline">
              选题看板 →
            </Link>
          </div>

          {topics ? (
            <div className="mt-3 flex flex-wrap gap-1.5">
              {topicColumns
                .filter((column) => column.count > 0)
                .map((column) => (
                  <span key={column.status} className="chip bg-surface-2 text-ink-2">
                    {column.label} {column.count}
                  </span>
                ))}
            </div>
          ) : null}

          {loading && upcomingTopics.length === 0 ? (
            <p className="mt-5 text-xs text-ink-3">正在读取选题排期…</p>
          ) : upcomingTopics.length === 0 ? (
            <EmptyState
              className="mt-4"
              icon="inspirations"
              title="暂无待推进选题"
              description="从作品、评论需求或热榜创建灵感卡，合并生成选题卡后即可在这里跟进排期。"
              action={
                <Link href="/inspirations" className="btn-primary px-3.5 py-1.5 text-xs">
                  前往灵感选题
                </Link>
              }
            />
          ) : (
            <ul className="mt-4 divide-y divide-line">
              {upcomingTopics.map((topic) => (
                <li key={topic.id}>
                  <Link
                    href="/inspirations"
                    className="group flex items-center justify-between gap-3 py-3 first:pt-0 last:pb-0"
                  >
                    <div className="min-w-0">
                      <p className="truncate text-[13px] font-medium text-ink group-hover:text-brand-strong">
                        {topicTitle(topic)}
                      </p>
                      <p className="mt-1 text-xs text-ink-3">
                        计划 {plannedDateLabel(topic)}
                        {topic.planned_date ? "" : "（可在看板中补充）"}
                      </p>
                    </div>
                    <span className="chip shrink-0 bg-brand-soft text-brand-strong">{topic.status_label}</span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="panel flex flex-col p-6">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-ink">运行与周报</h3>
              <p className="mt-1 text-xs text-ink-3">查看采集队列健康度与最新一期周报状态。</p>
            </div>
            <Link href="/jobs" className="shrink-0 text-xs font-medium text-brand-strong hover:underline">
              采集任务 →
            </Link>
          </div>

          <div className="mt-4 rounded-lg border border-line bg-surface-2/40 p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h4 className="text-xs font-semibold text-ink">采集队列</h4>
              <Link href="/jobs" className="text-xs text-brand-strong hover:underline">
                查看详情 →
              </Link>
            </div>
            {jobsSummary ? (
              <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-5">
                {[
                  { label: "排队中", value: jobsSummary.queued, tone: "text-ink" },
                  { label: "运行中", value: jobsSummary.running, tone: "text-sky-700" },
                  { label: "已成功", value: jobsSummary.succeeded, tone: "text-emerald-700" },
                  { label: "失败", value: jobsSummary.failed, tone: jobsSummary.failed > 0 ? "text-rose-700" : "text-ink" },
                  { label: "已耗尽", value: jobsSummary.dead, tone: jobsSummary.dead > 0 ? "text-rose-700" : "text-ink" },
                ].map((item) => (
                  <div key={item.label} className="rounded-lg bg-surface px-2.5 py-2">
                    <p className="text-[11px] text-ink-3">{item.label}</p>
                    <p className={`mt-0.5 text-base font-semibold tabular-nums ${item.tone}`}>
                      {formatCount(item.value)}
                    </p>
                  </div>
                ))}
              </div>
            ) : (
              <p className="mt-2 text-xs text-ink-3">
                {loading ? "正在读取采集队列…" : "暂未读取到采集队列数据。"}
              </p>
            )}
            {jobsSummary && (jobsSummary.failed > 0 || jobsSummary.dead > 0) ? (
              <p className="mt-2 text-xs leading-5 text-amber-700">
                有失败任务待处理，可前往采集任务中心查看失败原因并重试。
              </p>
            ) : null}
          </div>

          <div className="mt-3 rounded-lg border border-line bg-surface-2/40 p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h4 className="text-xs font-semibold text-ink">最新周报</h4>
              <Link href="/reports" className="text-xs text-brand-strong hover:underline">
                查看周报 →
              </Link>
            </div>
            {latestReport ? (
              <div className="mt-2">
                <p className="text-[13px] font-medium text-ink">
                  {latestReport.week_start} ~ {latestReport.week_end}
                </p>
                <p className="mt-1 text-xs text-ink-3">
                  {latestReport.status === "pushed" ? "已推送" : "已生成"} · 更新于 {formatTime(latestReport.updated_at)}
                </p>
                {latestReport.summary ? (
                  <p className="mt-2 line-clamp-2 text-xs leading-5 text-ink-2">{latestReport.summary}</p>
                ) : null}
              </div>
            ) : (
              <p className="mt-2 text-xs leading-5 text-ink-3">
                {loading ? "正在读取周报…" : "还没有生成周报，可在周报页生成上周周报并查看汇总。"}
              </p>
            )}
          </div>
        </div>
      </section>
    </div>
  );
}