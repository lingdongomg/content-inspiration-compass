"use client";

import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import Link from "next/link";
import clsx from "clsx";
import { ErrorBlock } from "@/components/ui/AsyncStates";
import {
  askCommentQA,
  buildAllCommentsExportUrl,
  buildCommentExportUrl,
  createInspiration,
  createTopic,
  getCommentInsights,
  getCommentStatus,
  getWork,
  listAllComments,
  listWorkComments,
  listWorks,
  triggerAutoCollectComments,
  triggerCommentCluster,
  triggerCommentRepliesSync,
  triggerCommentSync,
  updateCommentQuoteMark,
  type CommentInsights,
  type CommentIntent,
  type CommentListQuery,
  type CommentListResult,
  type CommentQAResult,
  type CommentRecord,
  type CommentSyncStatus,
  type GlobalCommentListResult,
  type GlobalCommentRecord,
  type WorkListItem,
} from "@/lib/api";
import { errorMessage, formatCount, formatDateTime } from "@/lib/format";

const SELECT_CLS =
  "rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-50";
const INPUT_CLS =
  "rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs text-ink placeholder:text-ink-3 outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring";

const INTENT_OPTIONS: { value: CommentIntent; label: string }[] = [
  { value: "demand", label: "需求" },
  { value: "question", label: "追问" },
  { value: "resonance", label: "共鸣/故事" },
  { value: "critique", label: "质疑/反对" },
  { value: "meme", label: "玩梗" },
  { value: "link_request", label: "求链接" },
  { value: "info", label: "补充信息" },
  { value: "other", label: "其他" },
];
const INTENT_LABEL: Record<string, string> = Object.fromEntries(INTENT_OPTIONS.map((item) => [item.value, item.label]));
const SYNC_STATUS_LABEL: Record<string, string> = { none: "未采", pending: "采集中", running: "采集中", done: "已采", failed: "采集失败" };
const CLUSTER_STATUS_LABEL: Record<string, string> = { none: "未聚类", pending: "聚类中", running: "聚类中", done: "已聚类", failed: "聚类失败" };
const QA_EXAMPLES = ["用户在评论区最想要什么？", "这条评论区最大的争议是什么？", "大家在质疑什么？", "有哪些可复用的金句？"];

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

function MethodChip({ method }: { method: string }) {
  return (
    <span
      className={clsx(
        "chip",
        method === "llm" ? "bg-violet-50 text-violet-700" : "bg-slate-100 text-slate-600",
      )}
      title={method === "llm" ? "高赞评论：语义聚类 + LLM 簇标注" : "中低赞评论：规则关键词/句式标注"}
    >
      {method === "llm" ? "语义标注" : "规则标注"}
    </span>
  );
}

const DEFAULT_FILTERS: CommentListQuery = {
  sort: "digg_desc",
  q: "",
  min_digg: "",
  only_replies: false,
  intent_label: "",
  top_only: false,
};

