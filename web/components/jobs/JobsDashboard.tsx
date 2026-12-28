"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent, type ReactNode } from "react";
import Link from "next/link";
import clsx from "clsx";
import { ErrorBlock } from "@/components/ui/AsyncStates";
import {
  ApiError,
  buildImportTemplateUrl,
  cancelJob,
  createJob,
  getImportTemplates,
  getJobAttempts,
  getJobsMeta,
  importDataFile,
  listAccounts,
  listJobs,
  listWorks,
  retryJob,
  type AccountListItem,
  type ImportErrorDetail,
  type ImportResult,
  type ImportTemplatesResult,
  type JobAttempt,
  type JobCreateInput,
  type JobItem,
  type JobListResult,
  type JobStatus,
  type JobsMeta,
  type WorkListItem,
} from "@/lib/api";
import { errorMessage, formatDateTime } from "@/lib/format";

const SELECT_CLS =
  "rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-50";
const INPUT_CLS =
  "w-full rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs text-ink placeholder:text-ink-3 outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring";

const STATUS_LABEL: Record<JobStatus, string> = {
  queued: "排队中",
  running: "运行中",
  succeeded: "已成功",
  failed: "失败",
  dead: "已耗尽",
};

const STATUS_CLS: Record<JobStatus, string> = {
  queued: "bg-amber-50 text-amber-700",
  running: "bg-sky-50 text-sky-700",
  succeeded: "bg-emerald-50 text-emerald-700",
  failed: "bg-rose-50 text-rose-700",
  dead: "bg-slate-200 text-slate-700",
};

const TARGET_TYPE_LABEL: Record<string, string> = {
  account: "账号",
  work: "作品",
  hot_board: "热榜",
  all: "全量",
};

type TabKey = "jobs" | "import";
type ImportKind = "accounts" | "works" | "comments";

const IMPORT_KINDS: { key: ImportKind; label: string; hint: string }[] = [
  { key: "accounts", label: "账号", hint: "按 sec_uid 幂等写入账号库" },
  { key: "works", label: "作品", hint: "按平台作品 ID 幂等写入作品库" },
  { key: "comments", label: "评论", hint: "按（作品 + 评论 ID）幂等写入评论" },
];

function shortId(value: string): string {
  return value.length > 12 ? `${value.slice(0, 8)}…` : value;
}

