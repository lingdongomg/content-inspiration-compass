"use client";

import { useCallback, useEffect, useMemo, useState, type DragEvent, type FormEvent } from "react";
import Link from "next/link";
import clsx from "clsx";
import { ErrorBlock } from "@/components/ui/AsyncStates";
import { SourceBadge, type SourceType } from "@/components/ui/SourceBadge";
import { ScriptPanel } from "@/components/inspirations/ScriptPanel";
import {
  ApiError,
  batchDeleteInspirations,
  createInspiration,
  createTopic,
  getInspiration,
  getTopic,
  getTopicBoard,
  listInspirations,
  listMyWorkOptions,
  transitionTopic,
  updateInspiration,
  updateTopic,
  type InspirationInsightType,
  type InspirationListResult,
  type InspirationRecord,
  type InspirationStatus,
  type MyWorkOption,
  type TopicBoardResult,
  type TopicDetail,
  type TopicItem,
  type TopicStatus,
} from "@/lib/api";
import { errorMessage, formatDateTime } from "@/lib/format";

const SELECT_CLS =
  "rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-50";
const INPUT_CLS =
  "w-full rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs text-ink placeholder:text-ink-3 outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring";

const INSIGHT_LABELS: Record<string, string> = {
  topic: "选题",
  hook: "钩子",
  structure: "结构",
  golden_line: "金句",
  demand: "需求",
  counter_example: "反例",
  other: "其他",
};
const SOURCE_LABELS: Record<string, string> = { work: "作品", comment: "评论", hot_item: "热榜", hot_word: "热词", manual: "手动" };
const STATUS_LABEL: Record<InspirationStatus, string> = { new: "新建", evaluated: "已评估", adopted: "已采纳", dropped: "已放弃" };
const STATUS_CLS: Record<InspirationStatus, string> = {
  new: "bg-slate-100 text-slate-700",
  evaluated: "bg-sky-50 text-sky-700",
  adopted: "bg-emerald-50 text-emerald-700",
  dropped: "bg-rose-50 text-rose-700",
};
const TOPIC_STATUS_LABEL: Record<TopicStatus, string> = {
  backlog: "待评估",
  planned: "已排期",
  scripting: "脚本中",
  published: "已发布",
  reviewed: "已复盘",
  dropped: "已放弃",
};
const TOPIC_COLUMN_CLS: Record<TopicStatus, string> = {
  backlog: "border-slate-200",
  planned: "border-sky-200",
  scripting: "border-violet-200",
  published: "border-emerald-200",
  reviewed: "border-teal-200",
  dropped: "border-rose-200",
};
const INSIGHT_OPTIONS: InspirationInsightType[] = ["topic", "hook", "structure", "golden_line", "demand", "counter_example", "other"];
const INSPIRATION_STATUSES: InspirationStatus[] = ["new", "evaluated", "adopted", "dropped"];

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

function tagsFromInput(raw: string): string[] {
  return raw
    .split(/[,，]/)
    .map((item) => item.trim())
    .filter(Boolean);
}