export function CommentsWorkspace({ fixedWorkId }: { fixedWorkId?: string } = {}) {
  const [works, setWorks] = useState<WorkListItem[]>([]);
  const [workId, setWorkId] = useState(fixedWorkId ?? "");
  const [urlReady, setUrlReady] = useState(false);
  const [tab, setTab] = useState<"list" | "insights">("list");

  const [status, setStatus] = useState<CommentSyncStatus | null>(null);
  const [insights, setInsights] = useState<CommentInsights | null>(null);
  const [insightsError, setInsightsError] = useState<unknown>(null);
  const [listData, setListData] = useState<CommentListResult | null>(null);
  const [listError, setListError] = useState<unknown>(null);
  const [listLoading, setListLoading] = useState(false);
  const [allListData, setAllListData] = useState<GlobalCommentListResult | null>(null);
  const [allListError, setAllListError] = useState<unknown>(null);
  const [allListLoading, setAllListLoading] = useState(false);
  const [autoCollectBusy, setAutoCollectBusy] = useState(false);

  const [filters, setFilters] = useState<CommentListQuery>({ ...DEFAULT_FILTERS });
  const [qInput, setQInput] = useState("");
  const [minDiggInput, setMinDiggInput] = useState("");
  const [page, setPage] = useState(1);
  const [clusterFilterLabel, setClusterFilterLabel] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});

  const [syncBusy, setSyncBusy] = useState(false);
  const [repliesBusy, setRepliesBusy] = useState(false);
  const [clusterBusy, setClusterBusy] = useState(false);
  const [actionBusy, setActionBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [reloadTick, setReloadTick] = useState(0);

  const [question, setQuestion] = useState("");
  const [qaBusy, setQaBusy] = useState(false);
  const [qaResult, setQaResult] = useState<CommentQAResult | null>(null);
  const [qaError, setQaError] = useState<string | null>(null);

  const prevSyncRef = useRef<string | null>(null);
  const prevRepliesRef = useRef<string | null>(null);
  const prevClusterRef = useRef<string | null>(null);
  // 非嵌入式场景下 workId 为空 = 「全部作品评论」模式
  const isAllMode = !fixedWorkId && !workId;

  // 深链：/comments?work=<uuid>；嵌入式（fixedWorkId）直接使用传入作品
  useEffect(() => {
    if (fixedWorkId) {
      setWorkId(fixedWorkId);
      setUrlReady(true);
      return;
    }
    const params = new URLSearchParams(window.location.search);
    const work = params.get("work");
    if (work) setWorkId(work);
    if (params.get("tab") === "insights") setTab("insights");
    setUrlReady(true);
  }, [fixedWorkId]);

  useEffect(() => {
    if (fixedWorkId) return;
    let cancelled = false;
    (async () => {
      try {
        const res = await listWorks({ page_size: 60 });
        if (cancelled) return;
        let items: WorkListItem[] = res.items;
        // 深链目标作品可能不在最近 60 条作品内：单独拉取并注入下拉，避免「下拉显示别的作品、数据却属于目标作品」的错位
        const targetId = new URLSearchParams(window.location.search).get("work");
        if (targetId && !items.some((work) => work.id === targetId)) {
          try {
            const target = await getWork(targetId);
            if (cancelled) return;
            items = [target, ...items];
          } catch {
            /* 目标作品不存在时保留最近列表，由状态/列表接口给出错误提示 */
          }
        }
        if (cancelled) return;
        setWorks(items);
        // 默认不自动选中第一条作品：未指定 ?work= 时进入「全部作品评论」视图
      } catch {
        if (!cancelled) setWorks([]);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [fixedWorkId]);

  const [workKeyword, setWorkKeyword] = useState("");
  const [workSearching, setWorkSearching] = useState(false);
  const [workSearchHint, setWorkSearchHint] = useState("");
  // 下拉只预载最近 60 条作品；支持按标题/文案关键词检索并合并进候选，覆盖更早的作品
  const handleWorkSearch = useCallback(async () => {
    const keyword = workKeyword.trim();
    if (!keyword) return;
    setWorkSearching(true);
    setWorkSearchHint("");
    try {
      const res = await listWorks({ q: keyword, page_size: 30 });
      setWorks((prev) => {
        const seen = new Set(prev.map((work) => work.id));
        return [...prev, ...res.items.filter((work) => !seen.has(work.id))];
      });
      if (res.items.length === 1) setWorkId(res.items[0].id);
      setWorkSearchHint(res.items.length ? `找到 ${res.items.length} 条，已加入下拉候选` : "未找到匹配作品");
    } catch {
      setWorkSearchHint("搜索失败，请稍后重试");
    } finally {
      setWorkSearching(false);
    }
  }, [workKeyword]);

  const loadStatus = useCallback(async () => {
    if (!workId) return;
    try {
      const data = await getCommentStatus(workId);
      setStatus(data);
    } catch {
      /* 状态读取失败不覆盖主内容错误 */
    }
  }, [workId]);

  const loadInsights = useCallback(async () => {
    if (!workId) return;
    try {
      const data = await getCommentInsights(workId);
      setInsights(data);
      setInsightsError(null);
      if (!status) setStatus(data);
    } catch (err) {
      setInsightsError(err);
    }
  }, [workId, status]);

  const loadList = useCallback(async () => {
    if (!workId) return;
    setListLoading(true);
    try {
      const data = await listWorkComments(workId, { ...filters, page, page_size: 20 });
      setListData(data);
      setListError(null);
    } catch (err) {
      setListError(err);
    } finally {
      setListLoading(false);
    }
  }, [workId, filters, page]);

  const loadAllList = useCallback(async () => {
    if (workId) return;
    setAllListLoading(true);
    try {
      const data = await listAllComments({ ...filters, page, page_size: 20 });
      setAllListData(data);
      setAllListError(null);
    } catch (err) {
      setAllListError(err);
    } finally {
      setAllListLoading(false);
    }
  }, [workId, filters, page]);

  const reloadAll = useCallback(() => {
    setReloadTick((tick) => tick + 1);
    void loadStatus();
  }, [loadStatus]);

  // 切换作品（含切到「全部作品」）：重置状态与筛选
  useEffect(() => {
    if (!urlReady) return;
    setListData(null);
    setAllListData(null);
    setInsights(null);
    setInsightsError(null);
    setListError(null);
    setAllListError(null);
    setStatus(null);
    setFilters({ ...DEFAULT_FILTERS });
    setQInput("");
    setMinDiggInput("");
    setPage(1);
    setExpanded({});
    setQuestion("");
    setClusterFilterLabel(null);
    setQaResult(null);
    setQaError(null);
    setNotice(null);
    setAutoCollectBusy(false);
    if (!workId) setTab("list");
    prevSyncRef.current = null;
    prevRepliesRef.current = null;
    prevClusterRef.current = null;
    if (workId) void loadStatus();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workId, urlReady]);

  useEffect(() => {
    if (!urlReady) return;
    if (workId) void loadList();
    else void loadAllList();
  }, [loadList, loadAllList, reloadTick, urlReady, workId]);

  useEffect(() => {
    if (!urlReady || !workId) return;
    void loadInsights();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reloadTick, urlReady, workId]);

  // 采集/聚类进行中：每 2.5s 轮询状态；变为终态时自动刷新列表与洞察
  useEffect(() => {
    if (!status) return;
    const active =
      status.status === "pending" ||
      status.status === "running" ||
      status.replies_sync_status === "pending" ||
      status.replies_sync_status === "running" ||
      status.cluster_status === "pending" ||
      status.cluster_status === "running";
    if (!active || !workId) return;
    const timer = setInterval(() => void loadStatus(), 2500);
    return () => clearInterval(timer);
  }, [status, workId, loadStatus]);

  useEffect(() => {
    if (!status) return;
    const syncTerminal = status.status === "done" || status.status === "failed";
    const repliesTerminal = status.replies_sync_status === "done" || status.replies_sync_status === "failed";
    const clusterTerminal = status.cluster_status === "done" || status.cluster_status === "failed";
    const syncChanged = prevSyncRef.current !== null && prevSyncRef.current !== status.status && syncTerminal;
    const repliesChanged =
      prevRepliesRef.current !== null && prevRepliesRef.current !== status.replies_sync_status && repliesTerminal;
    const clusterChanged = prevClusterRef.current !== null && prevClusterRef.current !== status.cluster_status && clusterTerminal;
    if (syncChanged) {
      setNotice(
        status.status === "done"
          ? { text: `评论采集完成：已入库 ${status.collected_total} 条${status.replies_gap ? "（二级回复端点不可用，已按主评论 + 缺口标注降级）" : ""}。`, tone: "ok" }
          : { text: `评论采集失败：${status.error || "未知原因"}`, tone: "error" },
      );
      setReloadTick((tick) => tick + 1);
    }
    if (repliesChanged) {
      setNotice(
        status.replies_sync_status === "done"
          ? {
              text: status.replies_gap
                ? "二级回复补采完成，但回复端点仍不可用，已保持主评论 + 缺口标注降级。"
                : "二级回复补采完成，已回填挂载到对应主评论下。",
              tone: status.replies_gap ? "error" : "ok",
            }
          : { text: `二级回复补采失败：${status.replies_sync_error || "回复端点暂不可用"}`, tone: "error" },
      );
      setReloadTick((tick) => tick + 1);
    }
    if (clusterChanged) {
      setNotice(
        status.cluster_status === "done"
          ? { text: "评论聚类与意图标注完成，洞察已刷新。", tone: "ok" }
          : { text: `评论聚类失败：${status.cluster_error || "未知原因"}`, tone: "error" },
      );
      setReloadTick((tick) => tick + 1);
    }
    prevSyncRef.current = status.status;
    prevRepliesRef.current = status.replies_sync_status;
    prevClusterRef.current = status.cluster_status;
  }, [status]);

  const syncActive = status?.status === "pending" || status?.status === "running";
  const repliesActive = status?.replies_sync_status === "pending" || status?.replies_sync_status === "running";
  const clusterActive = status?.cluster_status === "pending" || status?.cluster_status === "running";

  const handleSync = useCallback(async () => {
    if (!workId || syncBusy) return;
    setSyncBusy(true);
    setNotice(null);
    try {
      const res = await triggerCommentSync(workId);
      prevSyncRef.current = res.status;
      setNotice({
        text: res.already_running ? "该作品的评论采集任务已在进行中，完成后自动刷新。" : "已提交评论采集任务（主评论 Top N + 二级回复，回复不可用时自动降级并标注缺口）。",
        tone: "ok",
      });
      await loadStatus();
    } catch (err) {
      setNotice({ text: `提交采集失败：${errorMessage(err)}`, tone: "error" });
    } finally {
      setSyncBusy(false);
    }
  }, [workId, syncBusy, loadStatus]);

  const handleRepliesSync = useCallback(async () => {
    if (!workId || repliesBusy) return;
    setRepliesBusy(true);
    setNotice(null);
    try {
      const res = await triggerCommentRepliesSync(workId);
      prevRepliesRef.current = res.status;
      setNotice({
        text: res.already_running
          ? "二级回复补采任务已在进行中，完成后自动刷新。"
          : "已提交二级回复补采任务（仅补采回复，不重拉主评论；仍失败则保持缺口标注降级）。",
        tone: "ok",
      });
      await loadStatus();
    } catch (err) {
      setNotice({ text: `提交二级回复补采失败：${errorMessage(err)}`, tone: "error" });
    } finally {
      setRepliesBusy(false);
    }
  }, [workId, repliesBusy, loadStatus]);

  const handleCluster = useCallback(async () => {
    if (!workId || clusterBusy) return;
    setClusterBusy(true);
    setNotice(null);
    try {
      const res = await triggerCommentCluster(workId);
      prevClusterRef.current = res.status;
      setNotice({
        text: res.already_running ? "该作品的评论聚类任务已在进行中，完成后自动刷新洞察。" : "已提交聚类与意图标注任务（本地向量聚类；LLM 可用时按簇语义标注，否则降级规则标注）。",
        tone: "ok",
      });
      await loadStatus();
    } catch (err) {
      setNotice({ text: `提交聚类失败：${errorMessage(err)}`, tone: "error" });
    } finally {
      setClusterBusy(false);
    }
  }, [workId, clusterBusy, loadStatus]);

  const handleAutoCollect = useCallback(async () => {
    if (autoCollectBusy) return;
    setAutoCollectBusy(true);
    setNotice(null);
    try {
      const res = await triggerAutoCollectComments();
      if (res.enqueued.length) {
        setNotice({
          text: `已提交自动评论采集：${res.enqueued.length} 个高价值作品入队（今日配额 ${res.used}/${res.quota}，剩余 ${res.remaining}），采集完成后列表自动刷新。`,
          tone: "ok",
        });
        window.setTimeout(() => setReloadTick((tick) => tick + 1), 12_000);
        window.setTimeout(() => setReloadTick((tick) => tick + 1), 30_000);
      } else {
        setNotice({
          text: `没有可自动采集的作品：今日配额已用完（${res.used}/${res.quota}）或待采集合集为空。`,
          tone: "error",
        });
      }
    } catch (err) {
      setNotice({ text: `触发自动采集失败：${errorMessage(err)}`, tone: "error" });
    } finally {
      setAutoCollectBusy(false);
    }
  }, [autoCollectBusy]);

  const handleQuote = useCallback(
    async (commentId: string, mark: "golden_line" | "hook", current: "golden_line" | "hook" | null) => {
      if (actionBusy) return;
      setActionBusy(`quote:${commentId}`);
      setNotice(null);
      try {
        const next = current === mark ? null : mark;
        await updateCommentQuoteMark(commentId, next);
        setNotice({
          text: next === "golden_line" ? "已标记为「可复用金句」。" : next === "hook" ? "已标记为「可复用钩子」。" : "已取消金句/钩子标记。",
          tone: "ok",
        });
        setReloadTick((tick) => tick + 1);
      } catch (err) {
        setNotice({ text: `标记失败：${errorMessage(err)}`, tone: "error" });
      } finally {
        setActionBusy(null);
      }
    },
    [actionBusy],
  );

  const handleCommentInspiration = useCallback(
    async (comment: CommentRecord | { id: string; content: string }, insightType: "hook" | "golden_line" | "demand" | "other") => {
      if (actionBusy) return;
      setActionBusy(`insp:${comment.id}`);
      setNotice(null);
      try {
        const card = await createInspiration({
          source_type: "comment",
          source_id: comment.id,
          insight_type: insightType,
          excerpt: (comment.content || "").slice(0, 200),
        });
        setNotice({
          text: card.created
            ? `已生成灵感卡（source_type=comment，insight_type=${insightType}），摘录为评论原文。`
            : `该评论同类型的灵感卡已存在，未重复创建。`,
          tone: "ok",
          href: `/inspirations?highlight=${card.id}`,
        });
      } catch (err) {
        setNotice({ text: `转灵感失败：${errorMessage(err)}`, tone: "error" });
      } finally {
        setActionBusy(null);
      }
    },
    [actionBusy],
  );

  const handleDemandInspiration = useCallback(
    async (demand: CommentInsights["demands"][number], alsoTopic: boolean) => {
      if (!demand.representative_comment_id) {
        setNotice({ text: "该需求条目缺少代表评论，无法追溯来源。", tone: "error" });
        return;
      }
      if (actionBusy) return;
      setActionBusy(`${alsoTopic ? "topic" : "insp"}:${demand.id}`);
      setNotice(null);
      try {
        const card = await createInspiration({
          source_type: "comment",
          source_id: demand.representative_comment_id,
          insight_type: "demand",
          excerpt: demand.demand_text,
        });
        if (!alsoTopic) {
          setNotice({
            text: card.created
              ? "已生成需求灵感卡（insight_type=demand，source_type=comment，保留评论追溯）。"
              : "该需求评论已有 demand 类型灵感卡，未重复创建。",
            tone: "ok",
            href: `/inspirations?highlight=${card.id}`,
          });
          return;
        }
        const topic = await createTopic({
          title_candidates: [demand.demand_text.slice(0, 60) || "评论区需求选题"],
          angle: `来自评论区显式需求（提及 ${demand.mention_count} 次 · ${demand.demand_type_label}）`,
          inspiration_ids: [card.id],
        });
        setNotice({
          text: `已由需求生成选题卡草稿「${topic.title_candidates[0]}」（待评估），并关联需求灵感卡。`,
          tone: "ok",
          href: "/inspirations?tab=board",
        });
        setReloadTick((tick) => tick + 1);
      } catch (err) {
        setNotice({ text: `操作失败：${errorMessage(err)}`, tone: "error" });
      } finally {
        setActionBusy(null);
      }
    },
    [actionBusy],
  );

  const handleAskQA = useCallback(
    async (event?: FormEvent) => {
      event?.preventDefault();
      if (!workId || qaBusy) return;
      const trimmed = question.trim();
      if (!trimmed) {
        setQaError("请输入问题");
        return;
      }
      setQaBusy(true);
      setQaError(null);
      setQaResult(null);
      try {
        const result = await askCommentQA(workId, trimmed);
        setQaResult(result);
      } catch (err) {
        setQaError(errorMessage(err));
      } finally {
        setQaBusy(false);
      }
    },
    [workId, qaBusy, question],
  );

  const applySearch = useCallback(() => {
    const parsedMin = minDiggInput.trim() === "" ? "" : Number(minDiggInput);
    setFilters((prev) => ({
      ...prev,
      q: qInput,
      min_digg: parsedMin !== "" && Number.isFinite(parsedMin) ? Math.max(0, Math.trunc(parsedMin)) : "",
    }));
    setPage(1);
  }, [qInput, minDiggInput]);

  const resetFilters = useCallback(() => {
    setFilters({ ...DEFAULT_FILTERS });
    setQInput("");
    setMinDiggInput("");
    setPage(1);
    setClusterFilterLabel(null);
  }, []);

  const activeListData: CommentListResult | GlobalCommentListResult | null = isAllMode ? allListData : listData;
  const activeListError = isAllMode ? allListError : listError;
  const activeListLoading = isAllMode ? allListLoading : listLoading;
  const totalPages = activeListData?.pages ?? 0;
  const statusLabel = status ? SYNC_STATUS_LABEL[status.status] ?? status.status : "—";
  const clusterLabel = status ? CLUSTER_STATUS_LABEL[status.cluster_status] ?? status.cluster_status : "—";

  return (
    <div className="flex flex-col gap-5">
      {!fixedWorkId ? (
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-xl font-semibold text-ink">评论洞察</h1>
            <p className="mt-1 text-[13px] text-ink-2">
              高价值作品评论采集（主评论 + 二级回复降级缺口）、评论检索与导出、语义聚类与 8 类意图标注、显式需求清单、高赞神评、带引用的评论问答。
            </p>
          </div>
          <Link href="/jobs" className="btn-ghost px-3 py-1.5 text-xs">
            任务中心 →
          </Link>
        </div>
      ) : null}

      {/* 作品选择 + 状态与操作 */}
      <div className="panel space-y-3 p-4">
        <div className="flex flex-wrap items-end gap-2">
          {!fixedWorkId ? (
            <>
              <label className="flex min-w-72 flex-col gap-1 text-[11px] text-ink-3">
                选择作品
                <select value={workId} onChange={(event) => setWorkId(event.target.value)} className={clsx(SELECT_CLS, "w-full max-w-xl")}>
                  <option value="">全部作品（所有已采评论）</option>
                  {works.length === 0 ? <option value="" disabled>暂无作品（请先在作品库采集或导入）</option> : null}
                  {works.map((work) => (
                    <option key={work.id} value={work.id}>
                      {(work.title || work.description || work.platform_work_id).slice(0, 40)} · {(work.author.nickname ?? "未知作者")}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex min-w-60 flex-col gap-1 text-[11px] text-ink-3">
                搜索更多作品（加入下拉）
                <span className="flex items-center gap-1.5">
                  <input
                    value={workKeyword}
                    onChange={(event) => setWorkKeyword(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") {
                        event.preventDefault();
                        void handleWorkSearch();
                      }
                    }}
                    placeholder="输入标题 / 文案关键词"
                    className={clsx(INPUT_CLS, "w-full max-w-56")}
                  />
                  <button
                    type="button"
                    className="btn-ghost whitespace-nowrap px-2.5 py-1.5 text-xs"
                    disabled={workSearching || !workKeyword.trim()}
                    onClick={() => void handleWorkSearch()}
                  >
                    {workSearching ? "搜索中…" : "搜索"}
                  </button>
                </span>
              </label>
              {workSearchHint ? <span className="pb-1.5 text-[11px] text-ink-3">{workSearchHint}</span> : null}
              {workId ? (
                <Link href={`/works/${workId}`} className="btn-ghost px-2.5 py-1.5 text-xs">
                  打开作品详情 →
                </Link>
              ) : null}
            </>
          ) : (
            <span className="text-xs font-semibold text-ink">我的作品评论回流（复用评论洞察：采集 / 聚类 / 需求 / 神评 / 问答）</span>
          )}
          <div className="ml-auto flex flex-wrap items-center gap-2">
            {isAllMode ? (
              <button
                type="button"
                className="btn-primary px-3 py-1.5 text-xs"
                disabled={autoCollectBusy}
                onClick={() => void handleAutoCollect()}
                title="按爆款指数 → 互动量 → 发布时间自动挑选尚未采评论的高价值作品，受每日配额约束；后台也会每 6 小时自动补采"
              >
                {autoCollectBusy ? "提交中…" : "自动采集高价值作品评论"}
              </button>
            ) : (
              <>
                <button type="button" className="btn-primary px-3 py-1.5 text-xs" disabled={!workId || syncBusy || syncActive} onClick={() => void handleSync()}>
                  {syncActive ? "采集中…" : status?.status === "done" ? "补采评论" : "采集评论"}
                </button>
                {status && (status.replies_gap || status.replies_sync_status !== "none") ? (
                  <button
                    type="button"
                    className="btn-ghost px-3 py-1.5 text-xs"
                    disabled={!workId || repliesBusy || repliesActive}
                    onClick={() => void handleRepliesSync()}
                    title="仅补采二级回复（1.1.6 专项）：不重拉主评论；回复端点仍不可用时保持缺口标注，不伪造数据"
                  >
                    {repliesActive ? "补采回复中…" : "补采二级回复"}
                  </button>
                ) : null}
                <button
                  type="button"
                  className="btn-ghost px-3 py-1.5 text-xs"
                  disabled={!workId || clusterBusy || clusterActive}
                  onClick={() => void handleCluster()}
                  title="本地向量聚类 + 8 类意图标注 + 需求清单（LLM 可用时按簇语义标注，否则规则标注）"
                >
                  {clusterActive ? "聚类中…" : "聚类与标注"}
                </button>
              </>
            )}
          </div>
        </div>

        {isAllMode && allListData ? (
          <div className="flex flex-wrap items-center gap-2 text-xs text-ink-2">
            <span className="chip bg-sky-50 text-sky-700">全部作品</span>
            <span>
              已采 {formatCount(allListData.summary.total_comments)} 条（主评论 {formatCount(allListData.summary.main_comments)} · 二级回复 {formatCount(allListData.summary.reply_comments)}）· 覆盖 {allListData.summary.works_with_comments} / {allListData.summary.total_works} 条作品
            </span>
            {allListData.summary.reply_comments === 0 ? (
              <span className="chip bg-amber-50 text-amber-800" title="二级回复端点受上游风控不可用，当前按主评论 + 缺口标注降级；选择具体作品可查看/重试补采">
                二级回复缺口（上游风控降级）
              </span>
            ) : null}
            <span className="text-[11px] text-ink-3">提示：选择具体作品可查看聚类、需求清单、神评与带引用问答；本页支持一次查看与导出全部作品评论</span>
          </div>
        ) : null}

        {status ? (
          <div className="flex flex-wrap items-center gap-2 text-xs text-ink-2">
            <span className={clsx("chip", status.status === "done" ? "bg-emerald-50 text-emerald-700" : status.status === "failed" ? "bg-rose-50 text-rose-700" : status.status === "none" ? "bg-slate-100 text-slate-600" : "bg-amber-50 text-amber-700")}>
              采集：{statusLabel}
            </span>
            <span>已采 {formatCount(status.collected_total)} 条（主评论 {formatCount(status.collected_main)} · 二级回复 {formatCount(status.collected_replies)}）</span>
            <span className={clsx("chip", status.cluster_status === "done" ? "bg-emerald-50 text-emerald-700" : status.cluster_status === "failed" ? "bg-rose-50 text-rose-700" : status.cluster_status === "none" ? "bg-slate-100 text-slate-600" : "bg-amber-50 text-amber-700")}>
              聚类：{clusterLabel}
            </span>
            {status.replies_gap ? (
              <span className="chip bg-amber-50 text-amber-800" title="二级回复采集端点不可用（风控），已按主评论 + 缺口标注降级，未伪造回复数据；端点恢复后可点击「补采二级回复」">
                二级回复缺口（已降级标注）
              </span>
            ) : null}
            {repliesActive ? (
              <span className="chip bg-amber-50 text-amber-700">二级回复补采中</span>
            ) : null}
            {status.replies_sync_status === "failed" && status.replies_sync_error ? (
              <span className="text-rose-700">回复补采失败：{status.replies_sync_error}</span>
            ) : null}
            {status.collected_at ? <span className="text-[11px] text-ink-3">采集于 {formatDateTime(status.collected_at)}</span> : null}
            {status.status === "failed" && status.error ? <span className="text-rose-700">失败原因：{status.error}</span> : null}
            {status.cluster_status === "failed" && status.cluster_error ? <span className="text-rose-700">聚类失败：{status.cluster_error}</span> : null}
          </div>
        ) : null}
        {notice ? <NoticeBar notice={notice} onClose={() => setNotice(null)} /> : null}
      </div>

      <>
          {!isAllMode ? (
          <div className="flex items-center gap-1 rounded-lg border border-line bg-surface p-1 self-start">
            {(
              [
                { key: "list", label: "评论列表" },
                { key: "insights", label: "洞察与问答" },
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
          ) : null}

          {tab === "list" || isAllMode ? (
            <>
              <div className="panel space-y-3 p-4">
                <div className="flex flex-wrap items-end gap-2">
                  <label className="flex flex-col gap-1 text-[11px] text-ink-3">
                    排序
                    <select
                      value={filters.sort}
                      onChange={(event) => {
                        setFilters((prev) => ({ ...prev, sort: event.target.value as CommentListQuery["sort"] }));
                        setPage(1);
                      }}
                      className={SELECT_CLS}
                    >
                      <option value="digg_desc">点赞降序</option>
                      <option value="time_desc">时间最新</option>
                      <option value="time_asc">时间最早</option>
                    </select>
                  </label>
                  <label className="flex flex-col gap-1 text-[11px] text-ink-3">
                    意图
                    <select
                      value={filters.intent_label ?? ""}
                      onChange={(event) => {
                        setFilters((prev) => ({ ...prev, intent_label: event.target.value as CommentIntent | "" }));
                        setPage(1);
                      }}
                      className={SELECT_CLS}
                    >
                      <option value="">全部意图</option>
                      {INTENT_OPTIONS.map((item) => (
                        <option key={item.value} value={item.value}>
                          {item.label}（{item.value}）
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="flex flex-col gap-1 text-[11px] text-ink-3">
                    最低点赞（高赞阈值）
                    <input
                      value={minDiggInput}
                      onChange={(event) => setMinDiggInput(event.target.value.replace(/[^\d]/g, ""))}
                      onKeyDown={(event) => {
                        if (event.key === "Enter") applySearch();
                      }}
                      placeholder="如 50"
                      className={clsx(INPUT_CLS, "w-28")}
                    />
                  </label>
                  <label className="flex min-w-52 flex-col gap-1 text-[11px] text-ink-3">
                    关键词（正文 / 昵称）
                    <input
                      value={qInput}
                      onChange={(event) => setQInput(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter") applySearch();
                      }}
                      placeholder="如：链接、教程"
                      className={clsx(INPUT_CLS, "w-52")}
                    />
                  </label>
                  <button type="button" className="btn-primary px-3 py-1.5 text-xs" onClick={applySearch}>
                    筛选
                  </button>
                  <button type="button" className="btn-ghost px-3 py-1.5 text-xs" onClick={resetFilters}>
                    重置
                  </button>
                  <div className="ml-auto flex flex-wrap items-center gap-3 text-xs text-ink-2">
                    <label className="flex items-center gap-1.5">
                      <input
                        type="checkbox"
                        checked={Boolean(filters.only_replies)}
                        onChange={(event) => {
                          setFilters((prev) => ({ ...prev, only_replies: event.target.checked }));
                          setPage(1);
                        }}
                        className="h-3.5 w-3.5 rounded border-line accent-brand"
                      />
                      仅看二级回复
                    </label>
                    <label className="flex items-center gap-1.5">
                      <input
                        type="checkbox"
                        checked={Boolean(filters.top_only)}
                        onChange={(event) => {
                          setFilters((prev) => ({ ...prev, top_only: event.target.checked }));
                          setPage(1);
                        }}
                        className="h-3.5 w-3.5 rounded border-line accent-brand"
                      />
                      仅看神评
                    </label>
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-2 text-xs text-ink-2">
                  <span className="text-[11px] text-ink-3">导出（沿用当前筛选）：</span>
                  <a className="btn-ghost px-2.5 py-1 text-xs" href={isAllMode ? buildAllCommentsExportUrl({ ...filters, format: "csv" }) : buildCommentExportUrl(workId, { ...filters, format: "csv" })} download>
                    导出 CSV
                  </a>
                  <a className="btn-ghost px-2.5 py-1 text-xs" href={isAllMode ? buildAllCommentsExportUrl({ ...filters, format: "xlsx" }) : buildCommentExportUrl(workId, { ...filters, format: "xlsx" })} download>
                    导出 Excel
                  </a>
                  <a className="btn-ghost px-2.5 py-1 text-xs" href={isAllMode ? buildAllCommentsExportUrl({ ...filters, format: "csv", mask: true }) : buildCommentExportUrl(workId, { ...filters, format: "csv", mask: true })} download>
                    脱敏 CSV（无昵称与平台评论 ID）
                  </a>
                  {filters.cluster_id ? (
                    <span className="chip ml-2 bg-violet-50 text-violet-700">
                      聚类筛选：{clusterFilterLabel ?? filters.cluster_id.slice(0, 8)}
                      <button
                        type="button"
                        className="ml-2 underline"
                        onClick={() => {
                          setFilters((prev) => ({ ...prev, cluster_id: undefined }));
                          setClusterFilterLabel(null);
                          setPage(1);
                        }}
                      >
                        清除
                      </button>
                    </span>
                  ) : null}
                  {activeListData ? (
                    <span className="ml-auto text-[11px] text-ink-3">
                      {isAllMode
                        ? `筛选命中 ${formatCount(activeListData.matched_total)} 条（全部作品${filters.only_replies ? " · 仅二级回复" : ""}）`
                        : `筛选命中 ${formatCount(activeListData.matched_total)} 条（主评论 ${formatCount(activeListData.total)} 条）`}
                    </span>
                  ) : null}
                </div>
              </div>

              {activeListError && !activeListData ? (
                <ErrorBlock
                  title="加载评论列表失败"
                  message={errorMessage(activeListError)}
                  action={
                    <button type="button" className="btn-primary px-3 py-1.5 text-xs" onClick={() => (isAllMode ? void loadAllList() : void loadList())}>
                      重试
                    </button>
                  }
                />
              ) : activeListLoading && !activeListData ? (
                <div className="space-y-2">
                  {Array.from({ length: 4 }).map((_, index) => (
                    <div key={index} className="skeleton h-20 w-full" />
                  ))}
                </div>
              ) : activeListData && activeListData.items.length === 0 ? (
                <div className="panel flex flex-col items-center gap-1 px-4 py-10 text-center text-xs text-ink-2">
                  <span className="text-[13px] font-medium text-ink">
                    {isAllMode
                      ? allListData && allListData.summary.total_comments === 0
                        ? "还没有已采评论数据"
                        : "没有符合条件的评论"
                      : status?.status === "none"
                        ? "该作品尚未采集评论"
                        : "没有符合条件的评论"}
                  </span>
                  <span className="text-ink-3">
                    {isAllMode
                      ? allListData && allListData.summary.total_comments === 0
                        ? "点击上方「自动采集高价值作品评论」批量采集，或选择具体作品点击「采集评论」；后台也会每 6 小时自动补采。"
                        : "可调整筛选条件或重置后重试。"
                      : status?.status === "none"
                        ? "点击上方「采集评论」发起采集（或由指标达标自动入队）。"
                        : "可调整筛选条件或重置后重试。"}
                  </span>
                </div>
              ) : activeListData ? (
                <div className="space-y-2.5">
                  {activeListData.items.map((comment) => {
                    const replies = comment.replies ?? [];
                    const isOpen = Boolean(expanded[comment.id]);
                    const replyView: "tree" | "replies" = activeListData.view === "replies" ? "replies" : "tree";
                    const showReplies = replies.length > 0 && (isOpen || replyView === "replies");
                    return (
                      <div key={comment.id} className="panel p-3.5">
                        {isAllMode && "work_id" in comment ? (
                          <div className="mb-2 flex flex-wrap items-center gap-1.5 text-[11px] text-ink-3">
                            <Link href={`/works/${comment.work_id}`} className="font-medium text-brand-strong hover:underline">
                              《{(comment.work_title || comment.work_platform_work_id || "未命名作品").slice(0, 42)}》
                            </Link>
                            <span>· {comment.work_author || "未知作者"}</span>
                            {comment.parent_id ? <span className="chip bg-slate-100 text-slate-600">二级回复</span> : null}
                          </div>
                        ) : null}
                        {replyView === "replies" && comment.parent_preview ? (
                          <div className="mb-2 rounded-lg bg-surface-2/60 px-2.5 py-1.5 text-[11px] text-ink-3">
                            父评论：{comment.parent_preview.content.slice(0, 80)}（赞 {comment.parent_preview.digg_count}）
                          </div>
                        ) : null}
                        <CommentBody comment={comment} />
                        {replyToggleLine(replies, replyView, () => setExpanded((prev) => ({ ...prev, [comment.id]: !isOpen })), isOpen)}
                        {showReplies ? (
                          <div className="mt-2.5 space-y-2 border-l-2 border-line pl-3">
                            {replies.map((reply) => (
                              <div key={reply.id}>
                                <CommentBody comment={reply} isReply />
                              </div>
                            ))}
                          </div>
                        ) : null}
                      </div>
                    );
                  })}
                  {totalPages > 1 ? (
                    <div className="flex items-center justify-center gap-3 py-1 text-xs text-ink-2">
                      <button
                        type="button"
                        className="btn-ghost px-3 py-1.5 text-xs disabled:opacity-40"
                        disabled={page <= 1 || activeListLoading}
                        onClick={() => setPage((current) => Math.max(1, current - 1))}
                      >
                        上一页
                      </button>
                      <span>
                        第 {activeListData.page} / {totalPages} 页
                      </span>
                      <button
                        type="button"
                        className="btn-ghost px-3 py-1.5 text-xs disabled:opacity-40"
                        disabled={page >= totalPages || activeListLoading}
                        onClick={() => setPage((current) => current + 1)}
                      >
                        下一页
                      </button>
                    </div>
                  ) : null}
                </div>
              ) : null}
            </>
          ) : (
            /* ------------------------------------------------ 洞察与问答 */
            <div className="space-y-4">
              {insightsError && !insights ? (
                <ErrorBlock
                  title="加载评论洞察失败"
                  message={errorMessage(insightsError)}
                  action={
                    <button type="button" className="btn-primary px-3 py-1.5 text-xs" onClick={() => void loadInsights()}>
                      重试
                    </button>
                  }
                />
              ) : !insights ? (
                <div className="skeleton h-48 w-full" />
              ) : (
                <>
                  {/* 指标卡 */}
                  <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
                    <MetricTile label="评论总数" value={formatCount(insights.counts.total)} hint={`主评论 ${insights.counts.main} · 回复 ${insights.counts.replies}`} />
                    <MetricTile label="有效评论" value={formatCount(insights.counts.effective_total)} hint={`有效主评论 ${insights.counts.effective_main}`} />
                    <MetricTile
                      label="评论需求密度"
                      value={insights.metrics.demand_density === null ? "—" : `${(insights.metrics.demand_density * 100).toFixed(1)}%`}
                      hint={`is_demand 主评论 ${insights.metrics.demand_main_count} 条`}
                    />
                    <MetricTile
                      label="神评率"
                      value={insights.metrics.top_comment_rate === null ? "—" : `${(insights.metrics.top_comment_rate * 100).toFixed(1)}%`}
                      hint={`神评 ${insights.metrics.top_comment_count} / 主评论 ${insights.counts.main}`}
                    />
                    <MetricTile label="语义标注" value={formatCount(insights.metrics.label_methods.llm)} hint={`规则标注 ${insights.metrics.label_methods.rule}（高赞阈值 ${insights.counts.high_like_threshold} 赞）`} />
                    <MetricTile label="聚类簇" value={formatCount(insights.clusters.length)} hint={insights.prompts.cluster} />
                  </div>

                  {insights.status === "none" && insights.counts.total === 0 ? (
                    <div className="panel rounded-xl border-dashed p-6 text-center text-xs text-ink-2">
                      该作品尚未采集评论：先点击上方「采集评论」，完成后再点击「聚类与标注」生成意图分布、需求清单与神评。
                    </div>
                  ) : null}

                  {/* 意图分布 */}
                  <section className="panel p-4">
                    <h2 className="text-sm font-semibold text-ink">8 类意图分布（有效评论 {insights.counts.effective_total} 条）</h2>
                    {insights.metrics.label_methods.llm + insights.metrics.label_methods.rule === 0 ? (
                      <p className="mt-2 text-xs text-ink-3">尚未聚类标注：点击上方「聚类与标注」。中低赞评论仅走规则标注，高赞评论在 LLM 可用时使用语义簇标注；界面以「语义标注 / 规则标注」区分，不隐瞒低置信来源。</p>
                    ) : (
                      <div className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                        {insights.intent_distribution.map((item) => (
                          <div key={item.intent} className="rounded-lg border border-line p-2.5">
                            <div className="flex items-center justify-between text-xs">
                              <span className="font-medium text-ink">{item.label}</span>
                              <span className="text-ink-3">{item.intent}</span>
                            </div>
                            <div className="mt-1.5 h-1.5 overflow-hidden rounded bg-slate-100">
                              <div className="h-full rounded bg-brand" style={{ width: `${Math.min(100, item.ratio * 100)}%` }} />
                            </div>
                            <div className="mt-1 text-[11px] text-ink-3">
                              {item.count} 条 · {(item.ratio * 100).toFixed(1)}%
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </section>

                  {/* 聚类簇 */}
                  <section className="panel p-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h2 className="text-sm font-semibold text-ink">评论聚类（{insights.clusters.length} 簇）</h2>
                      <span className="text-[11px] text-ink-3">每簇展示占比、代表评论与样本 ID；可点击「按此簇筛选评论」查看原文</span>
                    </div>
                    {insights.clusters.length === 0 ? (
                      <p className="mt-2 text-xs text-ink-3">暂无聚类结果（评论为空或尚未聚类）。</p>
                    ) : (
                      <div className="mt-2 grid gap-3 lg:grid-cols-2">
                        {insights.clusters.map((cluster) => (
                          <div key={cluster.id} className="rounded-xl border border-line p-3">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="text-[13px] font-semibold text-ink">{cluster.label}</span>
                              <span className="chip bg-slate-100 text-slate-700">{cluster.intent_label ?? cluster.intent ?? "其他"}</span>
                              <span className="chip bg-sky-50 text-sky-700">{(cluster.ratio * 100).toFixed(1)}% · {cluster.comment_count} 条</span>
                              <span className={clsx("chip", cluster.label_source === "llm" ? "bg-violet-50 text-violet-700" : "bg-slate-100 text-slate-600")}>
                                {cluster.label_source === "llm" ? "LLM 语义标注" : "规则标注"}
                              </span>
                            </div>
                            {cluster.summary ? <p className="mt-1.5 text-xs leading-5 text-ink-2">{cluster.summary}</p> : null}
                            <div className="mt-2 space-y-1.5">
                              {cluster.samples.map((sample) => (
                                <div key={sample.id} className="rounded-lg bg-surface-2/60 px-2.5 py-1.5 text-[11px] leading-5 text-ink-2">
                                  <span className="mr-1 text-ink-3">赞 {sample.digg_count}</span>
                                  {sample.content}
                                  <span className="ml-1.5 text-ink-3">· {INTENT_LABEL[sample.intent_label ?? "other"] ?? "其他"} · {sample.intent_label_method === "llm" ? "语义" : "规则"}</span>
                                </div>
                              ))}
                            </div>
                            {cluster.representative ? (
                              <p className="mt-2 text-[11px] text-ink-3">
                                代表评论：{cluster.representative.content.slice(0, 60)}（赞 {cluster.representative.digg_count}）
                              </p>
                            ) : null}
                            <button
                              type="button"
                              className="btn-ghost mt-2 px-2.5 py-1 text-xs"
                              onClick={() => {
                                setFilters((prev) => ({ ...prev, cluster_id: cluster.id, only_replies: false, top_only: false }));
                                setClusterFilterLabel(`${cluster.label}（${cluster.comment_count} 条）`);
                                setPage(1);
                                setTab("list");
                              }}
                            >
                              按此簇筛选评论 →
                            </button>
                          </div>
                        ))}
                      </div>
                    )}
                  </section>

                  {/* 需求清单 */}
                  <section className="panel p-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h2 className="text-sm font-semibold text-ink">需求清单（{insights.demands.length} 条）</h2>
                      <span className="text-[11px] text-ink-3">由 is_demand 评论按需求类型 + 词集相似度聚合；每条可展开原文引用，可一键转灵感卡或选题卡草稿</span>
                    </div>
                    {insights.demands.length === 0 ? (
                      <p className="mt-2 text-xs text-ink-3">
                        {insights.cluster_status === "done" ? "当前评论中未识别到显式需求（不伪造需求条目）。" : "尚未聚类标注时暂无需求清单，请先「聚类与标注」。"}
                      </p>
                    ) : (
                      <div className="mt-2 space-y-2.5">
                        {insights.demands.map((demand) => (
                          <div key={demand.id} className="rounded-xl border border-line p-3">
                            <div className="flex flex-wrap items-start justify-between gap-2">
                              <div className="min-w-0">
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <span className="chip bg-amber-50 text-amber-800">{demand.demand_type_label}</span>
                                  <span className="chip bg-slate-100 text-slate-700">提及 {demand.mention_count} 次</span>
                                  {demand.representative_platform_comment_id ? (
                                    <span className="text-[11px] text-ink-3">代表评论 ID：{demand.representative_platform_comment_id}</span>
                                  ) : null}
                                </div>
                                <p className="mt-1.5 text-[13px] font-medium leading-6 text-ink">{demand.demand_text}</p>
                              </div>
                              <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                                <button
                                  type="button"
                                  className="rounded-md border border-brand/40 bg-brand-soft/50 px-2 py-1 text-[11px] font-medium text-brand-strong hover:bg-brand-soft disabled:opacity-50"
                                  disabled={actionBusy !== null}
                                  onClick={() => void handleDemandInspiration(demand, false)}
                                >
                                  {actionBusy === `insp:${demand.id}` ? "保存中…" : "＋ 灵感"}
                                </button>
                                <button
                                  type="button"
                                  className="btn-ghost px-2 py-1 text-[11px]"
                                  disabled={actionBusy !== null}
                                  onClick={() => void handleDemandInspiration(demand, true)}
                                >
                                  {actionBusy === `topic:${demand.id}` ? "创建中…" : "转选题草稿"}
                                </button>
                              </div>
                            </div>
                            <details className="mt-2 text-[11px] text-ink-2">
                              <summary className="cursor-pointer text-brand-strong">展开原文依据（{demand.sample_comments.length} 条引用 / 共 {demand.comment_ids.length} 条）</summary>
                              <div className="mt-1.5 space-y-1.5">
                                {demand.sample_comments.map((sample) => (
                                  <div key={sample.id} className="rounded-lg bg-surface-2/60 px-2.5 py-1.5 leading-5">
                                    <span className="mr-1 text-ink-3">赞 {sample.digg_count}</span>
                                    {sample.content}
                                    <span className="ml-1.5 text-ink-3">· {sample.author_name ?? "匿名"} · ID {sample.platform_comment_id}</span>
                                  </div>
                                ))}
                              </div>
                            </details>
                          </div>
                        ))}
                      </div>
                    )}
                  </section>

                  {/* 高赞神评 */}
                  <section className="panel p-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h2 className="text-sm font-semibold text-ink">高赞神评（{insights.top_comments.length} 条 · 阈值 ≥ 作品点赞 × {(insights.metrics.top_ratio * 100).toFixed(0)}%）</h2>
                      <span className="text-[11px] text-ink-3">仅主评论、非作者回复；可标记为「可复用金句 / 钩子」并一键生成灵感卡</span>
                    </div>
                    {insights.top_comments.length === 0 ? (
                      <p className="mt-2 text-xs text-ink-3">暂无神评候选（作品点赞为 0 或评论点赞未达阈值）。</p>
                    ) : (
                      <div className="mt-2 space-y-2">
                        {insights.top_comments.map((item) => (
                          <div key={item.id} className="rounded-xl border border-amber-200/70 bg-amber-50/30 p-3">
                            <div className="flex flex-wrap items-start justify-between gap-2">
                              <div className="min-w-0">
                                <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-ink-3">
                                  <span className="chip bg-amber-50 text-amber-800">神评 · 赞 {formatCount(item.digg_count)}</span>
                                  <span>{item.author_name ?? "匿名"}</span>
                                  {item.publish_time ? <span>{formatDateTime(item.publish_time)}</span> : null}
                                  {item.quote_mark ? (
                                    <span className="chip bg-emerald-50 text-emerald-700">{item.quote_mark === "golden_line" ? "已标为金句" : "已标为钩子"}</span>
                                  ) : null}
                                </div>
                                <p className="mt-1.5 whitespace-pre-wrap text-[13px] leading-6 text-ink">{item.content}</p>
                              </div>
                              <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                                <button
                                  type="button"
                                  className={clsx(
                                    "rounded-md border px-2 py-1 text-[11px] disabled:opacity-50",
                                    item.quote_mark === "golden_line" ? "border-emerald-300 bg-emerald-50 text-emerald-700" : "border-line text-ink-2 hover:bg-slate-50",
                                  )}
                                  disabled={actionBusy !== null}
                                  onClick={() => void handleQuote(item.id, "golden_line", item.quote_mark)}
                                >
                                  {item.quote_mark === "golden_line" ? "取消金句" : "标为金句"}
                                </button>
                                <button
                                  type="button"
                                  className={clsx(
                                    "rounded-md border px-2 py-1 text-[11px] disabled:opacity-50",
                                    item.quote_mark === "hook" ? "border-emerald-300 bg-emerald-50 text-emerald-700" : "border-line text-ink-2 hover:bg-slate-50",
                                  )}
                                  disabled={actionBusy !== null}
                                  onClick={() => void handleQuote(item.id, "hook", item.quote_mark)}
                                >
                                  {item.quote_mark === "hook" ? "取消钩子" : "标为钩子"}
                                </button>
                                <button
                                  type="button"
                                  className="rounded-md border border-brand/40 bg-brand-soft/50 px-2 py-1 text-[11px] font-medium text-brand-strong hover:bg-brand-soft disabled:opacity-50"
                                  disabled={actionBusy !== null}
                                  onClick={() => void handleCommentInspiration(item, item.quote_mark ?? "golden_line")}
                                >
                                  {actionBusy === `insp:${item.id}` ? "保存中…" : "＋ 灵感"}
                                </button>
                              </div>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </section>

                  {/* 带引用问答 */}
                  <section className="panel p-4">
                    <h2 className="text-sm font-semibold text-ink">带引用的评论问答</h2>
                    <p className="mt-1 text-[11px] text-ink-3">
                      仅依据当前作品评论原文与聚类摘要回答；回答必须给出至少 1 条可展开的原文引用，无充分依据时明确拒答；受 LLM 日 token 预算熔断与用量记账约束。
                    </p>
                    <form onSubmit={(event) => void handleAskQA(event)} className="mt-2.5 flex flex-wrap items-end gap-2">
                      <label className="flex min-w-64 flex-1 flex-col gap-1 text-[11px] text-ink-3">
                        向评论区提问
                        <input
                          value={question}
                          onChange={(event) => setQuestion(event.target.value)}
                          maxLength={500}
                          placeholder="例如：用户在评论区最想要什么？"
                          className={clsx(INPUT_CLS, "w-full")}
                        />
                      </label>
                      <button type="submit" className="btn-primary px-3.5 py-2 text-xs" disabled={qaBusy}>
                        {qaBusy ? "分析中…" : "提问"}
                      </button>
                    </form>
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {QA_EXAMPLES.map((example) => (
                        <button
                          key={example}
                          type="button"
                          className="rounded-full border border-line px-2.5 py-1 text-[11px] text-ink-2 hover:bg-slate-50"
                          onClick={() => setQuestion(example)}
                        >
                          {example}
                        </button>
                      ))}
                    </div>
                    {qaError ? (
                      <div className="mt-3">
                        <ErrorBlock title="问答失败" message={qaError} />
                      </div>
                    ) : null}
                    {qaResult ? (
                      <div className={clsx("mt-3 rounded-xl border p-3", qaResult.refused ? "border-amber-200 bg-amber-50/60" : "border-brand/30 bg-brand-soft/30")}>
                        <div className="flex flex-wrap items-center gap-2 text-[11px] text-ink-3">
                          <span className={clsx("chip", qaResult.refused ? "bg-amber-100 text-amber-800" : "bg-brand-soft text-brand-strong")}>
                            {qaResult.refused ? "无充分依据 · 拒答" : "已引用原文回答"}
                          </span>
                          <span>Prompt {qaResult.prompt_version}</span>
                          <span>上下文评论 {qaResult.context_count} 条</span>
                          {qaResult.usage ? (
                            <span>
                              用量：prompt {qaResult.usage.prompt_tokens} + completion {qaResult.usage.completion_tokens} tokens（{qaResult.usage.model}）
                            </span>
                          ) : null}
                        </div>
                        <p className="mt-2 whitespace-pre-wrap text-[13px] leading-6 text-ink">{qaResult.answer}</p>
                        {qaResult.citations.length > 0 ? (
                          <div className="mt-2.5 space-y-2">
                            <div className="text-[11px] font-medium text-ink-2">引用评论（{qaResult.citations.length} 条）</div>
                            {qaResult.citations.map((citation) => (
                              <div key={citation.comment_id} className="rounded-lg border border-line bg-surface p-2.5 text-xs">
                                <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-ink-3">
                                  <span className="chip bg-slate-100 text-slate-700">{citation.tag}</span>
                                  <span>赞 {formatCount(citation.digg_count)}</span>
                                  <span>{citation.author_name ?? "匿名"}</span>
                                  {citation.publish_time ? <span>{formatDateTime(citation.publish_time)}</span> : null}
                                  <span className="text-ink-3">ID {citation.platform_comment_id}</span>
                                </div>
                                <p className="mt-1 whitespace-pre-wrap leading-5 text-ink-2">{citation.content}</p>
                              </div>
                            ))}
                          </div>
                        ) : null}
                      </div>
                    ) : null}
                  </section>
                </>
              )}
            </div>
          )}
        </>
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

function replyToggleLine(
  replies: CommentRecord[],
  view: "tree" | "replies",
  onToggle: () => void,
  isOpen: boolean,
): ReactNode {
  if (view === "replies" || replies.length === 0) return null;
  return (
    <button type="button" className="mt-2 text-[11px] font-medium text-brand-strong hover:underline" onClick={onToggle}>
      {isOpen ? "收起回复" : `展开 ${replies.length} 条回复`}
    </button>
  );
}

function CommentBody({ comment, isReply = false }: { comment: CommentRecord; isReply?: boolean }) {
  const intentLabel = comment.intent_label_label ?? INTENT_LABEL[comment.intent_label ?? "other"] ?? "未标注";
  return (
    <div>
      <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-ink-3">
        <span className="font-medium text-ink-2">{comment.author_name || "匿名用户"}</span>
        <span>赞 {formatCount(comment.digg_count)}</span>
        <span>回复 {formatCount(comment.reply_count)}</span>
        {comment.ip_location ? <span>IP {comment.ip_location}</span> : null}
        {comment.publish_time ? <span>{formatDateTime(comment.publish_time)}</span> : null}
        {comment.is_author_reply ? <span className="chip bg-sky-50 text-sky-700">作者回复</span> : null}
        {isReply ? <span className="chip bg-slate-100 text-slate-600">二级回复</span> : null}
        {comment.intent_label ? (
          <>
            <span className="chip bg-slate-100 text-slate-700">{intentLabel}</span>
            <MethodChip method={comment.intent_label_method} />
          </>
        ) : null}
        {comment.is_demand ? <span className="chip bg-amber-50 text-amber-800">显式需求</span> : null}
        {comment.is_top_comment ? <span className="chip bg-amber-50 text-amber-800">神评候选</span> : null}
        {comment.quote_mark ? (
          <span className="chip bg-emerald-50 text-emerald-700">{comment.quote_mark === "golden_line" ? "可复用金句" : "可复用钩子"}</span>
        ) : null}
        <span className="text-ink-3">ID {comment.platform_comment_id}</span>
      </div>
      <p className="mt-1.5 whitespace-pre-wrap text-[13px] leading-6 text-ink">{comment.content}</p>
    </div>
  );
}