export function JobsDashboard() {
  const [tab, setTab] = useState<TabKey>("jobs");
  const [urlReady, setUrlReady] = useState(false);

  // ------------------------------------------------------------------ 任务中心状态
  const [meta, setMeta] = useState<JobsMeta | null>(null);
  const [metaError, setMetaError] = useState<unknown>(null);
  const [jobs, setJobs] = useState<JobListResult | null>(null);
  const [jobsError, setJobsError] = useState<unknown>(null);
  const [jobsLoading, setJobsLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [filters, setFilters] = useState<{ status: JobStatus | ""; job_type: string; target_type: string; page: number }>({
    status: "",
    job_type: "",
    target_type: "",
    page: 1,
  });
  const [reloadTick, setReloadTick] = useState(0);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [notice, setNotice] = useState<{ text: string; tone: "ok" | "error" } | null>(null);
  const [rowBusy, setRowBusy] = useState<string | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [attempts, setAttempts] = useState<Record<string, { loading: boolean; error: unknown; items: JobAttempt[] }>>({});

  // ------------------------------------------------------------------ 手动触发状态
  const [triggerType, setTriggerType] = useState("account_sync");
  const [triggerTarget, setTriggerTarget] = useState("");
  const [triggerWeek, setTriggerWeek] = useState("");
  const [triggerBusy, setTriggerBusy] = useState(false);
  const [triggerNotice, setTriggerNotice] = useState<{ text: string; tone: "ok" | "error" } | null>(null);
  const [accountOptions, setAccountOptions] = useState<AccountListItem[]>([]);
  const [workOptions, setWorkOptions] = useState<WorkListItem[]>([]);
  const [optionsLoading, setOptionsLoading] = useState(false);
  const [optionsError, setOptionsError] = useState<string | null>(null);

  // ------------------------------------------------------------------ 导入状态
  const [importKind, setImportKind] = useState<ImportKind>("accounts");
  const [templates, setTemplates] = useState<ImportTemplatesResult | null>(null);
  const [templatesError, setTemplatesError] = useState<unknown>(null);
  const [file, setFile] = useState<File | null>(null);
  const [importBusy, setImportBusy] = useState(false);
  const [importResult, setImportResult] = useState<ImportResult | null>(null);
  const [importError, setImportError] = useState<string | null>(null);
  const [importErrorDetails, setImportErrorDetails] = useState<{
    errorCount: number;
    totalRows: number;
    errors: ImportErrorDetail[];
  } | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // 深链：/jobs?tab=import&kind=accounts
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("tab") === "import") setTab("import");
    const kind = params.get("kind");
    if (kind === "accounts" || kind === "works" || kind === "comments") setImportKind(kind);
    setUrlReady(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const loadJobs = useCallback(
    async (silent = false) => {
      if (!silent) setJobsLoading(true);
      else setRefreshing(true);
      try {
        const data = await listJobs({
          status: filters.status || undefined,
          job_type: filters.job_type || undefined,
          target_type: filters.target_type || undefined,
          page: filters.page,
          page_size: 20,
        });
        setJobs(data);
        setJobsError(null);
      } catch (err) {
        setJobsError(err);
      } finally {
        setJobsLoading(false);
        setRefreshing(false);
      }
    },
    [filters.status, filters.job_type, filters.target_type, filters.page],
  );

  useEffect(() => {
    if (!urlReady) return;
    void loadJobs();
  }, [loadJobs, reloadTick, urlReady]);

  useEffect(() => {
    if (!urlReady) return;
    getJobsMeta()
      .then((data) => {
        setMeta(data);
        setMetaError(null);
      })
      .catch((err: unknown) => setMetaError(err));
  }, [urlReady]);

  // 3s 轮询刷新
  useEffect(() => {
    if (!autoRefresh || tab !== "jobs" || !urlReady) return;
    const timer = setInterval(() => void loadJobs(true), 3000);
    return () => clearInterval(timer);
  }, [autoRefresh, tab, loadJobs, urlReady]);

  const selectedTrigger = useMemo(
    () => meta?.manual_triggers.find((item) => item.job_type === triggerType) ?? null,
    [meta, triggerType],
  );

  // 切换触发能力时重置目标并按需加载账号/作品选项
  useEffect(() => {
    setTriggerTarget("");
    setTriggerNotice(null);
    const targetType = selectedTrigger?.target_type;
    if (!targetType) return;
    if (targetType === "hot_board") {
      setTriggerTarget("trending");
      return;
    }
    if (targetType === "account" && accountOptions.length === 0) {
      setOptionsLoading(true);
      setOptionsError(null);
      listAccounts({ page_size: 100, sort: "followers", order: "desc" })
        .then((res) => setAccountOptions(res.items))
        .catch((err: unknown) => setOptionsError(errorMessage(err)))
        .finally(() => setOptionsLoading(false));
    }
    if (targetType === "work" && workOptions.length === 0) {
      setOptionsLoading(true);
      setOptionsError(null);
      listWorks({ page_size: 50 })
        .then((res) => setWorkOptions(res.items))
        .catch((err: unknown) => setOptionsError(errorMessage(err)))
        .finally(() => setOptionsLoading(false));
    }
  }, [selectedTrigger, accountOptions.length, workOptions.length]);

  const handleTrigger = useCallback(async () => {
    if (!selectedTrigger || triggerBusy) return;
    const payload: Record<string, unknown> = {};
    if (triggerType === "hot_words_compute" && triggerWeek.trim()) payload.stat_week = triggerWeek.trim();
    const input: JobCreateInput = { job_type: triggerType };
    if (selectedTrigger.target_type !== "all") {
      if (!triggerTarget.trim()) {
        setTriggerNotice({ text: "请先选择/填写目标任务", tone: "error" });
        return;
      }
      input.target_id = triggerTarget.trim();
    }
    if (Object.keys(payload).length) input.payload = payload;
    setTriggerBusy(true);
    setTriggerNotice(null);
    try {
      const res = await createJob(input);
      setTriggerNotice({
        text: res.created
          ? `已入队任务 ${res.job_id}（${meta?.job_type_labels[triggerType] ?? triggerType}），worker 将按优先级认领执行。`
          : `已有相同去重键的活跃任务${res.job_id ? `（${res.job_id}）` : ""}，未重复入队。`,
        tone: "ok",
      });
      setFilters((prev) => ({ ...prev, page: 1 }));
      setReloadTick((tick) => tick + 1);
    } catch (err) {
      setTriggerNotice({ text: `触发失败：${errorMessage(err)}`, tone: "error" });
    } finally {
      setTriggerBusy(false);
    }
  }, [selectedTrigger, triggerBusy, triggerType, triggerWeek, triggerTarget, meta]);

  const toggleAttempts = useCallback(
    async (jobId: string) => {
      if (expandedId === jobId) {
        setExpandedId(null);
        return;
      }
      setExpandedId(jobId);
      if (attempts[jobId] && !attempts[jobId].loading) return;
      setAttempts((prev) => ({ ...prev, [jobId]: { loading: true, error: null, items: prev[jobId]?.items ?? [] } }));
      try {
        const res = await getJobAttempts(jobId);
        setAttempts((prev) => ({ ...prev, [jobId]: { loading: false, error: null, items: res.items } }));
      } catch (err) {
        setAttempts((prev) => ({ ...prev, [jobId]: { loading: false, error: err, items: [] } }));
      }
    },
    [expandedId, attempts],
  );

  const handleRowAction = useCallback(
    async (job: JobItem, action: "retry" | "cancel") => {
      if (rowBusy) return;
      setRowBusy(job.id);
      setNotice(null);
      try {
        if (action === "retry") {
          const res = await retryJob(job.id);
          setNotice({ text: `已为失败任务新建一次尝试（新任务 ${res.job_id}，原任务保留供追溯）。`, tone: "ok" });
        } else {
          await cancelJob(job.id);
          setNotice({ text: "已取消排队中的任务；worker 不会再认领该任务。", tone: "ok" });
        }
        setReloadTick((tick) => tick + 1);
      } catch (err) {
        setNotice({ text: `${action === "retry" ? "重试" : "取消失败"}：${errorMessage(err)}`, tone: "error" });
      } finally {
        setRowBusy(null);
      }
    },
    [rowBusy],
  );

  // ------------------------------------------------------------------ 导入动作
  useEffect(() => {
    if (!urlReady || templates) return;
    getImportTemplates()
      .then((data) => {
        setTemplates(data);
        setTemplatesError(null);
      })
      .catch((err: unknown) => setTemplatesError(err));
  }, [urlReady, templates]);

  const currentTemplate = useMemo(
    () => templates?.templates.find((item) => item.kind === importKind) ?? null,
    [templates, importKind],
  );

  const switchImportKind = useCallback((kind: ImportKind) => {
    setImportKind(kind);
    setFile(null);
    setImportResult(null);
    setImportError(null);
    setImportErrorDetails(null);
    if (fileInputRef.current) fileInputRef.current.value = "";
  }, []);

  const handleFileChange = useCallback((event: ChangeEvent<HTMLInputElement>) => {
    const selected = event.target.files?.[0] ?? null;
    setFile(selected);
    setImportResult(null);
    setImportError(null);
    setImportErrorDetails(null);
  }, []);

  const handleImport = useCallback(async () => {
    if (!file || importBusy) return;
    setImportBusy(true);
    setImportResult(null);
    setImportError(null);
    setImportErrorDetails(null);
    try {
      const res = await importDataFile(importKind, file);
      setImportResult(res);
      setFile(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
    } catch (err) {
      setImportError(errorMessage(err));
      if (err instanceof ApiError && err.code === "IMPORT_VALIDATION_FAILED") {
        const details = err.details as
          | { error_count?: number; total_rows?: number; errors?: ImportErrorDetail[] }
          | undefined;
        setImportErrorDetails({
          errorCount: details?.error_count ?? 0,
          totalRows: details?.total_rows ?? 0,
          errors: details?.errors ?? [],
        });
      }
    } finally {
      setImportBusy(false);
    }
  }, [file, importBusy, importKind]);

  const summary = jobs?.summary;

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-ink">采集任务中心</h1>
          <p className="mt-1 text-[13px] text-ink-2">
            查看采集队列与尝试记录、手动触发能力、重试 / 取消任务；批量导入账号 / 作品 / 评论（CSV / Excel，整批校验）。
          </p>
        </div>
        <div className="flex items-center gap-1 rounded-lg border border-line bg-surface p-1">
          {(
            [
              { key: "jobs", label: "任务中心" },
              { key: "import", label: "数据导入" },
            ] as const
          ).map((item) => (
            <button
              key={item.key}
              type="button"
              onClick={() => setTab(item.key)}
              className={clsx(
                "rounded-md px-3 py-1.5 text-xs font-medium transition-colors",
                tab === item.key ? "bg-brand text-white" : "text-ink-2 hover:bg-slate-50",
              )}
              aria-pressed={tab === item.key}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      {tab === "jobs" ? (
        <>
          {/* 状态汇总 */}
          <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-5">
            {(["queued", "running", "succeeded", "failed", "dead"] as JobStatus[]).map((status) => (
              <button
                key={status}
                type="button"
                onClick={() => setFilters((prev) => ({ ...prev, status: prev.status === status ? "" : status, page: 1 }))}
                className={clsx(
                  "rounded-xl border px-3.5 py-3 text-left transition-colors",
                  filters.status === status ? "border-brand bg-brand-soft/50" : "border-line bg-surface hover:bg-slate-50",
                )}
                title={`按状态「${STATUS_LABEL[status]}」筛选`}
              >
                <div className="text-[11px] text-ink-3">{STATUS_LABEL[status]}</div>
                <div className="mt-1 text-xl font-semibold text-ink">{summary ? summary[status] : "—"}</div>
              </button>
            ))}
          </div>

          {/* 筛选与手动触发 */}
          <div className="panel space-y-3 p-4">
            <div className="flex flex-wrap items-end gap-2">
              <label className="flex flex-col gap-1 text-[11px] text-ink-3">
                状态
                <select
                  value={filters.status}
                  onChange={(event) => setFilters((prev) => ({ ...prev, status: event.target.value as JobStatus | "", page: 1 }))}
                  className={SELECT_CLS}
                >
                  <option value="">全部状态</option>
                  {(["queued", "running", "succeeded", "failed", "dead"] as JobStatus[]).map((status) => (
                    <option key={status} value={status}>
                      {STATUS_LABEL[status]}（{status}）
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex flex-col gap-1 text-[11px] text-ink-3">
                任务类型
                <select
                  value={filters.job_type}
                  onChange={(event) => setFilters((prev) => ({ ...prev, job_type: event.target.value, page: 1 }))}
                  className={clsx(SELECT_CLS, "max-w-56")}
                >
                  <option value="">全部类型</option>
                  {Object.entries(meta?.job_type_labels ?? {}).map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}（{value}）
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex flex-col gap-1 text-[11px] text-ink-3">
                目标类型
                <select
                  value={filters.target_type}
                  onChange={(event) => setFilters((prev) => ({ ...prev, target_type: event.target.value, page: 1 }))}
                  className={SELECT_CLS}
                >
                  <option value="">全部目标</option>
                  {Object.entries(TARGET_TYPE_LABEL).map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
              <div className="ml-auto flex items-center gap-2">
                <label className="flex items-center gap-1.5 text-xs text-ink-2">
                  <input
                    type="checkbox"
                    checked={autoRefresh}
                    onChange={(event) => setAutoRefresh(event.target.checked)}
                    className="h-3.5 w-3.5 rounded border-line accent-brand"
                  />
                  自动刷新（3s）
                </label>
                <button
                  type="button"
                  className="btn-ghost px-2.5 py-1.5 text-xs"
                  onClick={() => setReloadTick((tick) => tick + 1)}
                  disabled={refreshing}
                >
                  {refreshing ? "刷新中…" : "立即刷新"}
                </button>
              </div>
            </div>

            {/* 手动触发 */}
            <div className="rounded-lg border border-line bg-surface-2/40 p-3">
              <div className="text-xs font-semibold text-ink">手动触发采集 / 计算能力</div>
              <p className="mt-0.5 text-[11px] text-ink-3">
                仅允许已实现 handler 的能力；账号需为 active 且非 dropped；同去重键的活跃任务不会重复入队（返回已有任务）。
                {meta?.manual_triggers.find((item) => item.job_type === triggerType)?.note
                  ? ` 当前能力说明：${selectedTrigger?.note}`
                  : ""}
              </p>
              <div className="mt-2 flex flex-wrap items-end gap-2">
                <label className="flex flex-col gap-1 text-[11px] text-ink-3">
                  能力
                  <select
                    value={triggerType}
                    onChange={(event) => setTriggerType(event.target.value)}
                    className={clsx(SELECT_CLS, "max-w-56")}
                  >
                    {(meta?.manual_triggers ?? []).map((item) => (
                      <option key={item.job_type} value={item.job_type}>
                        {meta?.job_type_labels[item.job_type] ?? item.job_type}（{item.job_type}）
                      </option>
                    ))}
                  </select>
                </label>

                {selectedTrigger?.target_type === "account" ? (
                  <label className="flex min-w-52 flex-col gap-1 text-[11px] text-ink-3">
                    账号目标
                    <select
                      value={triggerTarget}
                      onChange={(event) => setTriggerTarget(event.target.value)}
                      className={clsx(SELECT_CLS, "max-w-72")}
                      disabled={optionsLoading}
                    >
                      <option value="">{optionsLoading ? "加载账号中…" : accountOptions.length ? "请选择账号" : "暂无账号（先去账号池添加）"}</option>
                      {accountOptions.map((account) => (
                        <option key={account.id} value={account.id}>
                          {(account.nickname || "未命名账号") + " · " + shortId(account.id)}
                        </option>
                      ))}
                    </select>
                  </label>
                ) : null}

                {selectedTrigger?.target_type === "work" ? (
                  <label className="flex min-w-52 flex-col gap-1 text-[11px] text-ink-3">
                    作品目标
                    <select
                      value={triggerTarget}
                      onChange={(event) => setTriggerTarget(event.target.value)}
                      className={clsx(SELECT_CLS, "max-w-80")}
                      disabled={optionsLoading}
                    >
                      <option value="">{optionsLoading ? "加载作品中…" : workOptions.length ? "请选择作品" : "暂无作品（先去作品库采集或导入）"}</option>
                      {workOptions.map((work) => (
                        <option key={work.id} value={work.id}>
                          {(work.title || work.platform_work_id) + " · " + shortId(work.id)}
                        </option>
                      ))}
                    </select>
                  </label>
                ) : null}

                {selectedTrigger?.target_type === "hot_board" ? (
                  <label className="flex flex-col gap-1 text-[11px] text-ink-3">
                    榜单类型
                    <input
                      value={triggerTarget}
                      onChange={(event) => setTriggerTarget(event.target.value)}
                      placeholder="trending"
                      className={clsx(INPUT_CLS, "w-40")}
                    />
                  </label>
                ) : null}

                {triggerType === "hot_words_compute" ? (
                  <label className="flex flex-col gap-1 text-[11px] text-ink-3">
                    统计周（可选，周一日期）
                    <input
                      value={triggerWeek}
                      onChange={(event) => setTriggerWeek(event.target.value)}
                      placeholder="留空 = 上一完整周"
                      className={clsx(INPUT_CLS, "w-44")}
                    />
                  </label>
                ) : null}

                <button type="button" className="btn-primary px-3 py-1.5 text-xs" disabled={triggerBusy || !meta} onClick={() => void handleTrigger()}>
                  {triggerBusy ? "提交中…" : "触发任务"}
                </button>
              </div>
              {optionsError ? <p className="mt-1.5 text-[11px] text-rose-600">目标选项加载失败：{optionsError}</p> : null}
              {metaError ? <p className="mt-1.5 text-[11px] text-rose-600">元数据加载失败：{errorMessage(metaError)}</p> : null}
              {triggerNotice ? (
                <div
                  className={clsx(
                    "mt-2 rounded-lg border px-3 py-2 text-xs",
                    triggerNotice.tone === "error"
                      ? "border-rose-200 bg-rose-50/70 text-rose-700"
                      : "border-brand/30 bg-brand-soft/50 text-brand-strong",
                  )}
                >
                  {triggerNotice.text}
                </div>
              ) : null}
            </div>
          </div>

          {notice ? (
            <div
              className={clsx(
                "flex items-center justify-between gap-2 rounded-lg border px-3 py-2 text-xs",
                notice.tone === "error"
                  ? "border-rose-200 bg-rose-50/70 text-rose-700"
                  : "border-brand/30 bg-brand-soft/50 text-brand-strong",
              )}
            >
              <span>{notice.text}</span>
              <button type="button" className="text-ink-2 hover:text-ink" onClick={() => setNotice(null)}>
                关闭
              </button>
            </div>
          ) : null}

          {/* 任务列表 */}
          <div className="panel overflow-hidden">
            {jobsError && !jobs ? (
              <div className="p-4">
                <ErrorBlock
                  title="加载任务列表失败"
                  message={errorMessage(jobsError)}
                  action={
                    <button type="button" className="btn-primary px-3 py-1.5 text-xs" onClick={() => setReloadTick((tick) => tick + 1)}>
                      重试
                    </button>
                  }
                />
              </div>
            ) : jobsLoading && !jobs ? (
              <div className="space-y-2 p-4">
                {Array.from({ length: 5 }).map((_, index) => (
                  <div key={index} className="skeleton h-10 w-full" />
                ))}
              </div>
            ) : jobs && jobs.items.length === 0 ? (
              <div className="flex flex-col items-center gap-1 px-4 py-10 text-center text-xs text-ink-2">
                <span className="text-[13px] font-medium text-ink">没有符合条件的任务</span>
                <span className="text-ink-3">可调整筛选条件，或在上方手动触发一个采集/计算任务。</span>
              </div>
            ) : jobs ? (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[1080px] text-left text-xs">
                  <thead className="bg-surface-2/60 text-ink-2">
                    <tr>
                      <th className="px-3 py-2 font-medium">状态</th>
                      <th className="px-3 py-2 font-medium">任务类型</th>
                      <th className="px-3 py-2 font-medium">目标</th>
                      <th className="px-3 py-2 text-right font-medium">尝试</th>
                      <th className="px-3 py-2 text-right font-medium">优先级</th>
                      <th className="px-3 py-2 font-medium">最近错误 / 原因</th>
                      <th className="px-3 py-2 font-medium">创建时间</th>
                      <th className="px-3 py-2 font-medium">操作</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line">
                    {jobs.items.map((job) => {
                      const expanded = expandedId === job.id;
                      const attemptState = attempts[job.id];
                      return (
                        <FragmentRow key={job.id}>
                          <tr className="align-top hover:bg-slate-50/60">
                            <td className="whitespace-nowrap px-3 py-2">
                              <span className={clsx("chip", STATUS_CLS[job.status])}>{STATUS_LABEL[job.status]}</span>
                            </td>
                            <td className="px-3 py-2">
                              <div className="font-medium text-ink">{job.job_type_label}</div>
                              <div className="text-[11px] text-ink-3">{job.job_type}</div>
                            </td>
                            <td className="max-w-56 px-3 py-2">
                              <div className="truncate text-ink-2" title={job.target_id}>
                                {job.target_label || job.target_id}
                              </div>
                              <div className="text-[11px] text-ink-3">
                                {TARGET_TYPE_LABEL[job.target_type] ?? job.target_type}
                                {job.target_label ? ` · ${shortId(job.target_id)}` : ""}
                              </div>
                            </td>
                            <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums text-ink-2">
                              {job.attempts}/{job.max_attempts}
                            </td>
                            <td className="px-3 py-2 text-right tabular-nums text-ink-2">{job.priority}</td>
                            <td className="max-w-64 px-3 py-2">
                              {job.last_error ? (
                                <span className="line-clamp-2 text-rose-700" title={job.last_error}>
                                  {job.last_error}
                                </span>
                              ) : (
                                <span className="text-ink-3">—</span>
                              )}
                            </td>
                            <td className="whitespace-nowrap px-3 py-2 text-ink-2" title={job.scheduled_for ? `计划执行：${formatDateTime(job.scheduled_for)}` : undefined}>
                              {formatDateTime(job.created_at)}
                              {job.finished_at ? <div className="text-[11px] text-ink-3">完成 {formatDateTime(job.finished_at)}</div> : null}
                            </td>
                            <td className="whitespace-nowrap px-3 py-2">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <button
                                  type="button"
                                  className="rounded-md border border-line px-2 py-1 text-[11px] text-ink-2 hover:bg-slate-50"
                                  onClick={() => void toggleAttempts(job.id)}
                                >
                                  {expanded ? "收起尝试" : "尝试记录"}
                                </button>
                                {job.status === "failed" || job.status === "dead" ? (
                                  <button
                                    type="button"
                                    className="rounded-md border border-brand/40 bg-brand-soft/50 px-2 py-1 text-[11px] font-medium text-brand-strong hover:bg-brand-soft disabled:opacity-50"
                                    disabled={rowBusy === job.id}
                                    onClick={() => void handleRowAction(job, "retry")}
                                  >
                                    重试
                                  </button>
                                ) : null}
                                {job.status === "queued" ? (
                                  <button
                                    type="button"
                                    className="rounded-md border border-rose-200 px-2 py-1 text-[11px] text-rose-700 hover:bg-rose-50 disabled:opacity-50"
                                    disabled={rowBusy === job.id}
                                    onClick={() => void handleRowAction(job, "cancel")}
                                  >
                                    取消
                                  </button>
                                ) : null}
                              </div>
                            </td>
                          </tr>
                          {expanded ? (
                            <tr className="bg-surface-2/30">
                              <td colSpan={8} className="px-3 py-3">
                                <div className="mb-1.5 flex items-center justify-between">
                                  <span className="text-[11px] font-medium text-ink-2">尝试记录（collection_attempts，最新在前）</span>
                                  <span className="text-[11px] text-ink-3">
                                    队列元信息：dedupe={job.dedupe_key ?? "—"} · adapter={job.adapter ?? "—"} · payload=
                                    {JSON.stringify(job.payload)}
                                  </span>
                                </div>
                                {attemptState?.loading ? (
                                  <div className="skeleton h-12 w-full" />
                                ) : attemptState?.error ? (
                                  <ErrorBlock title="加载尝试记录失败" message={errorMessage(attemptState.error)} />
                                ) : attemptState && attemptState.items.length === 0 ? (
                                  <p className="text-xs text-ink-3">暂无尝试记录（任务尚未被 worker 认领，或已取消/尚未执行）。</p>
                                ) : attemptState ? (
                                  <div className="overflow-x-auto rounded-lg border border-line bg-surface">
                                    <table className="w-full min-w-[880px] text-left text-[11px]">
                                      <thead className="bg-surface-2/60 text-ink-2">
                                        <tr>
                                          <th className="px-2 py-1.5 font-medium">#</th>
                                          <th className="px-2 py-1.5 font-medium">结果</th>
                                          <th className="px-2 py-1.5 font-medium">HTTP</th>
                                          <th className="px-2 py-1.5 font-medium">adapter</th>
                                          <th className="px-2 py-1.5 text-right font-medium">耗时 ms</th>
                                          <th className="px-2 py-1.5 text-right font-medium">返回/入库条数</th>
                                          <th className="px-2 py-1.5 font-medium">错误</th>
                                          <th className="px-2 py-1.5 font-medium">时间</th>
                                        </tr>
                                      </thead>
                                      <tbody className="divide-y divide-line">
                                        {attemptState.items.map((attempt) => (
                                          <tr key={attempt.id} className="align-top">
                                            <td className="px-2 py-1.5 tabular-nums">{attempt.attempt_no}</td>
                                            <td className="px-2 py-1.5">
                                              <span className={clsx("chip", attempt.ok ? "bg-emerald-50 text-emerald-700" : "bg-rose-50 text-rose-700")}>
                                                {attempt.ok ? "成功" : "失败"}
                                              </span>
                                            </td>
                                            <td className="px-2 py-1.5 tabular-nums">{attempt.http_status ?? "—"}</td>
                                            <td className="px-2 py-1.5">{attempt.adapter ?? "—"}</td>
                                            <td className="px-2 py-1.5 text-right tabular-nums">{attempt.duration_ms ?? "—"}</td>
                                            <td className="px-2 py-1.5 text-right tabular-nums">{attempt.items_count ?? "—"}</td>
                                            <td className="max-w-64 px-2 py-1.5 text-rose-700">
                                              {attempt.error ? <span className="break-all">{attempt.error}</span> : "—"}
                                              {attempt.request_info && Object.keys(attempt.request_info).length ? (
                                                <details className="mt-1 text-ink-3">
                                                  <summary className="cursor-pointer">request_info</summary>
                                                  <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap break-all rounded bg-surface-2/60 p-1.5">
                                                    {JSON.stringify(attempt.request_info, null, 2)}
                                                  </pre>
                                                </details>
                                              ) : null}
                                            </td>
                                            <td className="whitespace-nowrap px-2 py-1.5 text-ink-2">{formatDateTime(attempt.created_at)}</td>
                                          </tr>
                                        ))}
                                      </tbody>
                                    </table>
                                  </div>
                                ) : null}
                              </td>
                            </tr>
                          ) : null}
                        </FragmentRow>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            ) : null}

            {jobs && jobs.total > 0 ? (
              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line px-3 py-2 text-xs text-ink-2">
                <span>
                  共 <span className="font-semibold text-ink">{jobs.total}</span> 条 · 第 {jobs.page} / {Math.max(1, jobs.pages)} 页
                  {jobs.generated_at ? <span className="ml-2 text-ink-3">更新于 {formatDateTime(jobs.generated_at)}</span> : null}
                </span>
                <span className="flex items-center gap-2">
                  <button
                    type="button"
                    className="btn-ghost px-2.5 py-1 text-xs"
                    disabled={jobs.page <= 1}
                    onClick={() => setFilters((prev) => ({ ...prev, page: prev.page - 1 }))}
                  >
                    上一页
                  </button>
                  <button
                    type="button"
                    className="btn-ghost px-2.5 py-1 text-xs"
                    disabled={jobs.page >= jobs.pages}
                    onClick={() => setFilters((prev) => ({ ...prev, page: prev.page + 1 }))}
                  >
                    下一页
                  </button>
                </span>
              </div>
            ) : null}
          </div>
        </>
      ) : (
        /* ------------------------------------------------ 数据导入 */
        <div className="flex flex-col gap-4">
          <div className="flex flex-wrap items-center gap-2">
            {IMPORT_KINDS.map((item) => (
              <button
                key={item.key}
                type="button"
                onClick={() => switchImportKind(item.key)}
                className={clsx(
                  "rounded-lg border px-3 py-2 text-left text-xs transition-colors",
                  importKind === item.key ? "border-brand bg-brand-soft/50" : "border-line bg-surface hover:bg-slate-50",
                )}
                aria-pressed={importKind === item.key}
              >
                <div className="font-semibold text-ink">导入{item.label}</div>
                <div className="mt-0.5 text-[11px] text-ink-3">{item.hint}</div>
              </button>
            ))}
          </div>

          {templatesError ? (
            <ErrorBlock title="加载导入模板说明失败" message={errorMessage(templatesError)} />
          ) : !templates || !currentTemplate ? (
            <div className="skeleton h-40 w-full" />
          ) : (
            <>
              <div className="panel space-y-3 p-4">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <h2 className="text-sm font-semibold text-ink">
                      {currentTemplate.label}导入模板（{currentTemplate.filename}）
                    </h2>
                    <p className="mt-1 text-xs text-ink-2">{currentTemplate.description}</p>
                  </div>
                  <a href={buildImportTemplateUrl(currentTemplate.kind)} download={currentTemplate.filename} className="btn-primary px-3 py-1.5 text-xs">
                    下载 CSV 模板
                  </a>
                </div>
                <ul className="list-disc space-y-1 pl-5 text-[11px] leading-5 text-ink-2">
                  {currentTemplate.notes.map((note) => (
                    <li key={note}>{note}</li>
                  ))}
                  <li>
                    支持 CSV（UTF-8 / GBK）与 XLSX；单个文件 ≤ {templates.max_file_mb} MB、≤ {templates.max_rows} 行；任一行不合法则整批拒绝且不写入任何数据。
                  </li>
                </ul>
                <div className="overflow-x-auto rounded-lg border border-line">
                  <table className="w-full min-w-[720px] text-left text-[11px]">
                    <thead className="bg-surface-2/60 text-ink-2">
                      <tr>
                        <th className="px-2.5 py-1.5 font-medium">列名</th>
                        <th className="px-2.5 py-1.5 font-medium">必填</th>
                        <th className="px-2.5 py-1.5 font-medium">说明</th>
                        <th className="px-2.5 py-1.5 font-medium">示例</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-line">
                      {currentTemplate.columns.map((column) => (
                        <tr key={column.name}>
                          <td className="whitespace-nowrap px-2.5 py-1.5 font-mono text-ink">{column.name}</td>
                          <td className="px-2.5 py-1.5">
                            {column.required ? (
                              <span className="chip bg-rose-50 text-rose-700">必填</span>
                            ) : (
                              <span className="text-ink-3">可选</span>
                            )}
                          </td>
                          <td className="px-2.5 py-1.5 text-ink-2">{column.description}</td>
                          <td className="max-w-52 truncate px-2.5 py-1.5 text-ink-3" title={column.example}>
                            {column.example || "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="panel space-y-3 p-4">
                <h2 className="text-sm font-semibold text-ink">上传文件并导入</h2>
                <div className="flex flex-wrap items-end gap-3">
                  <label className="flex flex-col gap-1 text-[11px] text-ink-3">
                    选择文件（.csv / .xlsx）
                    <input
                      ref={fileInputRef}
                      type="file"
                      accept=".csv,.xlsx"
                      onChange={handleFileChange}
                      className="block w-72 text-xs text-ink-2 file:mr-2 file:rounded-md file:border file:border-line file:bg-surface file:px-2.5 file:py-1.5 file:text-xs file:text-ink"
                    />
                  </label>
                  <button
                    type="button"
                    className="btn-primary px-3.5 py-2 text-xs"
                    disabled={!file || importBusy}
                    onClick={() => void handleImport()}
                  >
                    {importBusy ? "校验并导入中…" : "上传并导入"}
                  </button>
                  {file ? (
                    <span className="text-[11px] text-ink-3">
                      已选择：{file.name}（{(file.size / 1024).toFixed(1)} KB）
                    </span>
                  ) : null}
                </div>
                <p className="text-[11px] text-ink-3">
                  导入数据在账号池 / 作品库中会显示「导入」来源标识；重复导入按主键幂等更新，不新增重复行。
                </p>

                {importError ? (
                  <div className="space-y-2">
                    <ErrorBlock
                      title={importErrorDetails ? "校验失败：整批未写入" : "导入失败"}
                      message={
                        importErrorDetails
                          ? `共 ${importErrorDetails.errorCount} 处错误（数据行 ${importErrorDetails.totalRows} 行）。请修正下列问题后重新上传。`
                          : importError
                      }
                    />
                    {importErrorDetails ? (
                      <div className="max-h-80 overflow-auto rounded-lg border border-rose-200 bg-rose-50/30">
                        <table className="w-full min-w-[640px] text-left text-[11px]">
                          <thead className="bg-rose-50 text-rose-800">
                            <tr>
                              <th className="px-2.5 py-1.5 font-medium">行号</th>
                              <th className="px-2.5 py-1.5 font-medium">字段</th>
                              <th className="px-2.5 py-1.5 font-medium">问题</th>
                              <th className="px-2.5 py-1.5 font-medium">原始值</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-rose-100">
                            {importErrorDetails.errors.map((item, index) => (
                              <tr key={`${item.row}-${item.field ?? ""}-${index}`}>
                                <td className="whitespace-nowrap px-2.5 py-1.5 tabular-nums text-ink-2">第 {item.row} 行</td>
                                <td className="whitespace-nowrap px-2.5 py-1.5 font-mono text-ink-2">{item.field ?? "—"}</td>
                                <td className="px-2.5 py-1.5 text-rose-800">{item.message}</td>
                                <td className="max-w-48 truncate px-2.5 py-1.5 text-ink-3" title={item.value ?? undefined}>
                                  {item.value ?? "—"}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    ) : null}
                  </div>
                ) : null}

                {importResult ? (
                  <div className="space-y-2 rounded-lg border border-emerald-200 bg-emerald-50/50 p-3 text-xs text-emerald-800">
                    <div className="font-semibold">
                      导入成功：{importResult.label}共 {importResult.total_rows} 行，新建 {importResult.created} 条、更新 {importResult.updated} 条
                      （来源标记 source={importResult.source}）。
                    </div>
                    <div>
                      耗时/完成时间：{formatDateTime(importResult.imported_at)}
                      {importResult.tracks_created && importResult.tracks_created.length
                        ? ` · 自动新建赛道：${importResult.tracks_created.join("、")}`
                        : ""}
                    </div>
                    <div className="flex flex-wrap items-center gap-3 text-brand-strong">
                      <Link href={importKind === "accounts" ? "/accounts" : importKind === "works" ? "/works" : "/comments"} className="underline underline-offset-2">
                        {importKind === "accounts" ? "前往账号池查看 →" : importKind === "works" ? "前往作品库查看 →" : "前往评论洞察查看 →"}
                      </Link>
                      <button type="button" className="text-ink-2 underline underline-offset-2" onClick={() => setImportResult(null)}>
                        继续导入其他文件
                      </button>
                    </div>
                  </div>
                ) : null}
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}

/** 表格中一行任务 + 可展开的尝试记录行（避免嵌套 Fragment 时的 key 警告）。 */
function FragmentRow({ children }: { children: ReactNode }) {
  return <>{children}</>;
}
