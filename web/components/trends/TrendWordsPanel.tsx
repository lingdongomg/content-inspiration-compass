"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import clsx from "clsx";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorBlock } from "@/components/ui/AsyncStates";
import {
  ApiError,
  createInspiration,
  createKeywordSubscription,
  deleteKeywordSubscription,
  getHotWords,
  getKeywordsConfig,
  recomputeHotWords,
  updateKeywordSubscription,
  updateTrackKeywords,
  type HotWordItem,
  type HotWordSource,
  type HotWordsResult,
  type KeywordSubscription,
  type KeywordsConfig,
} from "@/lib/api";
import { errorMessage, formatCompact, formatTime } from "@/lib/format";

const SELECT_CLS =
  "rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-50";
const INPUT_CLS =
  "rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs text-ink placeholder:text-ink-3 outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-50";

const SOURCE_LABELS: Record<HotWordSource, string> = {
  hashtag: "话题",
  title: "标题",
  desc: "文案",
  mixed: "混合",
};

function shortDate(value: string | null | undefined): string {
  if (!value) return "—";
  return value.length >= 10 ? value.slice(5, 10) : value;
}

function weekLabel(week: string): string {
  return `${week} 周`;
}

/** 当前周周一（Asia/Shanghai，YYYY-MM-DD）：即使本周尚未生成热词，也允许在周下拉里选中查看空态并发起计算。 */
function shanghaiCurrentMonday(): string {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Shanghai" }).format(new Date()).split("-").map(Number);
  const date = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
  date.setUTCDate(date.getUTCDate() - ((date.getUTCDay() + 6) % 7));
  return `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, "0")}-${String(date.getUTCDate()).padStart(2, "0")}`;
}

function GrowthCell({ item }: { item: HotWordItem }) {
  if (item.is_new) {
    return <span className="chip bg-amber-50 text-amber-800">新词</span>;
  }
  if (item.growth === null) {
    return <span className="text-ink-3">—</span>;
  }
  const pct = item.growth * 100;
  if (item.growth === 0) {
    return <span className="tabular-nums text-ink-2">持平</span>;
  }
  const up = item.growth > 0;
  return (
    <span
      className={clsx("tabular-nums font-medium", up ? "text-rose-600" : "text-emerald-600")}
      title={`环比 =（本周提及 ${item.mentions} − 上周 ${item.prev_mentions}）÷ 上周 ${item.prev_mentions}`}
    >
      {up ? "▲" : "▼"} {Math.abs(pct).toFixed(1)}%
      <span className="ml-1 text-[11px] font-normal text-ink-3">
        {up ? "+" : ""}
        {item.mentions - item.prev_mentions}
      </span>
    </span>
  );
}

function StatCard({ label, value, hint, tone = "default" }: { label: string; value: string; hint?: string; tone?: "default" | "amber" }) {
  return (
    <div className={clsx("rounded-xl border px-3.5 py-3", tone === "amber" ? "border-amber-200 bg-amber-50/60" : "border-line bg-surface")}>
      <div className="text-[11px] text-ink-3">{label}</div>
      <div className="mt-1 truncate text-lg font-semibold text-ink" title={value}>
        {value}
      </div>
      {hint ? <div className="mt-0.5 truncate text-[11px] text-ink-3">{hint}</div> : null}
    </div>
  );
}

