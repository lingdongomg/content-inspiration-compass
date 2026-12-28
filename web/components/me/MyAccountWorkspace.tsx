"use client";

import { useCallback, useEffect, useRef, useState, type ChangeEvent, type FormEvent } from "react";
import Link from "next/link";
import clsx from "clsx";
import { ErrorBlock } from "@/components/ui/AsyncStates";
import { CommentsWorkspace } from "@/components/comments/CommentsWorkspace";
import { ReviewPlanPanel } from "@/components/me/ReviewPlanPanel";
import {
  ApiError,
  bindMeAccount,
  buildMyWorksTemplateUrl,
  createMyWork,
  deleteMyWork,
  getMetricDefinitions,
  getMyOverview,
  getMyWork,
  getMyWorkBenchmark,
  importMyWorks,
  listAccounts,
  listMyWorks,
  recomputeMyBaseline,
  switchMeAccount,
  unbindMeAccount,
  updateMyWork,
  addMyWorkSnapshot,
  type AccountListItem,
  type BaselineState,
  type ImportErrorDetail,
  type MetricDefinitions,
  type MyOverview,
  type MyWorkBenchmark,
  type MyWorkDetail,
  type MyWorkListResult,
  type MyWorkStage,
  type MyWorksImportResult,
} from "@/lib/api";
import { errorMessage, formatCompact, formatCount, formatDateTime } from "@/lib/format";

const INPUT_CLS =
  "w-full rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs text-ink placeholder:text-ink-3 outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring";
const SELECT_CLS =
  "rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-50";

const BASELINE_CHIP: Record<BaselineState, string> = {
  above: "bg-emerald-50 text-emerald-700",
  on_track: "bg-sky-50 text-sky-700",
  below: "bg-rose-50 text-rose-700",
  unknown: "bg-slate-100 text-slate-600",
};
const BASELINE_LABEL: Record<BaselineState, string> = { above: "超预期", on_track: "符合预期", below: "低于预期", unknown: "样本不足" };
const SOURCE_LABEL: Record<string, string> = { import: "导入", manual: "手动", collector: "采集", official_cli: "官方导出" };
const STAGE_OPTIONS: { value: MyWorkStage; label: string }[] = [
  { value: "2h", label: "2h（发布后 2 小时）" },
  { value: "24h", label: "24h（发布后 24 小时）" },
  { value: "72h", label: "72h（发布后 72 小时）" },
  { value: "7d", label: "7d（发布后 7 天）" },
  { value: "manual", label: "manual（手动记录）" },
];

type Notice = { text: string; tone: "ok" | "error"; href?: string };

function NoticeBar({ notice, onClose }: { notice: Notice; onClose: () => void }) {
  return (
    <div
      className={clsx(
        "flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-xs",
        notice.tone === "error"
          ? "border-rose-200 bg-rose-50/70 text-rose-700"
          : "border-brand/30 bg-brand-soft/50 text-brand-strong",
      )}
    >
      <span className="min-w-0 break-words">
        {notice.text}
        {notice.href ? (
          <Link href={notice.href} className="ml-2 underline underline-offset-2">
            查看
          </Link>
        ) : null}
      </span>
      <button type="button" className="text-ink-2 hover:text-ink" onClick={onClose}>
        关闭
      </button>
    </div>
  );
}

function MetricTile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-xl border border-line bg-surface px-3.5 py-3">
      <div className="text-[11px] text-ink-3">{label}</div>
      <div className="mt-1 text-lg font-semibold text-ink">{value}</div>
      {hint ? <div className="mt-0.5 text-[11px] text-ink-3">{hint}</div> : null}
    </div>
  );
}

function pct(value: number | null): string {
  return value === null ? "—" : `${(value * 100).toFixed(1)}%`;
}

async function fileErrorDetails(err: unknown): Promise<{ message: string; errors: ImportErrorDetail[]; count: number } | null> {
  if (err instanceof ApiError && err.code === "IMPORT_VALIDATION_FAILED") {
    const details = err.details as { errors?: ImportErrorDetail[]; error_count?: number } | undefined;
    return { message: err.message, errors: details?.errors ?? [], count: details?.error_count ?? 0 };
  }
  return null;
}

const EMPTY_CREATE = {
  share_url: "",
  platform_work_id: "",
  title: "",
  publish_time: "",
  duration_sec: "",
  play_count: "",
  digg_count: "",
  comment_count: "",
  collect_count: "",
  share_count: "",
  follower_gain: "",
  completion_rate: "",
  avg_watch_sec: "",
  bounce_2s_rate: "",
};

const EMPTY_EDIT = {
  title: "",
  publish_time: "",
  duration_sec: "",
  play_count: "",
  digg_count: "",
  comment_count: "",
  collect_count: "",
  share_count: "",
  follower_gain: "",
  completion_rate: "",
  avg_watch_sec: "",
  bounce_2s_rate: "",
};

const EMPTY_SNAPSHOT = { stage: "24h" as MyWorkStage, play_count: "", digg_count: "", comment_count: "", collect_count: "", share_count: "", follower_gain: "" };