export function InspirationsWorkspace() {
  const [tab, setTab] = useState<"library" | "board">("library");
  const [urlReady, setUrlReady] = useState(false);
  const [highlightId, setHighlightId] = useState<string | null>(null);
  const [deepLinkTopic, setDeepLinkTopic] = useState<string | null>(null);

  // ------------------------------------------------------------------ 灵感库
  const [filters, setFilters] = useState<{ status: InspirationStatus | ""; insight_type: string; source_type: string; q: string }>({
    status: "",
    insight_type: "",
    source_type: "",
    q: "",
  });
  const [qInput, setQInput] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<InspirationListResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [reloadTick, setReloadTick] = useState(0);
  const [selected, setSelected] = useState<string[]>([]);
  const [highlightCard, setHighlightCard] = useState<InspirationRecord | null>(null);
  const [editId, setEditId] = useState<string | null>(null);
  const [editForm, setEditForm] = useState<{ excerpt: string; my_judgment: string; tags: string; insight_type: InspirationInsightType }>({
    excerpt: "",
    my_judgment: "",
    tags: "",
    insight_type: "topic",
  });
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [createForm, setCreateForm] = useState<{ excerpt: string; insight_type: InspirationInsightType; my_judgment: string; tags: string }>({
    excerpt: "",
    insight_type: "topic",
    my_judgment: "",
    tags: "",
  });

  // ------------------------------------------------------------------ 选题卡创建 / 看板
  const [topicFormOpen, setTopicFormOpen] = useState(false);
  const [topicForm, setTopicForm] = useState<{ titles: string; angle: string; audience: string; highlight: string }>({
    titles: "",
    angle: "",
    audience: "",
    highlight: "",
  });
  const [topicSourceIds, setTopicSourceIds] = useState<string[]>([]);
  const [board, setBoard] = useState<TopicBoardResult | null>(null);
  const [boardError, setBoardError] = useState<unknown>(null);
  const [boardLoading, setBoardLoading] = useState(false);
  const [boardTick, setBoardTick] = useState(0);
  const [selectedTopicId, setSelectedTopicId] = useState<string | null>(null);
  const [topicDetail, setTopicDetail] = useState<TopicDetail | null>(null);
  const [topicNotice, setTopicNotice] = useState<Notice | null>(null);
  const [draggingId, setDraggingId] = useState<string | null>(null);
  const [dragOverCol, setDragOverCol] = useState<string | null>(null);
  const [transitionBusy, setTransitionBusy] = useState(false);
  const [publishTarget, setPublishTarget] = useState<{ topicId: string; title: string } | null>(null);
  const [publishWorkIds, setPublishWorkIds] = useState<string[]>([]);
  const [publishAt, setPublishAt] = useState("");
  const [myWorks, setMyWorks] = useState<MyWorkOption[] | null>(null);
  const [linkTarget, setLinkTarget] = useState<TopicDetail | null>(null);
  const [linkWorkIds, setLinkWorkIds] = useState<string[]>([]);

  // 深链：?tab=board / ?highlight=<inspiration id> / ?topic=<topic id>
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const tp = params.get("topic");
    if (params.get("tab") === "board" || tp) setTab("board");
    if (tp) setDeepLinkTopic(tp);
    const hl = params.get("highlight");
    if (hl) setHighlightId(hl);
    setUrlReady(true);
  }, []);

  const loadLibrary = useCallback(async () => {
    setLoading(true);
    try {
      const result = await listInspirations({
        status: filters.status || undefined,
        insight_type: filters.insight_type || undefined,
        source_type: filters.source_type || undefined,
        q: filters.q || undefined,
        page,
        page_size: 12,
      });
      setData(result);
      setError(null);
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }, [filters, page]);

  useEffect(() => {
    if (!urlReady) return;
    void loadLibrary();
  }, [loadLibrary, reloadTick, urlReady]);

  useEffect(() => {
    setSelected([]);
  }, [filters, page]);

  // 高亮定位卡片
  useEffect(() => {
    if (!urlReady || !highlightId) return;
    getInspiration(highlightId)
      .then((card) => setHighlightCard(card))
      .catch(() => setHighlightCard(null));
  }, [urlReady, highlightId]);

  const loadBoard = useCallback(async () => {
    setBoardLoading(true);
    try {
      const result = await getTopicBoard();
      setBoard(result);
      setBoardError(null);
    } catch (err) {
      setBoardError(err);
    } finally {
      setBoardLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!urlReady || tab !== "board") return;
    void loadBoard();
  }, [urlReady, tab, boardTick, loadBoard]);

  const loadTopicDetail = useCallback(async (topicId: string) => {
    setSelectedTopicId(topicId);
    try {
      const detail = await getTopic(topicId);
      setTopicDetail(detail);
    } catch (err) {
      setTopicNotice({ text: `加载选题卡失败：${errorMessage(err)}`, tone: "error" });
    }
  }, []);

  // 深链 ?topic=<id>：打开看板后自动加载选题详情
  useEffect(() => {
    if (!urlReady || !deepLinkTopic) return;
    void loadTopicDetail(deepLinkTopic);
  }, [urlReady, deepLinkTopic, loadTopicDetail]);

  // 需要选择我的作品时按需加载
  useEffect(() => {
    if ((!publishTarget && !linkTarget) || myWorks !== null) return;
    listMyWorkOptions()
      .then((res) => setMyWorks(res.items))
      .catch(() => setMyWorks([]));
  }, [publishTarget, linkTarget, myWorks]);

  const refreshAll = useCallback(() => {
    setReloadTick((tick) => tick + 1);
    setBoardTick((tick) => tick + 1);
  }, []);

  // ------------------------------------------------------------------ 灵感卡动作

  const handleStatus = useCallback(
    async (card: InspirationRecord, status: InspirationStatus) => {
      if (busy) return;
      setBusy(`status:${card.id}`);
      setNotice(null);
      try {
        await updateInspiration(card.id, { status });
        setNotice({ text: `已将灵感卡状态更新为「${STATUS_LABEL[status]}」，已写入审计日志。`, tone: "ok" });
        if (highlightCard?.id === card.id) setHighlightCard({ ...highlightCard, status });
        refreshAll();
      } catch (err) {
        setNotice({ text: `状态更新失败：${errorMessage(err)}`, tone: "error" });
      } finally {
        setBusy(null);
      }
    },
    [busy, highlightCard, refreshAll],
  );

  const startEdit = useCallback((card: InspirationRecord) => {
    setEditId(card.id);
    setEditForm({
      excerpt: card.excerpt ?? "",
      my_judgment: card.my_judgment ?? "",
      tags: card.tags.join(", "),
      insight_type: card.insight_type,
    });
  }, []);

  const saveEdit = useCallback(
    async (cardId: string) => {
      if (busy) return;
      setBusy(`save:${cardId}`);
      setNotice(null);
      try {
        await updateInspiration(cardId, {
          excerpt: editForm.excerpt.trim() || null,
          my_judgment: editForm.my_judgment.trim() || null,
          tags: tagsFromInput(editForm.tags),
          insight_type: editForm.insight_type,
        });
        setEditId(null);
        setNotice({ text: "灵感卡修改已保存。", tone: "ok" });
        if (highlightCard?.id === cardId) void getInspiration(cardId).then(setHighlightCard).catch(() => undefined);
        refreshAll();
      } catch (err) {
        setNotice({ text: `保存失败：${errorMessage(err)}`, tone: "error" });
      } finally {
        setBusy(null);
      }
    },
    [busy, editForm, highlightCard, refreshAll],
  );

  const toggleSelect = useCallback((id: string) => {
    setSelected((current) => (current.includes(id) ? current.filter((item) => item !== id) : [...current, id]));
  }, []);

  const selectedCards = useMemo(
    () => (data?.items ?? []).filter((item) => selected.includes(item.id)),
    [data, selected],
  );
  const allSelectedDropped = selectedCards.length > 0 && selectedCards.every((item) => item.status === "dropped");

  const openTopicCreate = useCallback((cards: InspirationRecord[]) => {
    const titles: string[] = [];
    for (const card of cards.slice(0, 3)) {
      const text = (card.excerpt || card.my_judgment || "").trim().slice(0, 50);
      if (text && !titles.includes(text)) titles.push(text);
    }
    setTopicSourceIds(cards.map((card) => card.id));
    setTopicForm({ titles: titles.join("\n"), angle: "", audience: "", highlight: "" });
    setTopicFormOpen(true);
    setNotice(null);
  }, []);

  const submitTopicCreate = useCallback(
    async (event: FormEvent) => {
      event.preventDefault();
      if (busy) return;
      const titles = topicForm.titles
        .split("\n")
        .map((line) => line.trim())
        .filter(Boolean);
      if (!titles.length) {
        setNotice({ text: "至少填写 1 个标题候选。", tone: "error" });
        return;
      }
      setBusy("topic-create");
      setNotice(null);
      try {
        const topic = await createTopic({
          title_candidates: titles,
          angle: topicForm.angle.trim() || undefined,
          audience: topicForm.audience.trim() || undefined,
          expected_highlight: topicForm.highlight.trim() || undefined,
          inspiration_ids: topicSourceIds.length ? topicSourceIds : undefined,
        });
        setTopicFormOpen(false);
        setSelected([]);
        setTab("board");
        setBoardTick((tick) => tick + 1);
        setSelectedTopicId(topic.id);
        setTopicDetail(topic);
        setTopicNotice({
          text: `已创建选题卡（关联 ${topicSourceIds.length} 张灵感卡）；当前状态「待评估」。`,
          tone: "ok",
        });
        setReloadTick((tick) => tick + 1);
      } catch (err) {
        setNotice({ text: `创建选题卡失败：${errorMessage(err)}`, tone: "error" });
      } finally {
        setBusy(null);
      }
    },
    [busy, topicForm, topicSourceIds],
  );

  const submitManualInspiration = useCallback(
    async (event: FormEvent) => {
      event.preventDefault();
      if (busy) return;
      if (!createForm.excerpt.trim()) {
        setNotice({ text: "请填写摘录内容。", tone: "error" });
        return;
      }
      setBusy("create");
      setNotice(null);
      try {
        await createInspiration({
          source_type: "manual",
          excerpt: createForm.excerpt.trim(),
          insight_type: createForm.insight_type,
          my_judgment: createForm.my_judgment.trim() || undefined,
          tags: tagsFromInput(createForm.tags),
        });
        setCreateOpen(false);
        setCreateForm({ excerpt: "", insight_type: "topic", my_judgment: "", tags: "" });
        setNotice({ text: "已新建手动灵感卡（source_type=manual，无来源跳转链接）。", tone: "ok" });
        refreshAll();
      } catch (err) {
        setNotice({ text: `新建失败：${errorMessage(err)}`, tone: "error" });
      } finally {
        setBusy(null);
      }
    },
    [busy, createForm, refreshAll],
  );

  const submitBatchDelete = useCallback(async () => {
    if (busy || !selected.length) return;
    setBusy("batch-delete");
    setNotice(null);
    try {
      const res = await batchDeleteInspirations(selected);
      setNotice({
        text: `已删除 ${res.deleted} 张已放弃的灵感卡${res.skipped.length ? `；跳过 ${res.skipped.length} 张非已放弃卡片` : ""}${
          res.not_found.length ? `；${res.not_found.length} 张不存在` : ""
        }。来源作品/评论等原始数据不受影响。`,
        tone: "ok",
      });
      setSelected([]);
      refreshAll();
    } catch (err) {
      setNotice({ text: `批量删除失败：${errorMessage(err)}`, tone: "error" });
    } finally {
      setBusy(null);
    }
  }, [busy, refreshAll, selected]);

  // ------------------------------------------------------------------ 选题卡动作

  const doTransition = useCallback(
    async (topicId: string, toStatus: TopicStatus, options: { my_work_ids?: string[]; published_at?: string } = {}) => {
      if (transitionBusy) return;
      setTransitionBusy(true);
      setTopicNotice(null);
      try {
        const res = await transitionTopic(topicId, toStatus, options);
        setTopicNotice({
          text: `已流转为「${TOPIC_STATUS_LABEL[toStatus]}」。${res.warning ? `提示：${res.warning}` : ""}`,
          tone: "ok",
        });
        setBoardTick((tick) => tick + 1);
        setTopicDetail(res.topic);
        setSelectedTopicId(res.topic.id);
      } catch (err) {
        const allowed =
          err instanceof ApiError && err.code === "INVALID_TOPIC_TRANSITION"
            ? `（允许的下一状态：${((err.details as { allowed_labels?: string[] } | undefined)?.allowed_labels ?? []).join("、") || "无"}）`
            : "";
        setTopicNotice({ text: `状态迁移被拒绝：${errorMessage(err)}${allowed}`, tone: "error" });
      } finally {
        setTransitionBusy(false);
      }
    },
    [transitionBusy],
  );

  const findTopic = useCallback(
    (topicId: string): TopicItem | undefined => {
      for (const column of board?.columns ?? []) {
        const found = column.items.find((item) => item.id === topicId);
        if (found) return found;
      }
      return undefined;
    },
    [board],
  );

  const requestTransition = useCallback(
    (topic: TopicItem, toStatus: TopicStatus) => {
      if (topic.status === toStatus) return;
      if (!topic.allowed_transitions.includes(toStatus)) {
        setTopicNotice({
          text: `非法迁移：不能从「${TOPIC_STATUS_LABEL[topic.status]}」直接变为「${TOPIC_STATUS_LABEL[toStatus]}」；允许：${
            topic.allowed_transitions_labels.join("、") || "无（终态）"
          }。`,
          tone: "error",
        });
        return;
      }
      if (toStatus === "published") {
        setPublishTarget({ topicId: topic.id, title: topic.title_candidates[0] ?? "未命名选题" });
        setPublishWorkIds(topic.my_work_id ? [topic.my_work_id] : []);
        setPublishAt("");
        setTopicNotice(null);
        return;
      }
      void doTransition(topic.id, toStatus);
    },
    [doTransition],
  );

  const submitPublish = useCallback(async () => {
    if (!publishTarget) return;
    const target = publishTarget;
    setPublishTarget(null);
    await doTransition(target.topicId, "published", {
      my_work_ids: publishWorkIds.length ? publishWorkIds : undefined,
      published_at: publishAt ? new Date(publishAt).toISOString() : undefined,
    });
  }, [doTransition, publishAt, publishTarget, publishWorkIds]);

  const submitLinkWorks = useCallback(async () => {
    if (!linkTarget) return;
    setTransitionBusy(true);
    setTopicNotice(null);
    try {
      const updated = await updateTopic(linkTarget.id, { my_work_ids: linkWorkIds });
      setTopicDetail(updated);
      setLinkTarget(null);
      setTopicNotice({ text: "已更新关联的我的作品。", tone: "ok" });
      setBoardTick((tick) => tick + 1);
    } catch (err) {
      setTopicNotice({ text: `关联我的作品失败：${errorMessage(err)}`, tone: "error" });
    } finally {
      setTransitionBusy(false);
    }
  }, [linkTarget, linkWorkIds]);

  const handleDrop = useCallback(
    (event: DragEvent<HTMLDivElement>, toStatus: TopicStatus) => {
      event.preventDefault();
      setDragOverCol(null);
      const id = event.dataTransfer.getData("text/plain") || draggingId;
      setDraggingId(null);
      if (!id) return;
      const topic = findTopic(id);
      if (!topic || topic.status === toStatus) return;
      requestTransition(topic, toStatus);
    },
    [draggingId, findTopic, requestTransition],
  );

  const totalTopics = useMemo(() => (board?.columns ?? []).reduce((sum, col) => sum + col.count, 0), [board]);

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-ink">灵感与选题</h1>
          <p className="mt-1 text-[13px] text-ink-2">
            灵感卡承接作品 / 拆解 / 评论 / 热榜 / 热词 / 手动输入；勾选灵感卡合并生成选题卡，按合法状态流转推进到发布与复盘。
          </p>
        </div>
        <div className="flex items-center gap-1 rounded-lg border border-line bg-surface p-1">
          {(
            [
              { key: "library", label: "灵感库" },
              { key: "board", label: `选题看板${board ? `（${totalTopics}）` : ""}` },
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

      {tab === "library" ? (
        <>
          {/* 高亮定位卡（来自其它页面「查看灵感卡」链接 ?highlight=） */}
          {highlightCard ? (
            <div className="rounded-xl border border-brand/40 bg-brand-soft/30 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-semibold text-brand-strong">已定位到灵感卡（{highlightCard.id.slice(0, 8)}…）</span>
                <span className="flex items-center gap-2 text-[11px]">
                  {highlightCard.topics?.length ? (
                    <button type="button" className="underline underline-offset-2" onClick={() => setTab("board")}>
                      已关联 {highlightCard.topics.length} 张选题卡 →
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className="text-ink-2 hover:text-ink"
                    onClick={() => {
                      setHighlightCard(null);
                      setHighlightId(null);
                    }}
                  >
                    关闭定位
                  </button>
                </span>
              </div>
              <p className="mt-1.5 text-[13px] leading-6 text-ink">{highlightCard.excerpt || "（无摘录）"}</p>
              <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-ink-2">
                <span>{INSIGHT_LABELS[highlightCard.insight_type] ?? highlightCard.insight_type}</span>
                <span className={clsx("chip", STATUS_CLS[highlightCard.status])}>{STATUS_LABEL[highlightCard.status]}</span>
                {highlightCard.source_resolved ? (
                  highlightCard.source_resolved.external ? (
                    <a href={highlightCard.source_resolved.href} target="_blank" rel="noreferrer" className="text-brand-strong underline">
                      来源：{highlightCard.source_resolved.label} · {highlightCard.source_resolved.title} ↗
                    </a>
                  ) : (
                    <Link href={highlightCard.source_resolved.href} className="text-brand-strong underline">
                      来源：{highlightCard.source_resolved.label} · {highlightCard.source_resolved.title}
                    </Link>
                  )
                ) : (
                  <span>手动创建</span>
                )}
              </div>
            </div>
          ) : null}

          {/* 新建与筛选 */}
          <div className="panel space-y-3 p-4">
            <div className="flex flex-wrap items-end gap-2">
              <label className="flex flex-col gap-1 text-[11px] text-ink-3">
                状态
                <select
                  value={filters.status}
                  onChange={(event) => {
                    setFilters((prev) => ({ ...prev, status: event.target.value as InspirationStatus | "" }));
                    setPage(1);
                  }}
                  className={SELECT_CLS}
                >
                  <option value="">全部状态</option>
                  {INSPIRATION_STATUSES.map((status) => (
                    <option key={status} value={status}>
                      {STATUS_LABEL[status]}（{status}）
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex flex-col gap-1 text-[11px] text-ink-3">
                洞察类型
                <select
                  value={filters.insight_type}
                  onChange={(event) => {
                    setFilters((prev) => ({ ...prev, insight_type: event.target.value }));
                    setPage(1);
                  }}
                  className={SELECT_CLS}
                >
                  <option value="">全部类型</option>
                  {INSIGHT_OPTIONS.map((value) => (
                    <option key={value} value={value}>
                      {INSIGHT_LABELS[value]}（{value}）
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex flex-col gap-1 text-[11px] text-ink-3">
                来源
                <select
                  value={filters.source_type}
                  onChange={(event) => {
                    setFilters((prev) => ({ ...prev, source_type: event.target.value }));
                    setPage(1);
                  }}
                  className={SELECT_CLS}
                >
                  <option value="">全部来源</option>
                  {Object.entries(SOURCE_LABELS).map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex min-w-52 flex-col gap-1 text-[11px] text-ink-3">
                关键词（摘录 / 我的判断）
                <input
                  value={qInput}
                  onChange={(event) => setQInput(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") {
                      setFilters((prev) => ({ ...prev, q: qInput.trim() }));
                      setPage(1);
                    }
                  }}
                  placeholder="如：报价单"
                  className={clsx(INPUT_CLS, "w-56")}
                />
              </label>
              <button
                type="button"
                className="btn-primary px-3 py-1.5 text-xs"
                onClick={() => {
                  setFilters((prev) => ({ ...prev, q: qInput.trim() }));
                  setPage(1);
                }}
              >
                搜索
              </button>
              <button
                type="button"
                className="btn-ghost px-3 py-1.5 text-xs"
                onClick={() => {
                  setFilters({ status: "", insight_type: "", source_type: "", q: "" });
                  setQInput("");
                  setPage(1);
                }}
              >
                重置
              </button>
              <button type="button" className="btn-primary ml-auto px-3 py-1.5 text-xs" onClick={() => setCreateOpen((v) => !v)}>
                {createOpen ? "收起新建" : "＋ 新建灵感"}
              </button>
            </div>

            {createOpen ? (
              <form onSubmit={(event) => void submitManualInspiration(event)} className="space-y-2 rounded-lg border border-line bg-surface-2/40 p-3">
                <div className="text-xs font-semibold text-ink">新建手动灵感卡（source_type=manual）</div>
                <textarea
                  value={createForm.excerpt}
                  onChange={(event) => setCreateForm((prev) => ({ ...prev, excerpt: event.target.value }))}
                  rows={2}
                  maxLength={2000}
                  placeholder="摘录 / 灵感原文（必填）"
                  className={clsx(INPUT_CLS, "resize-y")}
                />
                <div className="grid gap-2 md:grid-cols-3">
                  <select
                    value={createForm.insight_type}
                    onChange={(event) => setCreateForm((prev) => ({ ...prev, insight_type: event.target.value as InspirationInsightType }))}
                    className={SELECT_CLS}
                    aria-label="洞察类型"
                  >
                    {INSIGHT_OPTIONS.map((value) => (
                      <option key={value} value={value}>
                        {INSIGHT_LABELS[value]}（{value}）
                      </option>
                    ))}
                  </select>
                  <input
                    value={createForm.my_judgment}
                    onChange={(event) => setCreateForm((prev) => ({ ...prev, my_judgment: event.target.value }))}
                    placeholder="我的判断（可选）"
                    className={INPUT_CLS}
                  />
                  <input
                    value={createForm.tags}
                    onChange={(event) => setCreateForm((prev) => ({ ...prev, tags: event.target.value }))}
                    placeholder="标签（逗号分隔，可选）"
                    className={INPUT_CLS}
                  />
                </div>
                <button type="submit" className="btn-primary px-3 py-1.5 text-xs" disabled={busy === "create"}>
                  {busy === "create" ? "创建中…" : "保存灵感卡"}
                </button>
              </form>
            ) : null}

            {selected.length > 0 ? (
              <div className="flex flex-wrap items-center gap-2 rounded-lg border border-brand/30 bg-brand-soft/40 px-3 py-2 text-xs">
                <span className="font-medium text-brand-strong">已选 {selected.length} 张灵感卡</span>
                <button type="button" className="btn-primary px-2.5 py-1 text-xs" onClick={() => openTopicCreate(selectedCards)}>
                  合并生成选题卡
                </button>
                <button
                  type="button"
                  className="rounded-md border border-rose-300 px-2.5 py-1 text-xs text-rose-700 hover:bg-rose-50 disabled:opacity-40"
                  disabled={!allSelectedDropped || busy === "batch-delete"}
                  title={allSelectedDropped ? "仅删除已放弃（dropped）的灵感卡" : "仅已放弃状态的卡片可删除；请先筛选 dropped 或取消勾选其他状态"}
                  onClick={() => void submitBatchDelete()}
                >
                  {busy === "batch-delete" ? "删除中…" : "删除已放弃"}
                </button>
                <button type="button" className="text-ink-2 underline underline-offset-2" onClick={() => setSelected([])}>
                  清空选择
                </button>
                {!allSelectedDropped ? <span className="text-[11px] text-ink-3">批量删除仅作用于 dropped 卡片</span> : null}
              </div>
            ) : null}

            {notice ? <NoticeBar notice={notice} onClose={() => setNotice(null)} /> : null}
          </div>

          {/* 灵感卡列表 */}
          {error && !data ? (
            <ErrorBlock
              title="加载灵感库失败"
              message={errorMessage(error)}
              action={
                <button type="button" className="btn-primary px-3 py-1.5 text-xs" onClick={() => setReloadTick((tick) => tick + 1)}>
                  重试
                </button>
              }
            />
          ) : loading && !data ? (
            <div className="grid gap-3 md:grid-cols-2">
              {Array.from({ length: 4 }).map((_, index) => (
                <div key={index} className="skeleton h-40 w-full" />
              ))}
            </div>
          ) : data && data.items.length === 0 ? (
            <div className="panel flex flex-col items-center gap-1 px-4 py-10 text-center text-xs text-ink-2">
              <span className="text-[13px] font-medium text-ink">没有符合条件的灵感卡</span>
              <span className="text-ink-3">可在作品详情 / 拆解报告 / 热榜 / 热词 / 评论区一键转灵感，或点击「新建灵感」手动创建。</span>
            </div>
          ) : data ? (
            <>
              <div className="grid gap-3 md:grid-cols-2">
                {data.items.map((card) => {
                  const isSelected = selected.includes(card.id);
                  const isEditing = editId === card.id;
                  const isHighlighted = highlightId === card.id;
                  return (
                    <article
                      key={card.id}
                      className={clsx(
                        "panel flex flex-col gap-2 p-4",
                        isSelected ? "ring-2 ring-brand/50" : "",
                        isHighlighted ? "border-brand" : "",
                      )}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <input
                            type="checkbox"
                            checked={isSelected}
                            onChange={() => toggleSelect(card.id)}
                            className="h-3.5 w-3.5 rounded border-line accent-brand"
                            aria-label={`选择灵感卡 ${card.id}`}
                          />
                          <SourceBadge type={card.source_type as SourceType} />
                          <span className="chip bg-slate-100 text-slate-700">{INSIGHT_LABELS[card.insight_type] ?? card.insight_type}</span>
                          <span className={clsx("chip", STATUS_CLS[card.status])}>{STATUS_LABEL[card.status]}</span>
                        </div>
                        <span className="text-[11px] text-ink-3">{formatDateTime(card.created_at)}</span>
                      </div>

                      {isEditing ? (
                        <div className="space-y-2">
                          <textarea
                            value={editForm.excerpt}
                            onChange={(event) => setEditForm((prev) => ({ ...prev, excerpt: event.target.value }))}
                            rows={3}
                            maxLength={2000}
                            className={clsx(INPUT_CLS, "resize-y")}
                            aria-label="摘录"
                          />
                          <div className="grid gap-2 sm:grid-cols-2">
                            <input
                              value={editForm.my_judgment}
                              onChange={(event) => setEditForm((prev) => ({ ...prev, my_judgment: event.target.value }))}
                              maxLength={1000}
                              placeholder="我的判断"
                              className={INPUT_CLS}
                            />
                            <input
                              value={editForm.tags}
                              onChange={(event) => setEditForm((prev) => ({ ...prev, tags: event.target.value }))}
                              placeholder="标签（逗号分隔）"
                              className={INPUT_CLS}
                            />
                            <select
                              value={editForm.insight_type}
                              onChange={(event) =>
                                setEditForm((prev) => ({ ...prev, insight_type: event.target.value as InspirationInsightType }))
                              }
                              className={SELECT_CLS}
                              aria-label="洞察类型"
                            >
                              {INSIGHT_OPTIONS.map((value) => (
                                <option key={value} value={value}>
                                  {INSIGHT_LABELS[value]}（{value}）
                                </option>
                              ))}
                            </select>
                          </div>
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              className="btn-primary px-3 py-1.5 text-xs"
                              disabled={busy === `save:${card.id}`}
                              onClick={() => void saveEdit(card.id)}
                            >
                              {busy === `save:${card.id}` ? "保存中…" : "保存修改"}
                            </button>
                            <button type="button" className="btn-ghost px-3 py-1.5 text-xs" onClick={() => setEditId(null)}>
                              取消
                            </button>
                          </div>
                        </div>
                      ) : (
                        <>
                          <p className="whitespace-pre-wrap text-[13px] leading-6 text-ink">{card.excerpt || "（无摘录）"}</p>
                          {card.my_judgment ? <p className="text-xs leading-5 text-ink-2">我的判断：{card.my_judgment}</p> : null}
                        </>
                      )}

                      {card.tags.length ? (
                        <div className="flex flex-wrap gap-1">
                          {card.tags.map((tag) => (
                            <span key={tag} className="chip bg-slate-100 text-slate-600">
                              #{tag}
                            </span>
                          ))}
                        </div>
                      ) : null}

                      <div className="mt-auto flex flex-wrap items-center justify-between gap-2 border-t border-line pt-2 text-[11px] text-ink-2">
                        <span className="min-w-0">
                          {card.source_resolved ? (
                            card.source_resolved.external ? (
                              <a href={card.source_resolved.href} target="_blank" rel="noreferrer" className="text-brand-strong underline">
                                回溯来源：{card.source_resolved.label} · {card.source_resolved.title} ↗
                              </a>
                            ) : (
                              <Link href={card.source_resolved.href} className="text-brand-strong underline">
                                回溯来源：{card.source_resolved.label} · {card.source_resolved.title}
                              </Link>
                            )
                          ) : card.source_type === "manual" ? (
                            <span className="text-ink-3">手动创建（无来源跳转）</span>
                          ) : (
                            <span className="text-ink-3">来源：{SOURCE_LABELS[card.source_type] ?? card.source_type}</span>
                          )}
                        </span>
                        <span className="flex shrink-0 items-center gap-1.5">
                          <select
                            value={card.status}
                            onChange={(event) => void handleStatus(card, event.target.value as InspirationStatus)}
                            disabled={busy === `status:${card.id}`}
                            className={clsx(SELECT_CLS, "py-1")}
                            aria-label="切换状态"
                          >
                            {INSPIRATION_STATUSES.map((status) => (
                              <option key={status} value={status}>
                                {STATUS_LABEL[status]}
                              </option>
                            ))}
                          </select>
                          <button type="button" className="rounded-md border border-line px-2 py-1 hover:bg-slate-50" onClick={() => startEdit(card)}>
                            编辑
                          </button>
                          <button
                            type="button"
                            className="rounded-md border border-brand/40 bg-brand-soft/40 px-2 py-1 font-medium text-brand-strong hover:bg-brand-soft"
                            onClick={() => openTopicCreate([card])}
                          >
                            转选题
                          </button>
                        </span>
                      </div>
                    </article>
                  );
                })}
              </div>

              {data.pages > 1 ? (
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
                    共 {data.total} 张 · 第 {data.page} / {data.pages} 页
                  </span>
                  <button
                    type="button"
                    className="btn-ghost px-3 py-1.5 text-xs disabled:opacity-40"
                    disabled={page >= data.pages || loading}
                    onClick={() => setPage((current) => current + 1)}
                  >
                    下一页
                  </button>
                </div>
              ) : null}
            </>
          ) : null}
        </>
      ) : (
        /* ------------------------------------------------ 选题看板 */
        <>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs text-ink-2">
              共 {totalTopics} 张选题卡 · 可拖拽卡片到目标列或使用卡片按钮流转（非法迁移会被服务端拒绝并提示允许的下一状态）
            </span>
            <button
              type="button"
              className="btn-ghost ml-auto px-2.5 py-1.5 text-xs"
              onClick={() => listMyWorkOptions().then((res) => setMyWorks(res.items)).catch(() => setMyWorks([]))}
            >
              刷新我的作品选项
            </button>
            <button
              type="button"
              className="btn-primary px-3 py-1.5 text-xs"
              onClick={() => {
                setTopicSourceIds([]);
                setTopicForm({ titles: "", angle: "", audience: "", highlight: "" });
                setTopicFormOpen(true);
                setTopicNotice(null);
              }}
            >
              ＋ 新建选题卡
            </button>
          </div>

          {topicNotice ? <NoticeBar notice={topicNotice} onClose={() => setTopicNotice(null)} /> : null}

          {boardError && !board ? (
            <ErrorBlock
              title="加载选题看板失败"
              message={errorMessage(boardError)}
              action={
                <button type="button" className="btn-primary px-3 py-1.5 text-xs" onClick={() => setBoardTick((tick) => tick + 1)}>
                  重试
                </button>
              }
            />
          ) : boardLoading && !board ? (
            <div className="skeleton h-64 w-full" />
          ) : board ? (
            <div className="overflow-x-auto pb-2">
              <div className="flex min-w-[1280px] gap-3">
                {board.columns.map((column) => (
                  <div
                    key={column.status}
                    className={clsx(
                      "flex w-52 shrink-0 flex-col rounded-xl border-2 bg-surface-2/30 p-2 transition-colors",
                      TOPIC_COLUMN_CLS[column.status],
                      dragOverCol === column.status ? "bg-brand-soft/40" : "",
                    )}
                    onDragOver={(event) => {
                      event.preventDefault();
                      setDragOverCol(column.status);
                    }}
                    onDragLeave={() => setDragOverCol((prev) => (prev === column.status ? null : prev))}
                    onDrop={(event) => handleDrop(event, column.status)}
                  >
                    <div className="flex items-center justify-between px-1 py-1.5">
                      <span className="text-xs font-semibold text-ink">{column.label}</span>
                      <span className="text-[11px] text-ink-3">{column.count}</span>
                    </div>
                    <div className="flex flex-1 flex-col gap-2">
                      {column.items.length === 0 ? (
                        <div className="rounded-lg border border-dashed border-line px-2 py-4 text-center text-[11px] text-ink-3">
                          {column.terminal ? "终态" : "暂无选题"}
                        </div>
                      ) : (
                        column.items.map((topic) => (
                          <div
                            key={topic.id}
                            draggable
                            onDragStart={(event) => {
                              event.dataTransfer.setData("text/plain", topic.id);
                              event.dataTransfer.effectAllowed = "move";
                              setDraggingId(topic.id);
                            }}
                            onDragEnd={() => setDraggingId(null)}
                            onClick={() => void loadTopicDetail(topic.id)}
                            className={clsx(
                              "cursor-grab rounded-lg border bg-surface p-2.5 shadow-sm active:cursor-grabbing",
                              selectedTopicId === topic.id ? "border-brand ring-1 ring-brand/40" : "border-line",
                              draggingId === topic.id ? "opacity-50" : "",
                            )}
                          >
                            <div className="line-clamp-2 text-xs font-semibold leading-5 text-ink">{topic.title_candidates[0] ?? "未命名选题"}</div>
                            {topic.angle ? <p className="mt-1 line-clamp-2 text-[11px] leading-4 text-ink-3">{topic.angle}</p> : null}
                            <div className="mt-1.5 flex flex-wrap items-center gap-1 text-[10px] text-ink-3">
                              {topic.inspiration_count ? <span className="chip bg-slate-100 text-slate-600">灵感 {topic.inspiration_count}</span> : null}
                              {topic.my_work_count ? <span className="chip bg-emerald-50 text-emerald-700">我的作品 {topic.my_work_count}</span> : null}
                              {topic.status === "published" && !topic.my_work_count ? (
                                <span className="chip bg-amber-50 text-amber-700">未关联作品</span>
                              ) : null}
                            </div>
                            {topic.allowed_transitions.length ? (
                              <div className="mt-2 flex flex-wrap gap-1">
                                {topic.allowed_transitions.map((next) => (
                                  <button
                                    key={next}
                                    type="button"
                                    disabled={transitionBusy}
                                    onClick={(event) => {
                                      event.stopPropagation();
                                      requestTransition(topic, next);
                                    }}
                                    className={clsx(
                                      "rounded border px-1.5 py-0.5 text-[10px] font-medium disabled:opacity-50",
                                      next === "dropped"
                                        ? "border-rose-200 text-rose-700 hover:bg-rose-50"
                                        : "border-brand/40 bg-brand-soft/40 text-brand-strong hover:bg-brand-soft",
                                    )}
                                  >
                                    → {TOPIC_STATUS_LABEL[next]}
                                  </button>
                                ))}
                              </div>
                            ) : null}
                          </div>
                        ))
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ) : null}

          {/* 选题卡详情与来源链 */}
          {topicDetail ? (
            <section className="panel space-y-4 p-4">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-sm font-semibold text-ink">{topicDetail.title_candidates[0] ?? "未命名选题"}</h2>
                    <span className="chip bg-slate-100 text-slate-700">{TOPIC_STATUS_LABEL[topicDetail.status]}</span>
                    {topicDetail.published_at ? (
                      <span className="text-[11px] text-ink-3">发布于 {formatDateTime(topicDetail.published_at)}</span>
                    ) : null}
                  </div>
                  <p className="mt-0.5 text-[11px] text-ink-3">
                    创建于 {formatDateTime(topicDetail.created_at)} · 更新于 {formatDateTime(topicDetail.updated_at)} ·{" "}
                    {topicDetail.allowed_transitions.length
                      ? `允许的下一状态：${topicDetail.allowed_transitions_labels.join("、")}`
                      : "终态（不可再迁移）"}
                  </p>
                </div>
                <button type="button" className="text-xs text-ink-3 hover:text-ink" onClick={() => setTopicDetail(null)}>
                  收起详情
                </button>
              </div>

              {topicDetail.my_works_warning ? (
                <div className="rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2 text-xs text-amber-800">
                  {topicDetail.my_works_warning}
                </div>
              ) : null}

              <div className="grid gap-3 md:grid-cols-3">
                <div className="rounded-lg border border-line p-3">
                  <div className="text-[11px] text-ink-3">标题候选（{topicDetail.title_candidates.length}）</div>
                  <ul className="mt-1 list-disc space-y-1 pl-4 text-[13px] leading-6 text-ink">
                    {topicDetail.title_candidates.map((title) => (
                      <li key={title}>{title}</li>
                    ))}
                  </ul>
                </div>
                <div className="rounded-lg border border-line p-3 text-[13px] leading-6 text-ink-2">
                  <div className="text-[11px] text-ink-3">切入角度</div>
                  <p className="mt-1 whitespace-pre-wrap">{topicDetail.angle || "—"}</p>
                  <div className="mt-2 text-[11px] text-ink-3">目标人群</div>
                  <p className="mt-0.5">{topicDetail.audience || "—"}</p>
                </div>
                <div className="rounded-lg border border-line p-3 text-[13px] leading-6 text-ink-2">
                  <div className="text-[11px] text-ink-3">预期亮点</div>
                  <p className="mt-1 whitespace-pre-wrap">{topicDetail.expected_highlight || "—"}</p>
                  {topicDetail.planned_date ? (
                    <p className="mt-2 text-[11px] text-ink-3">计划日期：{topicDetail.planned_date}</p>
                  ) : null}
                </div>
              </div>

              {/* 来源链：选题 → 灵感卡 → 原对象 */}
              <div>
                <h3 className="text-xs font-semibold text-ink">来源链（{topicDetail.inspirations.length} 张灵感卡）</h3>
                {topicDetail.inspirations.length === 0 ? (
                  <p className="mt-1.5 text-xs text-ink-3">该选题卡未关联灵感卡（手动创建）。</p>
                ) : (
                  <div className="mt-1.5 space-y-2">
                    {topicDetail.inspirations.map((card) => (
                      <div key={card.id} className="rounded-lg border border-line p-2.5 text-xs">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <SourceBadge type={card.source_type as SourceType} />
                          <span className="chip bg-slate-100 text-slate-700">{INSIGHT_LABELS[card.insight_type] ?? card.insight_type}</span>
                          <span className={clsx("chip", STATUS_CLS[card.status])}>{STATUS_LABEL[card.status]}</span>
                          <span className="text-[11px] text-ink-3">{formatDateTime(card.created_at)}</span>
                          {card.source_resolved ? (
                            card.source_resolved.external ? (
                              <a
                                href={card.source_resolved.href}
                                target="_blank"
                                rel="noreferrer"
                                className="ml-auto text-[11px] text-brand-strong underline"
                              >
                                第 2 级跳转：{card.source_resolved.label} · {card.source_resolved.title} ↗
                              </a>
                            ) : (
                              <Link
                                href={card.source_resolved.href}
                                className="ml-auto text-[11px] text-brand-strong underline"
                              >
                                第 2 级跳转：{card.source_resolved.label} · {card.source_resolved.title}
                              </Link>
                            )
                          ) : (
                            <span className="ml-auto text-[11px] text-ink-3">手动灵感（无来源对象）</span>
                          )}
                        </div>
                        <p className="mt-1.5 text-[13px] leading-6 text-ink">{card.excerpt || "（无摘录）"}</p>
                        {card.my_judgment ? <p className="mt-1 text-[11px] text-ink-2">我的判断：{card.my_judgment}</p> : null}
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* 参考作品 */}
              <div>
                <h3 className="text-xs font-semibold text-ink">参考作品（{topicDetail.reference_works.length}）</h3>
                {topicDetail.reference_works.length === 0 ? (
                  <p className="mt-1.5 text-xs text-ink-3">暂无参考作品（由来源为作品的灵感卡自动汇总，或合并时补充）。</p>
                ) : (
                  <div className="mt-1.5 flex flex-wrap gap-2">
                    {topicDetail.reference_works.map((work) => (
                      <Link
                        key={work.id}
                        href={work.href}
                        className="rounded-lg border border-line px-2.5 py-1.5 text-xs text-brand-strong hover:bg-slate-50"
                        title={work.title}
                      >
                        {work.title} →
                      </Link>
                    ))}
                  </div>
                )}
              </div>

              {/* 我的作品关联与复盘入口 */}
              <div>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-xs font-semibold text-ink">关联的我的作品（{topicDetail.my_works.length}）</h3>
                  <button
                    type="button"
                    className="btn-ghost px-2.5 py-1 text-xs"
                    onClick={() => {
                      setLinkTarget(topicDetail);
                      setLinkWorkIds(topicDetail.my_works.map((item) => item.id));
                    }}
                  >
                    {topicDetail.my_works.length ? "调整关联" : "关联我的作品"}
                  </button>
                </div>
                {topicDetail.my_works.length === 0 ? (
                  <p className="mt-1.5 text-xs text-ink-3">尚未关联我的作品；发布时可关联，发布后也可在此补挂。</p>
                ) : (
                  <div className="mt-1.5 flex flex-wrap gap-2">
                    {topicDetail.my_works.map((work) => (
                      <Link
                        key={work.id}
                        href={`/me?work=${work.id}`}
                        className="flex items-center gap-2 rounded-lg border border-line px-2.5 py-1.5 text-xs text-brand-strong hover:bg-slate-50"
                        title="前往我的账号复盘视图（对标对比 / T+1·3·7 快照 / 归因）"
                      >
                        {work.title || work.platform_work_id || "我的作品"} · 查看复盘 →
                      </Link>
                    ))}
                  </div>
                )}
              </div>

              {/* AI 脚本大纲（P1-F5） */}
              <ScriptPanel topicId={topicDetail.id} />

              {/* 审计时间线 */}
              <div>
                <h3 className="text-xs font-semibold text-ink">状态与操作审计（最近 {Math.min(topicDetail.activities.length, 12)} 条）</h3>
                <ul className="mt-1.5 space-y-1 text-[11px] text-ink-2">
                  {topicDetail.activities.slice(0, 12).map((activity) => (
                    <li key={activity.id} className="flex flex-wrap items-center gap-2">
                      <span className="text-ink-3">{formatDateTime(activity.created_at)}</span>
                      <span className="chip bg-slate-100 text-slate-700">{activity.action}</span>
                      {activity.action === "status_changed" ? (
                        <span>
                          {TOPIC_STATUS_LABEL[activity.detail.from as TopicStatus] ?? String(activity.detail.from)} →{" "}
                          {TOPIC_STATUS_LABEL[activity.detail.to as TopicStatus] ?? String(activity.detail.to)}
                        </span>
                      ) : activity.action === "updated" ? (
                        <span>字段：{((activity.detail.fields as string[] | undefined) ?? []).join("、")}</span>
                      ) : activity.action === "created" ? (
                        <span>创建（灵感 {String(activity.detail.inspiration_count ?? 0)} 张）</span>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </div>
            </section>
          ) : null}
        </>
      )}

      {/* ------------------------------------------------ 创建选题卡弹窗 */}
      {topicFormOpen ? (
        <div className="fixed inset-0 z-40 flex items-center justify-center bg-slate-900/40 p-4" role="dialog" aria-modal="true">
          <form
            onSubmit={(event) => void submitTopicCreate(event)}
            className="w-full max-w-lg space-y-3 rounded-xl border border-line bg-surface p-4 shadow-xl"
          >
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-ink">生成选题卡</h2>
              <button type="button" className="text-xs text-ink-3 hover:text-ink" onClick={() => setTopicFormOpen(false)}>
                关闭
              </button>
            </div>
            <p className="text-[11px] text-ink-3">
              {topicSourceIds.length
                ? `将关联已选 ${topicSourceIds.length} 张灵感卡（topic_sources），并自动汇总作品来源为参考作品。`
                : "未关联灵感卡，将创建手动选题卡。"}
              至少填写 1 个标题候选（每行 1 个，最多 5 个）。
            </p>
            <label className="block text-xs text-ink-2">
              标题候选（必填，每行一个）
              <textarea
                value={topicForm.titles}
                onChange={(event) => setTopicForm((prev) => ({ ...prev, titles: event.target.value }))}
                rows={3}
                className={clsx(INPUT_CLS, "mt-1 resize-y")}
                placeholder="装修增项避坑清单"
              />
            </label>
            <div className="grid gap-2 sm:grid-cols-2">
              <label className="block text-xs text-ink-2">
                切入角度
                <textarea
                  value={topicForm.angle}
                  onChange={(event) => setTopicForm((prev) => ({ ...prev, angle: event.target.value }))}
                  rows={2}
                  className={clsx(INPUT_CLS, "mt-1 resize-y")}
                  placeholder="用报价单逐项拆解增项"
                />
              </label>
              <div className="flex flex-col gap-2">
                <label className="block text-xs text-ink-2">
                  目标人群
                  <input
                    value={topicForm.audience}
                    onChange={(event) => setTopicForm((prev) => ({ ...prev, audience: event.target.value }))}
                    className={clsx(INPUT_CLS, "mt-1")}
                    placeholder="准备装修的年轻业主"
                  />
                </label>
                <label className="block text-xs text-ink-2">
                  预期亮点
                  <input
                    value={topicForm.highlight}
                    onChange={(event) => setTopicForm((prev) => ({ ...prev, highlight: event.target.value }))}
                    className={clsx(INPUT_CLS, "mt-1")}
                    placeholder="结尾给可打印清单"
                  />
                </label>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <button type="submit" className="btn-primary px-3.5 py-2 text-xs" disabled={busy === "topic-create"}>
                {busy === "topic-create" ? "创建中…" : "创建选题卡"}
              </button>
              <button type="button" className="btn-ghost px-3 py-2 text-xs" onClick={() => setTopicFormOpen(false)}>
                取消
              </button>
            </div>
          </form>
        </div>
      ) : null}

      {/* ------------------------------------------------ 发布弹窗（关联我的作品 + published_at） */}
      {publishTarget ? (
        <div className="fixed inset-0 z-40 flex items-center justify-center bg-slate-900/40 p-4" role="dialog" aria-modal="true">
          <div className="w-full max-w-md space-y-3 rounded-xl border border-line bg-surface p-4 shadow-xl">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-ink">发布选题卡</h2>
              <button type="button" className="text-xs text-ink-3 hover:text-ink" onClick={() => setPublishTarget(null)}>
                关闭
              </button>
            </div>
            <p className="text-xs text-ink-2">
              将「{publishTarget.title}」流转为「已发布」。可选择关联我的作品（可多选），不关联也可发布但会提示无法自动对比数据。
            </p>
            <div className="max-h-44 space-y-1.5 overflow-auto rounded-lg border border-line p-2">
              {myWorks === null ? (
                <span className="text-[11px] text-ink-3">加载我的作品中…</span>
              ) : myWorks.length === 0 ? (
                <span className="text-[11px] text-ink-3">暂无我的作品（可在「我的账号」模块创建/导入后回来关联）。</span>
              ) : (
                myWorks.map((work) => (
                  <label key={work.id} className="flex items-center gap-2 text-xs text-ink-2">
                    <input
                      type="checkbox"
                      checked={publishWorkIds.includes(work.id)}
                      onChange={() =>
                        setPublishWorkIds((prev) =>
                          prev.includes(work.id) ? prev.filter((item) => item !== work.id) : [...prev, work.id],
                        )
                      }
                      className="h-3.5 w-3.5 rounded border-line accent-brand"
                    />
                    <span className="truncate">{(work.title || work.platform_work_id || work.id) + " · " + (work.account_nickname ?? "")}</span>
                  </label>
                ))
              )}
            </div>
            <label className="block text-xs text-ink-2">
              发布时间（可选；留空为当前时间）
              <input
                type="datetime-local"
                value={publishAt}
                onChange={(event) => setPublishAt(event.target.value)}
                className={clsx(INPUT_CLS, "mt-1")}
              />
            </label>
            {publishWorkIds.length === 0 ? (
              <p className="text-[11px] text-amber-700">未选择我的作品：发布后将提示「尚未关联我的作品，发布后将无法自动对比数据」。</p>
            ) : null}
            <div className="flex items-center gap-2">
              <button type="button" className="btn-primary px-3.5 py-2 text-xs" disabled={transitionBusy} onClick={() => void submitPublish()}>
                {transitionBusy ? "发布中…" : "确认发布"}
              </button>
              <button type="button" className="btn-ghost px-3 py-2 text-xs" onClick={() => setPublishTarget(null)}>
                取消
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {/* ------------------------------------------------ 关联我的作品弹窗 */}
      {linkTarget ? (
        <div className="fixed inset-0 z-40 flex items-center justify-center bg-slate-900/40 p-4" role="dialog" aria-modal="true">
          <div className="w-full max-w-md space-y-3 rounded-xl border border-line bg-surface p-4 shadow-xl">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-ink">关联我的作品</h2>
              <button type="button" className="text-xs text-ink-3 hover:text-ink" onClick={() => setLinkTarget(null)}>
                关闭
              </button>
            </div>
            <p className="text-xs text-ink-2">为选题卡「{linkTarget.title_candidates[0] ?? "未命名"}」选择关联的我的作品（可多选）。</p>
            <div className="max-h-52 space-y-1.5 overflow-auto rounded-lg border border-line p-2">
              {myWorks === null ? (
                <span className="text-[11px] text-ink-3">加载我的作品中…</span>
              ) : myWorks.length === 0 ? (
                <span className="text-[11px] text-ink-3">暂无我的作品。</span>
              ) : (
                myWorks.map((work) => (
                  <label key={work.id} className="flex items-center gap-2 text-xs text-ink-2">
                    <input
                      type="checkbox"
                      checked={linkWorkIds.includes(work.id)}
                      onChange={() =>
                        setLinkWorkIds((prev) => (prev.includes(work.id) ? prev.filter((item) => item !== work.id) : [...prev, work.id]))
                      }
                      className="h-3.5 w-3.5 rounded border-line accent-brand"
                    />
                    <span className="truncate">{(work.title || work.platform_work_id || work.id) + " · " + (work.account_nickname ?? "")}</span>
                  </label>
                ))
              )}
            </div>
            <div className="flex items-center gap-2">
              <button type="button" className="btn-primary px-3.5 py-2 text-xs" disabled={transitionBusy} onClick={() => void submitLinkWorks()}>
                {transitionBusy ? "保存中…" : "保存关联"}
              </button>
              <button type="button" className="btn-ghost px-3 py-2 text-xs" onClick={() => setLinkTarget(null)}>
                取消
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