export function TrendWordsPanel() {
  const [trackId, setTrackId] = useState("");
  const [week, setWeek] = useState("");
  const [data, setData] = useState<HotWordsResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [recomputing, setRecomputing] = useState(false);
  const [notice, setNotice] = useState<{ text: string; href?: string } | null>(null);
  const [busyWord, setBusyWord] = useState<string | null>(null);
  const [inspired, setInspired] = useState<Record<string, string>>({});
  const [highlightWord, setHighlightWord] = useState("");
  const [kwConfig, setKwConfig] = useState<KeywordsConfig | null>(null);
  const [subInput, setSubInput] = useState("");
  const [editSubId, setEditSubId] = useState<string | null>(null);
  const [editSubWord, setEditSubWord] = useState("");
  const [trackKbInput, setTrackKbInput] = useState("");
  const [kwBusy, setKwBusy] = useState(false);
  const seqRef = useRef(0);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    const word = new URLSearchParams(window.location.search).get("word");
    if (word) setHighlightWord(word);
    return () => {
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    };
  }, []);

  const loadKeywords = useCallback(async () => {
    try {
      setKwConfig(await getKeywordsConfig());
    } catch {
      // 关键词配置读取失败不阻断热词周报展示
    }
  }, []);

  useEffect(() => {
    void loadKeywords();
  }, [loadKeywords]);

  useEffect(() => {
    const seq = ++seqRef.current;
    setLoading(true);
    setError(null);
    getHotWords({ track: trackId || undefined, week: week || undefined })
      .then((result) => {
        if (seq !== seqRef.current) return;
        setData(result);
      })
      .catch((err: unknown) => {
        if (seq !== seqRef.current) return;
        setError(err);
      })
      .finally(() => {
        if (seq === seqRef.current) setLoading(false);
      });
  }, [trackId, week, reloadKey]);

  const items = data?.items ?? [];
  const newCount = useMemo(() => items.filter((item) => item.is_new).length, [items]);
  const fastest = useMemo(
    () =>
      items.reduce<HotWordItem | null>((best, item) => {
        if (item.growth === null) return best;
        if (best === null || (best.growth ?? -Infinity) < item.growth) return item;
        return best;
      }, null),
    [items],
  );
  const topWord = items[0] ?? null;
  const matchedCount = useMemo(() => items.filter((item) => item.matched_keyword).length, [items]);

  const activeTrackId = data?.track_id ?? trackId ?? "";
  const activeKeywords = useMemo(
    () => kwConfig?.tracks.find((track) => track.id === activeTrackId)?.keywords ?? [],
    [kwConfig, activeTrackId],
  );
  const activeKeywordsText = useMemo(() => activeKeywords.join("，"), [activeKeywords]);
  useEffect(() => {
    setTrackKbInput(activeKeywordsText);
  }, [activeKeywordsText]);
  const subscriptions = kwConfig?.subscriptions ?? [];

  const refreshAfterKeywords = useCallback(async () => {
    await loadKeywords();
    setReloadKey((key) => key + 1);
  }, [loadKeywords]);

  const handleSaveTrackKeywords = useCallback(async () => {
    if (!activeTrackId) return;
    const keywords = trackKbInput
      .split(/[,，、\n]/)
      .map((item) => item.trim())
      .filter(Boolean);
    setKwBusy(true);
    setNotice(null);
    try {
      const res = await updateTrackKeywords(activeTrackId, keywords);
      setTrackKbInput(res.keywords.join("，"));
      await refreshAfterKeywords();
      setNotice({
        text: `已保存「${res.track_name}」赛道关键词（${res.keywords.length} 个）：热词高亮即时生效，热榜在下一批快照生效。`,
      });
    } catch (err) {
      setNotice({ text: `保存赛道关键词失败：${errorMessage(err)}` });
    } finally {
      setKwBusy(false);
    }
  }, [activeTrackId, trackKbInput, refreshAfterKeywords]);

  const handleAddSubscription = useCallback(async () => {
    const word = subInput.trim();
    if (!word) return;
    setKwBusy(true);
    setNotice(null);
    try {
      const created = await createKeywordSubscription(word);
      setSubInput("");
      await refreshAfterKeywords();
      setNotice({ text: `已添加订阅词「${created.word}」：热词高亮即时生效，热榜在下一批快照（每 30 分钟）生效。` });
    } catch (err) {
      setNotice({ text: `添加订阅词失败：${errorMessage(err)}` });
    } finally {
      setKwBusy(false);
    }
  }, [subInput, refreshAfterKeywords]);

  const handleDeleteSubscription = useCallback(
    async (sub: KeywordSubscription) => {
      setKwBusy(true);
      setNotice(null);
      try {
        await deleteKeywordSubscription(sub.id);
        if (editSubId === sub.id) setEditSubId(null);
        await refreshAfterKeywords();
        setNotice({ text: `已删除订阅词「${sub.word}」。` });
      } catch (err) {
        setNotice({ text: `删除订阅词失败：${errorMessage(err)}` });
      } finally {
        setKwBusy(false);
      }
    },
    [editSubId, refreshAfterKeywords],
  );

  const handleSaveSubscriptionEdit = useCallback(async () => {
    if (!editSubId) return;
    const word = editSubWord.trim();
    if (!word) return;
    setKwBusy(true);
    setNotice(null);
    try {
      const renamed = await updateKeywordSubscription(editSubId, word);
      setEditSubId(null);
      setEditSubWord("");
      await refreshAfterKeywords();
      setNotice({ text: `已更新订阅词为「${renamed.word}」。` });
    } catch (err) {
      setNotice({ text: `更新订阅词失败：${errorMessage(err)}` });
    } finally {
      setKwBusy(false);
    }
  }, [editSubId, editSubWord, refreshAfterKeywords]);

  const handleRecompute = useCallback(async () => {
    setRecomputing(true);
    setNotice(null);
    try {
      const res = await recomputeHotWords({
        track_id: data?.track_id ?? undefined,
        week: data?.stat_week ?? undefined,
      });
      setNotice({
        text: res.created
          ? `已入队 ${res.stat_week} 周热词计算任务，worker 完成后会自动刷新（也可手动点击「刷新」）。`
          : `${res.stat_week} 周已有计算任务在队列中，稍后刷新即可。`,
      });
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
      timerRef.current = window.setTimeout(() => setReloadKey((key) => key + 1), 4000);
    } catch (err) {
      setNotice({ text: `发起重算失败：${errorMessage(err)}` });
    } finally {
      setRecomputing(false);
    }
  }, [data?.stat_week, data?.track_id]);

  const handleInspire = useCallback(async (item: HotWordItem) => {
    setBusyWord(item.word);
    setNotice(null);
    try {
      const card = await createInspiration({ source_type: "hot_word", source_id: item.word });
      setInspired((prev) => ({ ...prev, [item.word]: card.id }));
      setNotice({
        text: card.created
          ? `「${item.word}」已加入灵感库（来源类型 hot_word，摘录与回链已记录）`
          : `「${item.word}」已在灵感库中，未重复创建`,
        href: `/inspirations?highlight=${card.id}`,
      });
    } catch (err) {
      setNotice({ text: `转灵感失败：${errorMessage(err)}` });
    } finally {
      setBusyWord(null);
    }
  }, []);

  const tracks = data?.tracks ?? [];
  const thisMonday = useMemo(() => shanghaiCurrentMonday(), []);
  const availableWeeks = useMemo(() => {
    const weeks = new Set<string>(data?.available_weeks ?? []);
    if (data?.stat_week) weeks.add(data.stat_week);
    weeks.add(thisMonday);
    return Array.from(weeks).sort().reverse();
  }, [data?.available_weeks, data?.stat_week, thisMonday]);

  const showInitialLoading = loading && !data;
  const activeTrack = trackId || data?.track_id || "";
  const activeWeek = week || data?.stat_week || "";

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-ink">赛道热词周报</h1>
          <p className="mt-1 text-[13px] text-ink-2">
            以周为单位从赛道作品的标题、文案与话题标签中提取热词，计算提及作品数、上周对比、环比增长率与新词标记。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-1 text-xs text-ink-2">
            赛道
            <select
              value={activeTrack}
              onChange={(event) => {
                setTrackId(event.target.value);
                setWeek("");
                setNotice(null);
              }}
              className={clsx(SELECT_CLS, "max-w-44")}
              aria-label="选择赛道"
              disabled={tracks.length === 0}
            >
              {tracks.length === 0 ? <option value="">暂无赛道</option> : null}
              {tracks.map((track) => (
                <option key={track.id} value={track.id}>
                  {track.name}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-1 text-xs text-ink-2">
            周
            <select
              value={activeWeek}
              onChange={(event) => {
                setWeek(event.target.value);
                setNotice(null);
              }}
              className={clsx(SELECT_CLS, "max-w-48")}
              aria-label="选择周"
              disabled={availableWeeks.length === 0}
            >
              {availableWeeks.length === 0 && activeWeek ? <option value={activeWeek}>{weekLabel(activeWeek)}</option> : null}
              {availableWeeks.map((item) => (
                <option key={item} value={item}>
                  {weekLabel(item)}
                  {item === thisMonday ? "（本周）" : ""}
                </option>
              ))}
            </select>
          </label>
          <button type="button" className="btn-ghost px-3 py-1.5 text-xs" onClick={() => setReloadKey((key) => key + 1)} disabled={loading}>
            {loading ? "刷新中…" : "刷新"}
          </button>
          <button type="button" className="btn-primary px-3 py-1.5 text-xs disabled:opacity-60" onClick={() => void handleRecompute()} disabled={recomputing}>
            {recomputing ? "提交中…" : "计算该周热词"}
          </button>
        </div>
      </div>

      {data ? (
        <div className="panel p-4 text-xs leading-6 text-ink-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[13px] font-semibold text-ink">
              {data.track_name ?? "未选择赛道"} · {data.week_start} ~ {shortDate(data.week_end)}
            </span>
            <span className="text-ink-3">
              stat_week（周一）= {data.stat_week} · 生成时间 {formatTime(data.generated_at)} · 命中关键词的热词 {matchedCount} / {data.total}
              {highlightWord ? (
                <button
                  type="button"
                  className="ml-2 text-brand-strong underline underline-offset-2"
                  onClick={() => setHighlightWord("")}
                >
                  已定位「{highlightWord}」· 清除
                </button>
              ) : null}
            </span>
          </div>
          <p className="mt-1 text-ink-3">
            口径：jieba 分词 + 词级 2–4 元组 + 停用词/白名单；提及 = 本周包含该词的作品数（同作品只计 1 次）；环比 =（本周 − 上周）÷ 上周，上周为 0 记为新词且环比为空；
            话题完整词提及 ≥1 即可入榜，普通词需 ≥2；仅统计归入赛道且未弃用账号的作品（按发布时间归周）。
          </p>
        </div>
      ) : null}

      <div className="panel p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-ink">关键词与订阅词（命中高亮）</h2>
            <p className="mt-0.5 text-[11px] leading-5 text-ink-3">
              订阅词优先于赛道关键词；同类型取最长匹配；匹配时忽略大小写、全半角与常见简繁差异。热词高亮在查询时匹配（改后即时生效），热榜条目在下一批快照写入时匹配。
            </p>
          </div>
          <span className="text-[11px] text-ink-3">
            当前赛道关键词 {activeKeywords.length} 个 · 订阅词 {subscriptions.length} 个
          </span>
        </div>
        <div className="mt-3 grid gap-4 lg:grid-cols-2">
          <div>
            <div className="text-xs font-medium text-ink">
              当前赛道关键词{data?.track_name ? `（${data.track_name}）` : ""}
            </div>
            <p className="mt-0.5 text-[11px] text-ink-3">多个关键词用逗号分隔（最多 50 个）；只对当前赛道的热词生效，热榜匹配使用所有启用赛道的关键词。</p>
            <div className="mt-2 flex gap-2">
              <input
                value={trackKbInput}
                onChange={(event) => setTrackKbInput(event.target.value)}
                placeholder="如：家装，装修，全屋定制"
                className={clsx(INPUT_CLS, "min-w-0 flex-1")}
                disabled={!activeTrackId || kwBusy}
              />
              <button
                type="button"
                className="btn-primary shrink-0 px-3 py-1.5 text-xs disabled:opacity-60"
                disabled={!activeTrackId || kwBusy}
                onClick={() => void handleSaveTrackKeywords()}
              >
                保存关键词
              </button>
            </div>
            {activeKeywords.length > 0 ? (
              <div className="mt-2 flex flex-wrap gap-1">
                {activeKeywords.map((keyword) => (
                  <span key={keyword} className="chip bg-slate-100 text-slate-700">
                    {keyword}
                  </span>
                ))}
              </div>
            ) : (
              <p className="mt-2 text-[11px] text-ink-3">尚未设置赛道关键词。</p>
            )}
          </div>
          <div>
            <div className="text-xs font-medium text-ink">订阅词（跨赛道生效，优先于赛道关键词）</div>
            <div className="mt-2 flex gap-2">
              <input
                value={subInput}
                onChange={(event) => setSubInput(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    void handleAddSubscription();
                  }
                }}
                placeholder="输入订阅词，如：小户型改造"
                className={clsx(INPUT_CLS, "min-w-0 flex-1")}
                disabled={kwBusy}
              />
              <button
                type="button"
                className="btn-primary shrink-0 px-3 py-1.5 text-xs disabled:opacity-60"
                disabled={kwBusy || !subInput.trim()}
                onClick={() => void handleAddSubscription()}
              >
                添加订阅词
              </button>
            </div>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {subscriptions.length === 0 ? (
                <span className="text-[11px] text-ink-3">还没有订阅词；添加后下一批热榜快照与热词高亮会命中它们。</span>
              ) : (
                subscriptions.map((sub) =>
                  editSubId === sub.id ? (
                    <span key={sub.id} className="inline-flex items-center gap-1 rounded-full border border-brand/40 bg-brand-soft/50 px-1.5 py-0.5 text-xs">
                      <input
                        value={editSubWord}
                        onChange={(event) => setEditSubWord(event.target.value)}
                        onKeyDown={(event) => {
                          if (event.key === "Enter") {
                            event.preventDefault();
                            void handleSaveSubscriptionEdit();
                          }
                          if (event.key === "Escape") setEditSubId(null);
                        }}
                        className="w-28 rounded border border-line bg-surface px-1.5 py-0.5 text-xs text-ink outline-none focus:border-brand"
                        autoFocus
                      />
                      <button type="button" className="text-[11px] font-medium text-brand-strong" onClick={() => void handleSaveSubscriptionEdit()} disabled={kwBusy}>
                        保存
                      </button>
                      <button type="button" className="text-[11px] text-ink-3" onClick={() => setEditSubId(null)}>
                        取消
                      </button>
                    </span>
                  ) : (
                    <span key={sub.id} className="inline-flex items-center gap-1 rounded-full border border-line bg-surface px-2 py-0.5 text-xs text-ink">
                      <span className="font-medium">{sub.word}</span>
                      <button
                        type="button"
                        title="编辑订阅词"
                        aria-label={`编辑订阅词 ${sub.word}`}
                        onClick={() => {
                          setEditSubId(sub.id);
                          setEditSubWord(sub.word);
                        }}
                        className="text-ink-3 hover:text-brand-strong"
                      >
                        ✎
                      </button>
                      <button
                        type="button"
                        title="删除订阅词"
                        aria-label={`删除订阅词 ${sub.word}`}
                        onClick={() => void handleDeleteSubscription(sub)}
                        className="text-ink-3 hover:text-rose-600"
                      >
                        ×
                      </button>
                    </span>
                  ),
                )
              )}
            </div>
          </div>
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
        <div className="space-y-3">
          <div className="grid gap-3 sm:grid-cols-4">
            {Array.from({ length: 4 }).map((_, index) => (
              <div key={index} className="skeleton h-20 w-full" />
            ))}
          </div>
          <div className="skeleton h-64 w-full" />
        </div>
      ) : null}

      {data && data.total > 0 ? (
        <>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard label="本周热词" value={`${data.total} 个`} hint={`赛道：${data.track_name ?? "—"}`} />
            <StatCard label="新词" value={`${newCount} 个`} hint="上周未出现、本周首次入榜" tone="amber" />
            <StatCard
              label="增长最快"
              value={fastest ? `「${fastest.word}」+${((fastest.growth ?? 0) * 100).toFixed(1)}%` : "—"}
              hint={fastest ? `提及 ${fastest.prev_mentions} → ${fastest.mentions}` : "暂无带环比的词"}
            />
            <StatCard
              label="提及最多"
              value={topWord ? `「${topWord.word}」` : "—"}
              hint={topWord ? `本周 ${topWord.mentions} 条作品提及` : undefined}
            />
          </div>

          <div className="panel p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-ink">Top 热词</h2>
              <span className="text-[11px] text-ink-3">按本周提及作品数降序；点击词条可在下表中定位</span>
            </div>
            <div className="mt-3 flex flex-wrap gap-1.5">
              {items.slice(0, 12).map((item) => (
                <button
                  key={item.word}
                  type="button"
                  onClick={() => setHighlightWord(item.word)}
                  className={clsx(
                    "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition-colors",
                    highlightWord === item.word
                      ? "border-brand bg-brand text-white"
                      : item.matched_keyword
                        ? "border-amber-300 bg-amber-50 text-amber-900 hover:bg-amber-100"
                        : "border-line bg-surface text-ink-2 hover:border-brand/50 hover:bg-brand-soft/40",
                  )}
                  title={`${item.word}：本周 ${item.mentions} 条 · 上周 ${item.prev_mentions} 条`}
                >
                  <span className={clsx("text-[10px] font-semibold", highlightWord === item.word ? "text-white/80" : "text-ink-3")}>
                    #{item.rank}
                  </span>
                  <span className="font-medium text-ink">{item.word}</span>
                  <span className={clsx("text-[11px]", highlightWord === item.word ? "text-white/85" : "text-ink-3")}>{item.mentions}</span>
                  {item.matched_keyword ? (
                    <span
                      title={`命中关键词「${item.matched_keyword}」`}
                      className={clsx("rounded px-1 text-[10px] font-medium", highlightWord === item.word ? "bg-white/20 text-white" : "bg-amber-200/80 text-amber-900")}
                    >
                      命中
                    </span>
                  ) : null}
                  {item.is_new ? (
                    <span className={clsx("rounded px-1 text-[10px]", highlightWord === item.word ? "bg-white/20 text-white" : "bg-amber-100 text-amber-800")}>
                      新
                    </span>
                  ) : item.growth !== null && item.growth !== 0 ? (
                    <span
                      className={clsx(
                        "text-[10px] font-medium",
                        highlightWord === item.word ? "text-white/90" : item.growth > 0 ? "text-rose-600" : "text-emerald-600",
                      )}
                    >
                      {item.growth > 0 ? "▲" : "▼"}
                      {Math.abs(item.growth * 100).toFixed(0)}%
                    </span>
                  ) : null}
                </button>
              ))}
            </div>
          </div>

          <div className="overflow-x-auto rounded-xl border border-line bg-surface">
            <table className="w-full min-w-[1080px] text-left text-[13px]">
              <thead className="bg-surface-2/60 text-xs text-ink-2">
                <tr>
                  <th className="w-12 px-3 py-2 font-medium">#</th>
                  <th className="px-3 py-2 font-medium">热词</th>
                  <th className="px-3 py-2 text-right font-medium">提及作品</th>
                  <th className="px-3 py-2 text-right font-medium">上周</th>
                  <th className="px-3 py-2 font-medium">环比</th>
                  <th className="px-3 py-2 font-medium">来源</th>
                  <th className="px-3 py-2 font-medium">示例作品</th>
                  <th className="px-3 py-2 font-medium">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {items.map((item) => {
                  const isHighlight = highlightWord === item.word;
                  const inspiredId = inspired[item.word];
                  return (
                    <tr
                      key={item.word}
                      className={clsx(
                        "align-top transition-colors",
                        isHighlight ? "bg-brand-soft/40" : item.matched_keyword ? "bg-amber-50/60 hover:bg-amber-50" : "hover:bg-surface-2/40",
                      )}
                    >
                      <td className="px-3 py-2.5 tabular-nums">
                        <span
                          className={clsx(
                            "inline-flex h-6 min-w-6 items-center justify-center rounded-md px-1.5 text-xs font-semibold",
                            item.rank <= 3 ? "bg-amber-100 text-amber-800" : "bg-slate-100 text-slate-600",
                          )}
                        >
                          {item.rank}
                        </span>
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className={clsx("font-semibold", isHighlight ? "text-brand-strong" : "text-ink")}>{item.word}</span>
                          {item.matched_keyword ? (
                            <span
                              className="chip bg-amber-100 text-amber-900 ring-1 ring-inset ring-amber-300"
                              title={`命中关键词「${item.matched_keyword}」`}
                            >
                              命中 · {item.matched_keyword}
                            </span>
                          ) : null}
                          {item.is_new ? <span className="chip bg-amber-50 text-amber-800">新词</span> : null}
                          {isHighlight ? <span className="chip bg-brand text-white">已定位</span> : null}
                        </div>
                      </td>
                      <td className="px-3 py-2.5 text-right font-semibold tabular-nums text-ink">{formatCompact(item.mentions)}</td>
                      <td className="px-3 py-2.5 text-right tabular-nums text-ink-2">{item.is_new ? "0" : formatCompact(item.prev_mentions)}</td>
                      <td className="px-3 py-2.5">
                        <GrowthCell item={item} />
                      </td>
                      <td className="px-3 py-2.5">
                        <span
                          className={clsx(
                            "chip",
                            item.source === "hashtag" ? "bg-brand-soft text-brand-strong" : item.source === "mixed" ? "bg-violet-50 text-violet-700" : "bg-slate-100 text-slate-700",
                          )}
                        >
                          {SOURCE_LABELS[item.source] ?? item.source}
                        </span>
                      </td>
                      <td className="max-w-72 px-3 py-2.5">
                        {item.sample_works.length === 0 ? (
                          <span className="text-ink-3">—</span>
                        ) : (
                          <div className="space-y-1">
                            {item.sample_works.slice(0, 3).map((work) => (
                              <Link
                                key={work.id}
                                href={`/works/${work.id}`}
                                className="block truncate text-xs text-brand-strong hover:underline"
                                title={`${work.title ?? "（无标题）"} · ${work.author_nickname ?? "未知作者"} · 互动量 E ${work.engagement ?? "—"}`}
                              >
                                {work.title || "（无标题）"}
                                <span className="ml-1 text-[11px] text-ink-3">E {formatCompact(work.engagement)}</span>
                              </Link>
                            ))}
                            {item.sample_works.length > 3 ? (
                              <span className="block text-[11px] text-ink-3">另有 {item.sample_works.length - 3} 条示例作品</span>
                            ) : null}
                          </div>
                        )}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2.5">
                        <div className="flex items-center gap-1.5">
                          {inspiredId ? (
                            <>
                              <span className="chip bg-emerald-50 text-emerald-700">已入灵感</span>
                              <Link href={`/inspirations?highlight=${inspiredId}`} className="text-xs text-brand-strong hover:underline">
                                查看
                              </Link>
                            </>
                          ) : (
                            <button
                              type="button"
                              className="btn-primary px-2.5 py-1 text-xs disabled:opacity-60"
                              disabled={busyWord === item.word}
                              onClick={() => void handleInspire(item)}
                              title="将该热词写入灵感库（source_type=hot_word）"
                            >
                              {busyWord === item.word ? "处理中…" : "＋ 灵感"}
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <p className="text-right text-[11px] text-ink-3">
            停用词/白名单可在 app/trends/stopwords_zh.txt、whitelist_zh.txt 或 app_settings（hot_words.stopwords / hot_words.whitelist）调整，修改后对目标周重新计算即生效。
          </p>
        </>
      ) : null}

      {data && data.total === 0 && !showInitialLoading ? (
        data.tracks.length === 0 ? (
          <EmptyState
            icon="trends"
            title="还没有赛道数据"
            description="热词按赛道聚合：需要先在 tracks 创建赛道，并把对标账号归入对应赛道（账号的 track_id），然后才能计算周报。"
            action={
              <Link href="/accounts" className="btn-primary px-3.5 py-2 text-sm">
                前往账号池
              </Link>
            }
          />
        ) : (
          <EmptyState
            icon="trends"
            title={`${data.stat_week} 这一周暂无热词`}
            description={
              week
                ? "该周可能尚未计算，或赛道下没有符合条件的作品（需有发布时间；普通词需至少 2 条作品提及，话题完整词需至少 1 条）。可以点击下方按钮在后台计算该周热词。"
                : "当前周还没有生成热词，或本周暂无符合条件的热词。可以先点击「计算该周热词」生成；若已有历史数据，可在上方「周」下拉切换查看。"
            }
            action={
              <button type="button" className="btn-primary px-3.5 py-2 text-sm" disabled={recomputing} onClick={() => void handleRecompute()}>
                {recomputing ? "提交中…" : `计算 ${data.stat_week} 周热词`}
              </button>
            }
          />
        )
      ) : null}
    </div>
  );
}