export function MyAccountWorkspace() {
  const [overview, setOverview] = useState<MyOverview | null>(null);
  const [overviewError, setOverviewError] = useState<unknown>(null);
  const [accounts, setAccounts] = useState<AccountListItem[]>([]);
  const [bindAccountId, setBindAccountId] = useState("");
  const [bindBusy, setBindBusy] = useState(false);
  const [definitions, setDefinitions] = useState<MetricDefinitions | null>(null);

  const [filters, setFilters] = useState<{ attribution_tag: string; baseline_state: string; source: string; q: string }>({
    attribution_tag: "",
    baseline_state: "",
    source: "",
    q: "",
  });
  const [qInput, setQInput] = useState("");
  const [page, setPage] = useState(1);
  const [list, setList] = useState<MyWorkListResult | null>(null);
  const [listLoading, setListLoading] = useState(false);
  const [listError, setListError] = useState<unknown>(null);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<MyWorkDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<unknown>(null);
  const [benchmark, setBenchmark] = useState<MyWorkBenchmark | null>(null);
  const [benchmarkError, setBenchmarkError] = useState<unknown>(null);
  const [reloadTick, setReloadTick] = useState(0);

  const [notice, setNotice] = useState<Notice | null>(null);
  const [actionBusy, setActionBusy] = useState<string | null>(null);

  // 导入
  const [importFile, setImportFile] = useState<File | null>(null);
  const [importBusy, setImportBusy] = useState(false);
  const [importResult, setImportResult] = useState<MyWorksImportResult | null>(null);
  const [importErrors, setImportErrors] = useState<{ message: string; count: number; errors: ImportErrorDetail[] } | null>(null);
  const [importErrorText, setImportErrorText] = useState<string | null>(null);
  const importInputRef = useRef<HTMLInputElement | null>(null);

  // 新建 / 编辑 / 快照 / 标签
  const [createOpen, setCreateOpen] = useState(false);
  const [createForm, setCreateForm] = useState({ ...EMPTY_CREATE });
  const [editOpen, setEditOpen] = useState(false);
  const [editForm, setEditForm] = useState({ ...EMPTY_EDIT });
  const [snapshotForm, setSnapshotForm] = useState({ ...EMPTY_SNAPSHOT });
  const [tagDraft, setTagDraft] = useState<string[]>([]);
  const [customTag, setCustomTag] = useState("");

  const presets = overview?.attribution_presets ?? ["选题", "标题", "封面", "前3秒", "结构", "时长", "发布时间", "音乐"];
  const [urlReady, setUrlReady] = useState(false);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const work = params.get("work");
    if (work) setSelectedId(work);
    setUrlReady(true);
  }, []);

  const loadOverview = useCallback(async () => {
    try {
      const data = await getMyOverview();
      setOverview(data);
      setOverviewError(null);
    } catch (err) {
      setOverviewError(err);
    }
  }, []);

  useEffect(() => {
    void loadOverview();
    getMetricDefinitions().then(setDefinitions).catch(() => setDefinitions(null));
    listAccounts({ page_size: 100, sort: "followers", order: "desc" })
      .then((res) => {
        setAccounts(res.items);
        setBindAccountId((current) => current || res.items[0]?.id || "");
      })
      .catch(() => setAccounts([]));
  }, [loadOverview]);

  const loadList = useCallback(async () => {
    if (!overview?.account) return;
    setListLoading(true);
    try {
      const data = await listMyWorks({
        attribution_tag: filters.attribution_tag || undefined,
        baseline_state: (filters.baseline_state || undefined) as BaselineState | undefined,
        source: filters.source || undefined,
        q: filters.q || undefined,
        page,
        page_size: 10,
      });
      setList(data);
      setListError(null);
    } catch (err) {
      setListError(err);
    } finally {
      setListLoading(false);
    }
  }, [overview?.account, filters, page]);

  useEffect(() => {
    if (!urlReady || !overview?.account) return;
    void loadList();
  }, [urlReady, overview?.account, loadList, reloadTick]);

  const loadDetail = useCallback(async (id: string) => {
    setDetailLoading(true);
    setBenchmark(null);
    setBenchmarkError(null);
    try {
      const [work, bench] = await Promise.all([getMyWork(id), getMyWorkBenchmark(id).catch((err) => { setBenchmarkError(err); return null; })]);
      setDetail(work);
      setDetailError(null);
      setBenchmark(bench);
      setEditForm({
        title: work.title ?? "",
        publish_time: work.publish_time ?? "",
        duration_sec: work.duration_sec === null ? "" : String(work.duration_sec),
        play_count: work.play_count === null ? "" : String(work.play_count),
        digg_count: work.digg_count === null ? "" : String(work.digg_count),
        comment_count: work.comment_count === null ? "" : String(work.comment_count),
        collect_count: work.collect_count === null ? "" : String(work.collect_count),
        share_count: work.share_count === null ? "" : String(work.share_count),
        follower_gain: work.follower_gain === null ? "" : String(work.follower_gain),
        completion_rate: work.completion_rate === null ? "" : String(work.completion_rate),
        avg_watch_sec: work.avg_watch_sec === null ? "" : String(work.avg_watch_sec),
        bounce_2s_rate: work.bounce_2s_rate === null ? "" : String(work.bounce_2s_rate),
      });
      setTagDraft(work.attribution_tags);
      setEditOpen(false);
    } catch (err) {
      setDetailError(err);
      setDetail(null);
    } finally {
      setDetailLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!urlReady || !selectedId || !overview?.account) return;
    void loadDetail(selectedId);
  }, [urlReady, selectedId, overview?.account, reloadTick, loadDetail]);

  const selectWork = useCallback((id: string | null) => {
    setSelectedId(id);
    setNotice(null);
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      if (id) url.searchParams.set("work", id);
      else url.searchParams.delete("work");
      window.history.replaceState({}, "", `${url.pathname}${url.search}`);
    }
  }, []);

  const refreshAll = useCallback(() => {
    setReloadTick((tick) => tick + 1);
    void loadOverview();
  }, [loadOverview]);

  // ------------------------------------------------------------------ 绑定/解绑

  const handleBind = useCallback(async () => {
    if (!bindAccountId || bindBusy) return;
    setBindBusy(true);
    setNotice(null);
    try {
      const data = await bindMeAccount(bindAccountId);
      setOverview(data);
      setSelectedId(null);
      setFilters({ attribution_tag: "", baseline_state: "", source: "", q: "" });
      setPage(1);
      setNotice({ text: `已将「${data.account?.nickname ?? bindAccountId}」设为我的账号（role=me）并切换为当前激活账号；其他我的账号保留。`, tone: "ok" });
      setReloadTick((tick) => tick + 1);
    } catch (err) {
      setNotice({ text: `设置我的账号失败：${errorMessage(err)}`, tone: "error" });
    } finally {
      setBindBusy(false);
    }
  }, [bindAccountId, bindBusy]);

  const handleSwitch = useCallback(
    async (targetId: string) => {
      if (!targetId || bindBusy || targetId === overview?.account?.id) return;
      setBindBusy(true);
      setNotice(null);
      try {
        const data = await switchMeAccount(targetId);
        setOverview(data);
        setSelectedId(null);
        setDetail(null);
        setList(null);
        setBenchmark(null);
        setFilters({ attribution_tag: "", baseline_state: "", source: "", q: "" });
        setPage(1);
        setNotice({ text: `已切换到「${data.account?.nickname ?? targetId}」，概览、作品列表与复盘计划已刷新。`, tone: "ok" });
        setReloadTick((tick) => tick + 1);
      } catch (err) {
        setNotice({ text: `切换账号失败：${errorMessage(err)}`, tone: "error" });
      } finally {
        setBindBusy(false);
      }
    },
    [bindBusy, overview?.account?.id],
  );

  const handleUnbind = useCallback(async () => {
    if (bindBusy) return;
    if (typeof window !== "undefined" && !window.confirm("解绑我的账号只把角色改回 benchmark，不会删除历史作品与对标数据。确认解绑？")) return;
    setBindBusy(true);
    setNotice(null);
    try {
      const res = await unbindMeAccount();
      const fallback = res.active_account_id
        ? `；当前激活账号已回退为 ${res.active_account_id.slice(0, 8)}…`
        : "；当前没有其他我的账号，概览回到未绑定状态";
      setNotice({ text: `${res.message}（保留历史作品 ${res.works_preserved} 条）${fallback}`, tone: "ok" });
      setSelectedId(null);
      setDetail(null);
      setList(null);
      await loadOverview();
    } catch (err) {
      setNotice({ text: `解绑失败：${errorMessage(err)}`, tone: "error" });
    } finally {
      setBindBusy(false);
    }
  }, [bindBusy, loadOverview]);

  // ------------------------------------------------------------------ 导入

  const handleFileChange = useCallback((event: ChangeEvent<HTMLInputElement>) => {
    setImportFile(event.target.files?.[0] ?? null);
    setImportResult(null);
    setImportErrors(null);
    setImportErrorText(null);
  }, []);

  const handleImport = useCallback(async () => {
    if (!importFile || importBusy) return;
    setImportBusy(true);
    setImportResult(null);
    setImportErrors(null);
    setImportErrorText(null);
    setNotice(null);
    try {
      const res = await importMyWorks(importFile);
      setImportResult(res);
      setImportFile(null);
      if (importInputRef.current) importInputRef.current.value = "";
      setPage(1);
      refreshAll();
      setNotice({ text: `导入成功：共 ${res.total_rows} 行，新建 ${res.created} 条、更新 ${res.updated} 条，失败 ${res.failed} 条（source=import）。`, tone: "ok" });
    } catch (err) {
      const details = await fileErrorDetails(err);
      if (details) setImportErrors(details);
      else setImportErrorText(errorMessage(err));
    } finally {
      setImportBusy(false);
    }
  }, [importFile, importBusy, refreshAll]);

  // ------------------------------------------------------------------ 新建 / 编辑 / 删除

  const payloadFromForm = (form: Record<string, string>) => {
    const payload: Record<string, string> = {};
    for (const [key, value] of Object.entries(form)) {
      if (value.trim() !== "") payload[key] = value.trim();
    }
    return payload;
  };

  const handleCreate = useCallback(
    async (event: FormEvent) => {
      event.preventDefault();
      if (actionBusy) return;
      if (!createForm.title.trim()) {
        setNotice({ text: "请填写标题", tone: "error" });
        return;
      }
      if (!createForm.platform_work_id.trim() && !createForm.share_url.trim()) {
        setNotice({ text: "请填写作品链接或作品ID（至少一个）", tone: "error" });
        return;
      }
      setActionBusy("create");
      setNotice(null);
      try {
        const payload = payloadFromForm(createForm);
        // 发布时间统一传字符串（YYYY-MM-DD 或 ISO）
        const work = await createMyWork(payload as never);
        setCreateOpen(false);
        setCreateForm({ ...EMPTY_CREATE });
        setNotice({ text: `已新建我的作品「${work.title ?? ""}」（source=manual），并自动重算超预期判定。`, tone: "ok" });
        refreshAll();
        selectWork(work.id);
      } catch (err) {
        setNotice({ text: `新建失败：${errorMessage(err)}`, tone: "error" });
      } finally {
        setActionBusy(null);
      }
    },
    [actionBusy, createForm, refreshAll, selectWork],
  );

  const handleSaveEdit = useCallback(async () => {
    if (!detail || actionBusy) return;
    setActionBusy("edit");
    setNotice(null);
    try {
      const payload: Record<string, string | null> = {};
      for (const [key, value] of Object.entries(editForm)) {
        payload[key] = value.trim() === "" ? null : value.trim();
      }
      const updated = await updateMyWork(detail.id, payload as never);
      setDetail(updated);
      setEditOpen(false);
      setNotice({ text: "我的作品已保存；超预期判定已同步更新。", tone: "ok" });
      refreshAll();
      void loadDetail(detail.id);
    } catch (err) {
      setNotice({ text: `保存失败：${errorMessage(err)}`, tone: "error" });
    } finally {
      setActionBusy(null);
    }
  }, [actionBusy, detail, editForm, loadDetail, refreshAll]);

  const handleDelete = useCallback(async () => {
    if (!detail || actionBusy) return;
    if (typeof window !== "undefined" && !window.confirm(`确认删除我的作品「${detail.title ?? detail.id}」及其快照？`)) return;
    setActionBusy("delete");
    setNotice(null);
    try {
      await deleteMyWork(detail.id);
      selectWork(null);
      setDetail(null);
      setNotice({ text: "已删除该我的作品。", tone: "ok" });
      refreshAll();
    } catch (err) {
      setNotice({ text: `删除失败：${errorMessage(err)}`, tone: "error" });
    } finally {
      setActionBusy(null);
    }
  }, [actionBusy, detail, refreshAll, selectWork]);

  // ------------------------------------------------------------------ 快照 / 基线 / 标签

  const handleSnapshot = useCallback(
    async (event: FormEvent) => {
      event.preventDefault();
      if (!detail || actionBusy) return;
      const input: Record<string, string> = { stage: snapshotForm.stage };
      for (const key of ["play_count", "digg_count", "comment_count", "collect_count", "share_count", "follower_gain"] as const) {
        if (snapshotForm[key].trim() !== "") input[key] = snapshotForm[key].trim();
      }
      if (Object.keys(input).length === 1) {
        setNotice({ text: "请至少填写一个快照指标（播放/点赞/评论/收藏/分享/涨粉）", tone: "error" });
        return;
      }
      setActionBusy("snapshot");
      setNotice(null);
      try {
        const res = await addMyWorkSnapshot(detail.id, input as never);
        const base = res.baseline;
        setNotice({
          text: `快照已保存（${res.snapshot.stage}，互动量 ${res.snapshot.engagement ?? "—"}）；当前判定：${BASELINE_LABEL[base.state]}${
            base.ratio !== null ? `（比值 ${base.ratio}）` : base.hint ? `（${base.hint}）` : ""
          }`,
          tone: "ok",
        });
        setSnapshotForm({ ...EMPTY_SNAPSHOT, stage: snapshotForm.stage });
        refreshAll();
        void loadDetail(detail.id);
      } catch (err) {
        setNotice({ text: `保存快照失败：${errorMessage(err)}`, tone: "error" });
      } finally {
        setActionBusy(null);
      }
    },
    [actionBusy, detail, loadDetail, refreshAll, snapshotForm],
  );

  const handleRecompute = useCallback(async () => {
    if (!detail || actionBusy) return;
    setActionBusy("recompute");
    setNotice(null);
    try {
      const res = await recomputeMyBaseline(detail.id);
      setNotice({
        text: `已重算超预期判定：${BASELINE_LABEL[res.state]}${res.ratio !== null ? `（比值 ${res.ratio}，中位数 ${res.median_engagement}）` : res.hint ? `（${res.hint}）` : ""}`,
        tone: "ok",
      });
      void loadDetail(detail.id);
      refreshAll();
    } catch (err) {
      setNotice({ text: `重算失败：${errorMessage(err)}`, tone: "error" });
    } finally {
      setActionBusy(null);
    }
  }, [actionBusy, detail, loadDetail, refreshAll]);

  const toggleDraftTag = useCallback((tag: string) => {
    setTagDraft((prev) => (prev.includes(tag) ? prev.filter((item) => item !== tag) : [...prev, tag]));
  }, []);

  const addCustomTag = useCallback(() => {
    const value = customTag.trim();
    if (!value) return;
    if (value.length > 20) {
      setNotice({ text: "自定义归因标签不能超过 20 个字符", tone: "error" });
      return;
    }
    setTagDraft((prev) => (prev.includes(value) ? prev : [...prev, value]));
    setCustomTag("");
  }, [customTag]);

  const handleSaveTags = useCallback(async () => {
    if (!detail || actionBusy) return;
    setActionBusy("tags");
    setNotice(null);
    try {
      const updated = await updateMyWork(detail.id, { attribution_tags: tagDraft });
      setDetail(updated);
      setNotice({ text: "归因标签已保存。", tone: "ok" });
      refreshAll();
    } catch (err) {
      setNotice({ text: `保存标签失败：${errorMessage(err)}`, tone: "error" });
    } finally {
      setActionBusy(null);
    }
  }, [actionBusy, detail, refreshAll, tagDraft]);

  const account = overview?.account ?? null;
  const worksOverview = overview?.works ?? null;
  const totalPages = list?.pages ?? 0;

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-ink">我的账号复盘</h1>
          <p className="mt-1 text-[13px] text-ink-2">
            我的账号作品数据（导入 / 手动 / 采集）→ 同赛道对标分位对比（口径说明）→ T+1/3/7 快照与超预期判定 → 归因标签 → 评论回流复盘。
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button type="button" className="btn-ghost px-3 py-1.5 text-xs" onClick={() => { refreshAll(); if (selectedId) void loadDetail(selectedId); }}>
            刷新
          </button>
          <Link href="/accounts" className="btn-ghost px-3 py-1.5 text-xs">
            账号池 →
          </Link>
        </div>
      </div>

      {notice ? <NoticeBar notice={notice} onClose={() => setNotice(null)} /> : null}

      {overviewError && !overview ? (
        <ErrorBlock
          title="加载我的账号概览失败"
          message={errorMessage(overviewError)}
          action={
            <button type="button" className="btn-primary px-3 py-1.5 text-xs" onClick={() => void loadOverview()}>
              重试
            </button>
          }
        />
      ) : !overview ? (
        <div className="skeleton h-40 w-full" />
      ) : !account ? (
        <section className="panel space-y-4 p-5">
          <div>
            <h2 className="text-base font-semibold text-ink">尚未设置我的账号</h2>
            <p className="mt-1 text-xs leading-6 text-ink-2">
              {overview.hint}「我的账号」是账号池中角色为 <span className="font-mono">me</span> 的账号；支持绑定多个我的账号组成矩阵，当前激活账号记录在设置里，切换账号后概览、作品列表与复盘计划按激活账号隔离。
              解绑或更换不会删除该账号的历史作品与对标数据；其他角色仍可通过角色筛选排除 me 账号。
            </p>
          </div>
          <div className="flex flex-wrap items-end gap-2">
            <label className="flex min-w-72 flex-col gap-1 text-[11px] text-ink-3">
              选择账号设为我的账号
              <select value={bindAccountId} onChange={(event) => setBindAccountId(event.target.value)} className={clsx(SELECT_CLS, "max-w-md")}>
                {accounts.length === 0 ? <option value="">暂无账号（请先到账号池添加）</option> : null}
                {accounts.map((item) => (
                  <option key={item.id} value={item.id}>
                    {(item.nickname || "未命名账号") + " · " + (item.role ?? "") + " · " + `${item.followers ?? "—"} 粉`}
                  </option>
                ))}
              </select>
            </label>
            <button type="button" className="btn-primary px-3.5 py-2 text-xs" disabled={!bindAccountId || bindBusy} onClick={() => void handleBind()}>
              {bindBusy ? "设置中…" : "设为我的账号"}
            </button>
            <Link href="/accounts" className="btn-ghost px-3 py-2 text-xs">
              去账号池管理 →
            </Link>
          </div>
          <p className="text-[11px] text-ink-3">也可以直接在账号池页面把任意账号的角色切换为「我的账号」。</p>
        </section>
      ) : (
        <>
          {/* 多账号矩阵切换器（P1-F8） */}
          <section className="panel space-y-2 p-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-semibold text-ink">我的账号矩阵</span>
              <div className="flex flex-wrap items-center gap-1.5">
                {(overview.accounts ?? []).map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    disabled={bindBusy || item.is_active}
                    onClick={() => void handleSwitch(item.id)}
                    className={clsx(
                      "chip border border-transparent px-2 py-1 text-xs transition",
                      item.is_active
                        ? "bg-brand-soft text-brand-strong"
                        : "bg-slate-100 text-slate-600 hover:border-line hover:bg-surface-2",
                    )}
                    title={`${item.nickname || "未命名账号"} · ${item.works_total} 条作品`}
                  >
                    {item.nickname || "未命名账号"}
                    {item.is_active ? " · 当前" : ""}
                    <span className="ml-1 text-[10px] opacity-70">{item.works_total} 作品</span>
                  </button>
                ))}
              </div>
            </div>
            <div className="flex flex-wrap items-end gap-2 border-t border-line pt-2">
              <label className="flex min-w-64 flex-col gap-1 text-[11px] text-ink-3">
                绑定其他账号为我的账号（不降级已有 me 账号）
                <select value={bindAccountId} onChange={(event) => setBindAccountId(event.target.value)} className={clsx(SELECT_CLS, "max-w-md")}>
                  {accounts.length === 0 ? <option value="">暂无账号（请先到账号池添加）</option> : null}
                  {accounts.map((item) => (
                    <option key={item.id} value={item.id}>
                      {(item.nickname || "未命名账号") + " · " + (item.role ?? "") + " · " + `${item.followers ?? "—"} 粉`}
                    </option>
                  ))}
                </select>
              </label>
              <button type="button" className="btn-ghost px-3 py-1.5 text-xs" disabled={!bindAccountId || bindBusy} onClick={() => void handleBind()}>
                {bindBusy ? "处理中…" : "绑定并激活"}
              </button>
              <span className="text-[11px] text-ink-3">当前激活：{account.nickname || "未命名账号"}；切换后概览、作品列表与复盘计划按新账号刷新。</span>
            </div>
          </section>

          {/* 账号资料与概览 */}
          <section className="panel space-y-4 p-5">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="flex min-w-0 items-center gap-3">
                {account.avatar_url ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img src={account.avatar_url} alt="" className="h-12 w-12 rounded-full border border-line object-cover" referrerPolicy="no-referrer" />
                ) : (
                  <span className="flex h-12 w-12 items-center justify-center rounded-full bg-brand-soft text-base font-semibold text-brand-strong">
                    {(account.nickname || "?").slice(0, 1)}
                  </span>
                )}
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-base font-semibold text-ink">{account.nickname || "未命名账号"}</h2>
                    <span className="chip bg-brand-soft text-brand-strong">我的账号 · me</span>
                    {account.track_name ? <span className="chip bg-sky-50 text-sky-700">赛道：{account.track_name}</span> : <span className="chip bg-slate-100 text-slate-600">未关联赛道（全平台对标池）</span>}
                  </div>
                  <p className="mt-1 text-xs text-ink-3">
                    粉丝 {formatCompact(account.followers)} · 抖音号 {account.douyin_id || "—"} · sec_uid <span className="font-mono">{account.platform_uid.slice(0, 16)}…</span>
                    {account.last_synced_at ? ` · 最近同步 ${formatDateTime(account.last_synced_at)}` : ""}
                  </p>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Link href={`/accounts/${account.id}`} className="btn-ghost px-2.5 py-1.5 text-xs">
                  账号画像卡 →
                </Link>
                <button type="button" className="btn-ghost px-2.5 py-1.5 text-xs" disabled={bindBusy} onClick={() => void handleUnbind()}>
                  解绑我的账号
                </button>
              </div>
            </div>
            <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
              <MetricTile label="我的作品" value={formatCount(worksOverview?.total ?? 0)} hint={`近 30 天最新发布 ${worksOverview?.latest_publish_time ? formatDateTime(worksOverview.latest_publish_time) : "—"}`} />
              <MetricTile label="总播放量" value={formatCompact(worksOverview?.total_play ?? 0)} hint="导入/手动数据汇总" />
              <MetricTile label="总互动量 E" value={formatCompact((worksOverview?.total_digg ?? 0) + (worksOverview?.total_comment ?? 0) + (worksOverview?.total_collect ?? 0) + (worksOverview?.total_share ?? 0))} hint="点赞+评论+收藏+分享" />
              <MetricTile label="平均完播率" value={pct(worksOverview?.avg_completion_rate ?? null)} hint={`平均播放 ${worksOverview?.avg_watch_sec ?? "—"}s · 2s 跳出 ${pct(worksOverview?.avg_bounce_2s_rate ?? null)}`} />
              <MetricTile label="累计涨粉" value={formatCount(worksOverview?.total_follower_gain ?? 0)} hint="导入/手动数据汇总" />
              <MetricTile
                label="超预期判定分布"
                value={`${worksOverview?.baselines.above ?? 0} 超 / ${worksOverview?.baselines.on_track ?? 0} 合 / ${worksOverview?.baselines.below ?? 0} 低`}
                hint={`样本不足 ${worksOverview?.baselines.unknown ?? 0} 条（历史 <20 条）`}
              />
            </div>
            <div className="flex flex-wrap items-center gap-2 text-[11px] text-ink-3">
              <span>数据来源状态：</span>
              <span className="chip bg-sky-50 text-sky-700">导入 {worksOverview?.sources.import ?? 0}</span>
              <span className="chip bg-slate-100 text-slate-700">手动 {worksOverview?.sources.manual ?? 0}</span>
              <span className="chip bg-amber-50 text-amber-800">采集 {worksOverview?.sources.collector ?? 0}</span>
              {worksOverview?.total === 0 && overview.hint ? <span className="text-amber-700">{overview.hint}</span> : null}
            </div>
          </section>

          {/* T+3 / T+7 复盘计划 */}
          <ReviewPlanPanel accountId={account.id} onChanged={() => void loadOverview()} />

          {/* 导入 / 新建 / 筛选 */}
          <section className="panel space-y-3 p-4">
            <div className="flex flex-wrap items-center gap-2">
              <a href={buildMyWorksTemplateUrl()} download="tracklens_my_works_template.csv" className="btn-ghost px-2.5 py-1.5 text-xs">
                下载导入模板 CSV
              </a>
              <label className="flex items-center gap-2 text-[11px] text-ink-3">
                <input
                  ref={importInputRef}
                  type="file"
                  accept=".csv,.xlsx"
                  onChange={handleFileChange}
                  className="block w-56 text-xs text-ink-2 file:mr-2 file:rounded-md file:border file:border-line file:bg-surface file:px-2 file:py-1 file:text-xs file:text-ink"
                />
              </label>
              <button type="button" className="btn-primary px-3 py-1.5 text-xs" disabled={!importFile || importBusy} onClick={() => void handleImport()}>
                {importBusy ? "校验并导入中…" : "导入我的作品"}
              </button>
              <button type="button" className="btn-ghost px-3 py-1.5 text-xs" onClick={() => setCreateOpen((v) => !v)}>
                {createOpen ? "收起新建" : "＋ 新建我的作品"}
              </button>
              <span className="ml-auto text-[11px] text-ink-3">模板字段：作品链接或作品ID、标题、发布时间、时长、播放量、点赞、评论、收藏、分享、涨粉、完播率、平均播放时长、2秒跳出率</span>
            </div>

            {importResult ? (
              <div className="rounded-lg border border-emerald-200 bg-emerald-50/50 px-3 py-2 text-xs text-emerald-800">
                导入成功：共 {importResult.total_rows} 行，新建 {importResult.created} 条、更新 {importResult.updated} 条、失败 {importResult.failed} 条（source={importResult.source}）。
                已自动重算超预期判定并关联评论回流所需的 works 行。
              </div>
            ) : null}
            {importErrorText ? <ErrorBlock title="导入失败" message={importErrorText} /> : null}
            {importErrors ? (
              <div className="space-y-2">
                <ErrorBlock title="导入校验失败：整批未写入" message={`共 ${importErrors.count} 处错误，请修正后重新上传。`} />
                <div className="max-h-64 overflow-auto rounded-lg border border-rose-200 bg-rose-50/30">
                  <table className="w-full min-w-[560px] text-left text-[11px]">
                    <thead className="bg-rose-50 text-rose-800">
                      <tr>
                        <th className="px-2.5 py-1.5 font-medium">行号</th>
                        <th className="px-2.5 py-1.5 font-medium">字段</th>
                        <th className="px-2.5 py-1.5 font-medium">原因</th>
                        <th className="px-2.5 py-1.5 font-medium">原始值</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-rose-100">
                      {importErrors.errors.map((item, index) => (
                        <tr key={`${item.row}-${item.field ?? ""}-${index}`}>
                          <td className="whitespace-nowrap px-2.5 py-1.5 text-ink-2">第 {item.row} 行</td>
                          <td className="whitespace-nowrap px-2.5 py-1.5 font-mono text-ink-2">{item.field ?? "—"}</td>
                          <td className="px-2.5 py-1.5 text-rose-800">{item.message}</td>
                          <td className="max-w-40 truncate px-2.5 py-1.5 text-ink-3" title={item.value ?? undefined}>{item.value ?? "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            ) : null}

            {createOpen ? (
              <form onSubmit={(event) => void handleCreate(event)} className="space-y-2 rounded-lg border border-line bg-surface-2/40 p-3">
                <div className="text-xs font-semibold text-ink">手动新建我的作品（平台作品 ID 或作品链接至少填一个；标题必填）</div>
                <div className="grid gap-2 md:grid-cols-3">
                  <input value={createForm.title} onChange={(e) => setCreateForm((p) => ({ ...p, title: e.target.value }))} placeholder="标题（必填）" className={INPUT_CLS} />
                  <input value={createForm.platform_work_id} onChange={(e) => setCreateForm((p) => ({ ...p, platform_work_id: e.target.value }))} placeholder="作品ID（如 7430...）" className={INPUT_CLS} />
                  <input value={createForm.share_url} onChange={(e) => setCreateForm((p) => ({ ...p, share_url: e.target.value }))} placeholder="作品链接（可替代作品ID）" className={INPUT_CLS} />
                  <input value={createForm.publish_time} onChange={(e) => setCreateForm((p) => ({ ...p, publish_time: e.target.value }))} placeholder="发布时间（YYYY-MM-DD HH:MM）" className={INPUT_CLS} />
                  <input value={createForm.duration_sec} onChange={(e) => setCreateForm((p) => ({ ...p, duration_sec: e.target.value }))} placeholder="时长（秒）" className={INPUT_CLS} />
                  <input value={createForm.play_count} onChange={(e) => setCreateForm((p) => ({ ...p, play_count: e.target.value }))} placeholder="播放量" className={INPUT_CLS} />
                  <input value={createForm.digg_count} onChange={(e) => setCreateForm((p) => ({ ...p, digg_count: e.target.value }))} placeholder="点赞" className={INPUT_CLS} />
                  <input value={createForm.comment_count} onChange={(e) => setCreateForm((p) => ({ ...p, comment_count: e.target.value }))} placeholder="评论" className={INPUT_CLS} />
                  <input value={createForm.collect_count} onChange={(e) => setCreateForm((p) => ({ ...p, collect_count: e.target.value }))} placeholder="收藏" className={INPUT_CLS} />
                  <input value={createForm.share_count} onChange={(e) => setCreateForm((p) => ({ ...p, share_count: e.target.value }))} placeholder="分享" className={INPUT_CLS} />
                  <input value={createForm.follower_gain} onChange={(e) => setCreateForm((p) => ({ ...p, follower_gain: e.target.value }))} placeholder="涨粉" className={INPUT_CLS} />
                  <input value={createForm.completion_rate} onChange={(e) => setCreateForm((p) => ({ ...p, completion_rate: e.target.value }))} placeholder="完播率（0.35 或 35%）" className={INPUT_CLS} />
                  <input value={createForm.avg_watch_sec} onChange={(e) => setCreateForm((p) => ({ ...p, avg_watch_sec: e.target.value }))} placeholder="平均播放时长（秒）" className={INPUT_CLS} />
                  <input value={createForm.bounce_2s_rate} onChange={(e) => setCreateForm((p) => ({ ...p, bounce_2s_rate: e.target.value }))} placeholder="2秒跳出率（0.28 或 28%）" className={INPUT_CLS} />
                </div>
                <div className="flex items-center gap-2">
                  <button type="submit" className="btn-primary px-3 py-1.5 text-xs" disabled={actionBusy === "create"}>
                    {actionBusy === "create" ? "保存中…" : "新建作品"}
                  </button>
                  <button type="button" className="btn-ghost px-3 py-1.5 text-xs" onClick={() => setCreateOpen(false)}>
                    取消
                  </button>
                </div>
              </form>
            ) : null}

            <div className="flex flex-wrap items-end gap-2 border-t border-line pt-3">
              <label className="flex flex-col gap-1 text-[11px] text-ink-3">
                归因标签
                <select value={filters.attribution_tag} onChange={(e) => { setFilters((p) => ({ ...p, attribution_tag: e.target.value })); setPage(1); }} className={SELECT_CLS}>
                  <option value="">全部标签</option>
                  {[...new Set(["选题", "标题", "封面", "前3秒", "结构", "时长", "发布时间", "音乐", ...(list?.attribution_tags_used ?? [])])].map((tag) => (
                    <option key={tag} value={tag}>{tag}</option>
                  ))}
                </select>
              </label>
              <label className="flex flex-col gap-1 text-[11px] text-ink-3">
                超预期判定
                <select value={filters.baseline_state} onChange={(e) => { setFilters((p) => ({ ...p, baseline_state: e.target.value })); setPage(1); }} className={SELECT_CLS}>
                  <option value="">全部判定</option>
                  <option value="above">超预期（≥1.5）</option>
                  <option value="on_track">符合预期（0.7–1.5）</option>
                  <option value="below">低于预期（&lt;0.7）</option>
                  <option value="unknown">样本不足</option>
                </select>
              </label>
              <label className="flex flex-col gap-1 text-[11px] text-ink-3">
                数据来源
                <select value={filters.source} onChange={(e) => { setFilters((p) => ({ ...p, source: e.target.value })); setPage(1); }} className={SELECT_CLS}>
                  <option value="">全部来源</option>
                  <option value="import">导入</option>
                  <option value="manual">手动</option>
                </select>
              </label>
              <label className="flex min-w-44 flex-col gap-1 text-[11px] text-ink-3">
                搜索标题 / 作品ID
                <input
                  value={qInput}
                  onChange={(e) => setQInput(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Enter") { setFilters((p) => ({ ...p, q: qInput })); setPage(1); } }}
                  className={clsx(INPUT_CLS, "w-48")}
                />
              </label>
              <button type="button" className="btn-primary px-3 py-1.5 text-xs" onClick={() => { setFilters((p) => ({ ...p, q: qInput })); setPage(1); }}>
                筛选
              </button>
              <button type="button" className="btn-ghost px-3 py-1.5 text-xs" onClick={() => { setFilters({ attribution_tag: "", baseline_state: "", source: "", q: "" }); setQInput(""); setPage(1); }}>
                重置
              </button>
              <span className="ml-auto text-[11px] text-ink-3">共 {formatCount(list?.total ?? 0)} 条我的作品</span>
            </div>
          </section>

          {/* 我的作品列表 */}
          <section className="panel overflow-hidden">
            {listError && !list ? (
              <div className="p-4">
                <ErrorBlock title="加载我的作品失败" message={errorMessage(listError)}
                  action={<button type="button" className="btn-primary px-3 py-1.5 text-xs" onClick={() => void loadList()}>重试</button>} />
              </div>
            ) : listLoading && !list ? (
              <div className="space-y-2 p-4">{Array.from({ length: 4 }).map((_, i) => <div key={i} className="skeleton h-10 w-full" />)}</div>
            ) : list && list.items.length === 0 ? (
              <div className="flex flex-col items-center gap-1 px-4 py-10 text-center text-xs text-ink-2">
                <span className="text-[13px] font-medium text-ink">{worksOverview?.total ? "没有符合筛选条件的作品" : "还没有我的作品数据"}</span>
                <span className="text-ink-3">{worksOverview?.total ? "可调整筛选条件或重置。" : "可下载 CSV/XLSX 模板批量导入，或点击「新建我的作品」手动录入。"}</span>
              </div>
            ) : list ? (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[980px] text-left text-xs">
                  <thead className="bg-surface-2/60 text-ink-2">
                    <tr>
                      <th className="px-3 py-2 font-medium">标题</th>
                      <th className="px-3 py-2 font-medium">发布时间</th>
                      <th className="px-3 py-2 text-right font-medium">播放</th>
                      <th className="px-3 py-2 text-right font-medium">互动 E</th>
                      <th className="px-3 py-2 text-right font-medium">涨粉</th>
                      <th className="px-3 py-2 font-medium">超预期判定</th>
                      <th className="px-3 py-2 font-medium">归因标签</th>
                      <th className="px-3 py-2 font-medium">来源</th>
                      <th className="px-3 py-2 font-medium">操作</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line">
                    {list.items.map((work) => (
                      <tr key={work.id} className={clsx("align-top hover:bg-slate-50/60", selectedId === work.id ? "bg-brand-soft/20" : "")}>
                        <td className="max-w-64 px-3 py-2">
                          <div className="line-clamp-2 font-medium text-ink" title={work.title ?? undefined}>{work.title || "（无标题）"}</div>
                          <div className="text-[11px] text-ink-3">ID {work.platform_work_id || "—"}</div>
                        </td>
                        <td className="whitespace-nowrap px-3 py-2 text-ink-2">{formatDateTime(work.publish_time)}</td>
                        <td className="px-3 py-2 text-right tabular-nums text-ink-2">{formatCount(work.play_count)}</td>
                        <td className="px-3 py-2 text-right tabular-nums font-medium text-ink">{formatCount(work.engagement)}</td>
                        <td className="px-3 py-2 text-right tabular-nums text-ink-2">{formatCount(work.follower_gain)}</td>
                        <td className="whitespace-nowrap px-3 py-2">
                          <span className={clsx("chip", BASELINE_CHIP[work.baseline_state])}>{BASELINE_LABEL[work.baseline_state]}</span>
                          {work.baseline_ratio !== null ? <span className="ml-1 text-[11px] text-ink-3">×{work.baseline_ratio}</span> : null}
                        </td>
                        <td className="max-w-44 px-3 py-2">
                          {work.attribution_tags.length ? (
                            <div className="flex flex-wrap gap-1">
                              {work.attribution_tags.map((tag) => <span key={tag} className="chip bg-slate-100 text-slate-600">{tag}</span>)}
                            </div>
                          ) : <span className="text-ink-3">—</span>}
                        </td>
                        <td className="px-3 py-2"><span className="chip bg-slate-100 text-slate-600">{SOURCE_LABEL[work.source] ?? work.source}</span></td>
                        <td className="whitespace-nowrap px-3 py-2">
                          <button type="button" className="btn-primary px-2.5 py-1 text-xs" onClick={() => selectWork(work.id)}>
                            查看复盘
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
            {list && totalPages > 1 ? (
              <div className="flex items-center justify-center gap-3 border-t border-line px-3 py-2 text-xs text-ink-2">
                <button type="button" className="btn-ghost px-3 py-1 text-xs disabled:opacity-40" disabled={page <= 1 || listLoading} onClick={() => setPage((p) => Math.max(1, p - 1))}>上一页</button>
                <span>第 {list.page} / {totalPages} 页</span>
                <button type="button" className="btn-ghost px-3 py-1 text-xs disabled:opacity-40" disabled={page >= totalPages || listLoading} onClick={() => setPage((p) => p + 1)}>下一页</button>
              </div>
            ) : null}
          </section>

          {/* 复盘详情 */}
          {selectedId ? (
            detailLoading && !detail ? (
              <div className="skeleton h-64 w-full" />
            ) : detailError ? (
              <ErrorBlock title="加载我的作品复盘失败" message={errorMessage(detailError)}
                action={<button type="button" className="btn-primary px-3 py-1.5 text-xs" onClick={() => void loadDetail(selectedId)}>重试</button>} />
            ) : detail ? (
              <div className="flex flex-col gap-4">
                <section className="panel space-y-4 p-4">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="text-base font-semibold text-ink">{detail.title || "（无标题）"}</h2>
                        <span className={clsx("chip", BASELINE_CHIP[detail.baseline_state])}>
                          {BASELINE_LABEL[detail.baseline_state]}
                          {detail.baseline_ratio !== null ? ` ×${detail.baseline_ratio}` : ""}
                        </span>
                        <span className="chip bg-slate-100 text-slate-600">{SOURCE_LABEL[detail.source] ?? detail.source}</span>
                      </div>
                      <p className="mt-1 text-[11px] text-ink-3">
                        作品ID {detail.platform_work_id || "—"} · 发布于 {formatDateTime(detail.publish_time)} · 时长 {detail.duration_sec ?? "—"}s · 更新于 {formatDateTime(detail.updated_at)}
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <button type="button" className="btn-ghost px-2.5 py-1 text-xs" onClick={() => setEditOpen((v) => !v)}>{editOpen ? "收起编辑" : "编辑作品"}</button>
                      <button type="button" className="btn-ghost px-2.5 py-1 text-xs text-rose-700" disabled={actionBusy === "delete"} onClick={() => void handleDelete()}>删除</button>
                      <button type="button" className="text-xs text-ink-3 hover:text-ink" onClick={() => selectWork(null)}>收起复盘</button>
                    </div>
                  </div>

                  <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
                    <MetricTile label="播放量" value={formatCount(detail.play_count)} />
                    <MetricTile label="互动量 E" value={formatCount(detail.engagement)} hint="赞+评+藏+转" />
                    <MetricTile label="点赞 / 评论" value={`${formatCount(detail.digg_count)} / ${formatCount(detail.comment_count)}`} />
                    <MetricTile label="收藏 / 分享" value={`${formatCount(detail.collect_count)} / ${formatCount(detail.share_count)}`} />
                    <MetricTile label="涨粉" value={formatCount(detail.follower_gain)} />
                    <MetricTile label="完播率" value={pct(detail.completion_rate)} hint={`均播 ${detail.avg_watch_sec ?? "—"}s · 2s 跳出 ${pct(detail.bounce_2s_rate)}`} />
                  </div>

                  {editOpen ? (
                    <div className="space-y-2 rounded-lg border border-brand/30 bg-brand-soft/20 p-3">
                      <div className="text-xs font-semibold text-ink">编辑我的作品（置空表示清空该字段；保存后同步重算超预期判定）</div>
                      <div className="grid gap-2 md:grid-cols-4">
                        <input value={editForm.title} onChange={(e) => setEditForm((p) => ({ ...p, title: e.target.value }))} placeholder="标题" className={INPUT_CLS} />
                        <input value={editForm.publish_time} onChange={(e) => setEditForm((p) => ({ ...p, publish_time: e.target.value }))} placeholder="发布时间（ISO/YYYY-MM-DD）" className={INPUT_CLS} />
                        <input value={editForm.duration_sec} onChange={(e) => setEditForm((p) => ({ ...p, duration_sec: e.target.value }))} placeholder="时长（秒）" className={INPUT_CLS} />
                        <input value={editForm.play_count} onChange={(e) => setEditForm((p) => ({ ...p, play_count: e.target.value }))} placeholder="播放量" className={INPUT_CLS} />
                        <input value={editForm.digg_count} onChange={(e) => setEditForm((p) => ({ ...p, digg_count: e.target.value }))} placeholder="点赞" className={INPUT_CLS} />
                        <input value={editForm.comment_count} onChange={(e) => setEditForm((p) => ({ ...p, comment_count: e.target.value }))} placeholder="评论" className={INPUT_CLS} />
                        <input value={editForm.collect_count} onChange={(e) => setEditForm((p) => ({ ...p, collect_count: e.target.value }))} placeholder="收藏" className={INPUT_CLS} />
                        <input value={editForm.share_count} onChange={(e) => setEditForm((p) => ({ ...p, share_count: e.target.value }))} placeholder="分享" className={INPUT_CLS} />
                        <input value={editForm.follower_gain} onChange={(e) => setEditForm((p) => ({ ...p, follower_gain: e.target.value }))} placeholder="涨粉" className={INPUT_CLS} />
                        <input value={editForm.completion_rate} onChange={(e) => setEditForm((p) => ({ ...p, completion_rate: e.target.value }))} placeholder="完播率（0.35 或 35%）" className={INPUT_CLS} />
                        <input value={editForm.avg_watch_sec} onChange={(e) => setEditForm((p) => ({ ...p, avg_watch_sec: e.target.value }))} placeholder="平均播放时长（秒）" className={INPUT_CLS} />
                        <input value={editForm.bounce_2s_rate} onChange={(e) => setEditForm((p) => ({ ...p, bounce_2s_rate: e.target.value }))} placeholder="2秒跳出率" className={INPUT_CLS} />
                      </div>
                      <div className="flex items-center gap-2">
                        <button type="button" className="btn-primary px-3 py-1.5 text-xs" disabled={actionBusy === "edit"} onClick={() => void handleSaveEdit()}>{actionBusy === "edit" ? "保存中…" : "保存修改"}</button>
                        <button type="button" className="btn-ghost px-3 py-1.5 text-xs" onClick={() => setEditOpen(false)}>取消</button>
                      </div>
                    </div>
                  ) : null}
                </section>

                {/* 对标分位对比 */}
                <section className="panel space-y-3 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-sm font-semibold text-ink">对标分位对比</h3>
                    <span className="text-[11px] text-ink-3">同平台 · 近 90 天 · 排除 me/dropped 账号 · 样本不足 30 条不给分位</span>
                  </div>
                  {benchmarkError ? (
                    <ErrorBlock title="加载对标对比失败" message={errorMessage(benchmarkError)} />
                  ) : !benchmark ? (
                    <div className="skeleton h-24 w-full" />
                  ) : (
                    <>
                      <div className="flex flex-wrap items-center gap-2 text-xs text-ink-2">
                        <span className="chip bg-sky-50 text-sky-700">{benchmark.pool.name}</span>
                        <span>样本量 {benchmark.pool.sample_size} 条（阈值 {benchmark.pool.min_sample}）</span>
                        <span>时间范围：{benchmark.pool.since.slice(0, 10)} 至 {benchmark.pool.until.slice(0, 10)}</span>
                        <span>我的粉丝 {formatCompact(benchmark.my.followers)}</span>
                      </div>
                      {!benchmark.pool.sufficient ? (
                        <div className="rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2 text-xs text-amber-800">
                          {benchmark.pool.insufficient_hint ?? `样本不足：对标池仅 ${benchmark.pool.sample_size} 条（少于 ${benchmark.pool.min_sample} 条），不给出分位与中位数结论。`}
                        </div>
                      ) : (
                        <div className="grid gap-3 md:grid-cols-2">
                          {(
                            [
                              { key: "engagement", label: "互动量 E", metric: benchmark.engagement, fmt: (v: number | null) => formatCount(v) },
                              { key: "interaction_rate", label: "互动率 IR", metric: benchmark.interaction_rate, fmt: (v: number | null) => (v === null ? "—" : `${(v * 100).toFixed(2)}%`) },
                            ] as const
                          ).map((item) => (
                            <div key={item.key} className="rounded-xl border border-line p-3">
                              <div className="flex flex-wrap items-baseline justify-between gap-2">
                                <span className="text-xs font-semibold text-ink">{item.label}</span>
                                <span className="text-[11px] text-ink-3">我的值 {item.fmt(item.metric.value)}</span>
                              </div>
                              <div className="mt-2 flex items-center gap-2">
                                <div className="h-2 flex-1 overflow-hidden rounded bg-slate-100">
                                  <div
                                    className={clsx("h-full rounded", (item.metric.percentile ?? 0) >= 50 ? "bg-emerald-500" : "bg-sky-500")}
                                    style={{ width: `${Math.max(0, Math.min(100, item.metric.percentile ?? 0))}%` }}
                                  />
                                </div>
                                <span className="w-24 text-right text-xs font-semibold text-ink">
                                  {item.metric.percentile === null ? "样本不足" : `P${item.metric.percentile.toFixed(1)}`}
                                </span>
                              </div>
                              <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-ink-3">
                                <span>约 ±{item.metric.percentile === null ? "—" : item.metric.percentile.toFixed(1)} 分位</span>
                                <span>对标池中位数 {item.fmt(item.metric.median)}</span>
                                {item.metric.above_median === null ? null : (
                                  <span className={clsx("chip", item.metric.above_median ? "bg-emerald-50 text-emerald-700" : "bg-rose-50 text-rose-700")}>
                                    {item.metric.above_median ? "高于中位数" : "低于中位数"}
                                  </span>
                                )}
                              </div>
                            </div>
                          ))}
                        </div>
                      )}
                      <details className="rounded-lg border border-line bg-surface-2/40 p-3 text-[11px] leading-6 text-ink-2">
                        <summary className="cursor-pointer text-xs font-medium text-brand-strong">口径说明（公式 / 对标池定义 / 样本量 / 时间范围）</summary>
                        <ul className="mt-2 space-y-1">
                          <li>互动量：{benchmark.definitions.engagement}</li>
                          <li>互动率：{benchmark.definitions.interaction_rate}</li>
                          <li>分位：{benchmark.definitions.percentile}</li>
                          <li>对标池：{benchmark.definitions.pool}（{benchmark.definitions.window}）</li>
                          <li>样本：{benchmark.definitions.sample}；{benchmark.definitions.excluded}</li>
                          {definitions?.benchmark_pool ? <li>统一口径（/api/metrics/definitions）：{definitions.benchmark_pool.note}</li> : null}
                          {definitions?.my_work_review ? <li>超预期判定口径：{definitions.my_work_review.baseline}</li> : null}
                        </ul>
                      </details>
                    </>
                  )}
                </section>

                {/* T+1/3/7 快照与超预期判定 */}
                <section className="panel space-y-3 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-sm font-semibold text-ink">T+1/3/7 快照与超预期判定</h3>
                    <button type="button" className="btn-ghost px-2.5 py-1 text-xs" disabled={actionBusy === "recompute"} onClick={() => void handleRecompute()}>
                      {actionBusy === "recompute" ? "重算中…" : "重算判定"}
                    </button>
                  </div>
                  <div className="rounded-xl border border-line p-3 text-xs">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className={clsx("chip", BASELINE_CHIP[detail.baseline.state])}>
                        {BASELINE_LABEL[detail.baseline.state]}
                        {detail.baseline.ratio !== null ? ` ×${detail.baseline.ratio}` : ""}
                      </span>
                      <span className="text-ink-2">
                        个人近 20 条作品中位数 {detail.baseline.median_engagement ?? "—"}（样本 {detail.baseline.sample_size}/{detail.baseline.required_sample}）
                      </span>
                      {detail.baseline.numerator !== null ? <span className="text-ink-3">分子 {detail.baseline.numerator}（{detail.baseline.numerator_source}）</span> : null}
                    </div>
                    <p className="mt-1 text-[11px] text-ink-3">
                      阈值：比值 ≥ 1.5 超预期；&lt; 0.7 低于预期；0.7–1.5 符合预期；历史不足 20 条或中位数为 0 → 样本不足。
                      {detail.baseline.hint ? <span className="ml-1 text-amber-700">{detail.baseline.hint}</span> : null}
                    </p>
                  </div>

                  <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                    {detail.timeline.map((item) => (
                      <div key={item.stage} className={clsx("rounded-xl border p-3", item.recorded ? "border-line bg-surface" : "border-dashed border-line bg-surface-2/40")}>
                        <div className="flex items-center justify-between text-[11px] text-ink-3">
                          <span className="font-medium text-ink-2">{item.stage_label}</span>
                          <span>{item.stage}</span>
                        </div>
                        {item.recorded ? (
                          <>
                            <div className="mt-1 text-base font-semibold text-ink">互动 {formatCount(item.engagement)}</div>
                            <div className="mt-1 flex items-center gap-1.5 text-[11px]">
                              <span className={clsx("chip", BASELINE_CHIP[item.state])}>{item.state_label}{item.ratio !== null ? ` ×${item.ratio}` : ""}</span>
                              <span className="text-ink-3">{formatDateTime(item.captured_at)}</span>
                            </div>
                          </>
                        ) : (
                          <div className="mt-1 text-xs text-ink-3">未记录</div>
                        )}
                      </div>
                    ))}
                  </div>

                  <form onSubmit={(event) => void handleSnapshot(event)} className="space-y-2 rounded-lg border border-line bg-surface-2/40 p-3">
                    <div className="text-xs font-semibold text-ink">记录阶段快照（2h/24h/72h/7d 每阶段保留最新一条；保存后自动重算判定）</div>
                    <div className="flex flex-wrap items-end gap-2">
                      <label className="flex flex-col gap-1 text-[11px] text-ink-3">
                        阶段
                        <select value={snapshotForm.stage} onChange={(e) => setSnapshotForm((p) => ({ ...p, stage: e.target.value as MyWorkStage }))} className={SELECT_CLS}>
                          {STAGE_OPTIONS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
                        </select>
                      </label>
                      {(
                        [
                          ["play_count", "播放量"],
                          ["digg_count", "点赞"],
                          ["comment_count", "评论"],
                          ["collect_count", "收藏"],
                          ["share_count", "分享"],
                          ["follower_gain", "涨粉"],
                        ] as const
                      ).map(([key, label]) => (
                        <label key={key} className="flex w-20 flex-col gap-1 text-[11px] text-ink-3">
                          {label}
                          <input value={snapshotForm[key]} onChange={(e) => setSnapshotForm((p) => ({ ...p, [key]: e.target.value }))} className={INPUT_CLS} />
                        </label>
                      ))}
                      <button type="submit" className="btn-primary px-3 py-1.5 text-xs" disabled={actionBusy === "snapshot"}>
                        {actionBusy === "snapshot" ? "保存中…" : "保存快照"}
                      </button>
                    </div>
                  </form>

                  {detail.snapshots.length ? (
                    <div className="overflow-x-auto rounded-lg border border-line">
                      <table className="w-full min-w-[720px] text-left text-[11px]">
                        <thead className="bg-surface-2/60 text-ink-2">
                          <tr>
                            <th className="px-2.5 py-1.5 font-medium">阶段</th>
                            <th className="px-2.5 py-1.5 font-medium">记录时间</th>
                            <th className="px-2.5 py-1.5 text-right font-medium">播放</th>
                            <th className="px-2.5 py-1.5 text-right font-medium">点赞</th>
                            <th className="px-2.5 py-1.5 text-right font-medium">评论</th>
                            <th className="px-2.5 py-1.5 text-right font-medium">收藏</th>
                            <th className="px-2.5 py-1.5 text-right font-medium">分享</th>
                            <th className="px-2.5 py-1.5 text-right font-medium">互动 E</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-line">
                          {detail.snapshots.map((snap) => (
                            <tr key={snap.id}>
                              <td className="px-2.5 py-1.5"><span className="chip bg-slate-100 text-slate-700">{snap.stage}</span></td>
                              <td className="whitespace-nowrap px-2.5 py-1.5 text-ink-2">{formatDateTime(snap.captured_at)}</td>
                              <td className="px-2.5 py-1.5 text-right tabular-nums">{formatCount(snap.play_count)}</td>
                              <td className="px-2.5 py-1.5 text-right tabular-nums">{formatCount(snap.digg_count)}</td>
                              <td className="px-2.5 py-1.5 text-right tabular-nums">{formatCount(snap.comment_count)}</td>
                              <td className="px-2.5 py-1.5 text-right tabular-nums">{formatCount(snap.collect_count)}</td>
                              <td className="px-2.5 py-1.5 text-right tabular-nums">{formatCount(snap.share_count)}</td>
                              <td className="px-2.5 py-1.5 text-right font-medium tabular-nums text-ink">{formatCount(snap.engagement)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : null}
                </section>

                {/* 归因标签 */}
                <section className="panel space-y-3 p-4">
                  <h3 className="text-sm font-semibold text-ink">归因标签</h3>
                  <p className="text-[11px] text-ink-3">预设：选题 / 标题 / 封面 / 前3秒 / 结构 / 时长 / 发布时间 / 音乐；可添加自定义标签（≤20 字，最多 20 个）。保存后可在列表按归因标签筛选。</p>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {presets.map((tag) => (
                      <button
                        key={tag}
                        type="button"
                        onClick={() => toggleDraftTag(tag)}
                        className={clsx(
                          "rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors",
                          tagDraft.includes(tag) ? "border-brand bg-brand-soft text-brand-strong" : "border-line bg-surface text-ink-2 hover:bg-slate-50",
                        )}
                        aria-pressed={tagDraft.includes(tag)}
                      >
                        {tag}
                      </button>
                    ))}
                    {tagDraft.filter((tag) => !presets.includes(tag)).map((tag) => (
                      <button
                        key={tag}
                        type="button"
                        onClick={() => toggleDraftTag(tag)}
                        className="rounded-full border border-brand bg-brand-soft px-2.5 py-1 text-[11px] font-medium text-brand-strong"
                        title="点击移除自定义标签"
                      >
                        {tag} ×
                      </button>
                    ))}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <input value={customTag} onChange={(e) => setCustomTag(e.target.value)} placeholder="自定义标签（≤20 字）" className={clsx(INPUT_CLS, "w-48")}
                      onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); addCustomTag(); } }} />
                    <button type="button" className="btn-ghost px-2.5 py-1.5 text-xs" onClick={addCustomTag}>添加自定义</button>
                    <button type="button" className="btn-primary px-3 py-1.5 text-xs" disabled={actionBusy === "tags"} onClick={() => void handleSaveTags()}>
                      {actionBusy === "tags" ? "保存中…" : "保存标签"}
                    </button>
                    <span className="text-[11px] text-ink-3">已选 {tagDraft.length} 个</span>
                  </div>
                </section>

                {/* 评论回流：复用 T6 评论洞察组件 */}
                {detail.work_id ? (
                  <CommentsWorkspace fixedWorkId={detail.work_id} />
                ) : (
                  <section className="panel p-4 text-xs text-ink-2">
                    <h3 className="text-sm font-semibold text-ink">评论回流</h3>
                    <p className="mt-1">
                      该我的作品缺少「作品ID」，无法关联评论采集（works 行）。请编辑补充作品ID/作品链接后保存，即可在详情内直接采集评论、聚类、查看需求清单与神评、带引用问答。
                    </p>
                  </section>
                )}
              </div>
            ) : null
          ) : null}
        </>
      )}
    </div>
  );
}
