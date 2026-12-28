"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import clsx from "clsx";
import { ErrorBlock } from "@/components/ui/AsyncStates";
import { EmptyState } from "@/components/ui/EmptyState";
import {
  ApiError,
  backfillHotBoards,
  createInspiration,
  getHotBoardItems,
  getHotBoards,
  type HotBoardItems,
  type HotBoardOverview,
} from "@/lib/api";
import { errorMessage, formatCompact, formatCount, formatDateTime, formatTime } from "@/lib/format";

function shanghaiToday(): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Shanghai" }).format(new Date());
}

function slotClock(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleTimeString("zh-CN", { timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit", hour12: false });
}

export function HotBoardPanel() {
  const [boardType, setBoardType] = useState("trending");
  const [date, setDate] = useState(shanghaiToday());
  const [overview, setOverview] = useState<HotBoardOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [selectedSlot, setSelectedSlot] = useState<string | null>(null);
  const [items, setItems] = useState<HotBoardItems | null>(null);
  const [itemsLoading, setItemsLoading] = useState(false);
  const [itemsError, setItemsError] = useState<unknown>(null);
  const [notice, setNotice] = useState<{ text: string; href?: string } | null>(null);
  const [backfilling, setBackfilling] = useState(false);
  const [inspired, setInspired] = useState<Record<number, string>>({});
  const [busyInspId, setBusyInspId] = useState<number | null>(null);
  const overviewSeq = useRef(0);
  const itemsSeq = useRef(0);
  const deepLinkSlot = useRef<string | null>(null);
  const today = useMemo(() => shanghaiToday(), []);

  // 深链回跳（来自 hot_item 灵感卡的 source_url：/trends?tab=hot&date=YYYY-MM-DD&slot=ISO）
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const urlDate = params.get("date");
    const urlSlot = params.get("slot");
    if (urlDate && /^\d{4}-\d{2}-\d{2}$/.test(urlDate)) setDate(urlDate);
    if (urlSlot) deepLinkSlot.current = urlSlot;
  }, []);

  useEffect(() => {
    const seq = ++overviewSeq.current;
    setLoading(true);
    setError(null);
    getHotBoards({ board_type: boardType, date })
      .then((data) => {
        if (seq !== overviewSeq.current) return;
        setOverview(data);
        setSelectedSlot((current) => {
          // 优先深链指定的槽位 / 保持当前已选批次（切换日期时若不在当日则重新计算）
          const preferred = deepLinkSlot.current;
          if (preferred) {
            deepLinkSlot.current = null;
            if (data.slots.some((slot) => slot.snapshot_at === preferred && slot.filled)) return preferred;
          }
          if (current && data.slots.some((slot) => slot.snapshot_at === current && slot.filled)) return current;
          // 默认选中当日最近一个已采批次；没有则回退到全库最近快照（跨日时给用户一个入口）
          const filled = data.slots.filter((slot) => slot.filled);
          if (filled.length) return filled[filled.length - 1].snapshot_at;
          return data.latest_snapshot_at;
        });
      })
      .catch((err: unknown) => {
        if (seq !== overviewSeq.current) return;
        setError(err);
      })
      .finally(() => {
        if (seq === overviewSeq.current) setLoading(false);
      });
  }, [boardType, date, reloadKey]);

  useEffect(() => {
    if (!selectedSlot) {
      setItems(null);
      setItemsError(null);
      return;
    }
    const seq = ++itemsSeq.current;
    setItemsLoading(true);
    setItemsError(null);
    getHotBoardItems({ board_type: boardType, snapshot_at: selectedSlot })
      .then((data) => {
        if (seq !== itemsSeq.current) return;
        setItems(data);
      })
      .catch((err: unknown) => {
        if (seq !== itemsSeq.current) return;
        setItems(null);
        setItemsError(err);
      })
      .finally(() => {
        if (seq === itemsSeq.current) setItemsLoading(false);
      });
  }, [boardType, selectedSlot]);

  const handleBackfill = useCallback(async () => {
    setBackfilling(true);
    setNotice(null);
    try {
      const res = await backfillHotBoards({ board_type: boardType, date });
      setNotice({
        text: res.created
          ? "已入队补采任务：后台会为当日缺采槽位逐个补采（补采数据为补采时刻的当前榜单），完成后刷新即可看到新批次。"
          : "当日已有补采任务在队列中，完成后刷新即可。",
      });
    } catch (err) {
      setNotice({ text: `发起补采失败：${errorMessage(err)}` });
    } finally {
      setBackfilling(false);
    }
  }, [boardType, date]);

  const handleHotItemInspiration = useCallback(async (item: HotBoardItems["items"][number]) => {
    setBusyInspId(item.id);
    setNotice(null);
    try {
      const card = await createInspiration({ source_type: "hot_item", source_id: String(item.id) });
      setInspired((prev) => ({ ...prev, [item.id]: card.id }));
      setNotice({
        text: card.created
          ? `已将热榜条目「${item.title}」写入灵感库（source_type=hot_item，摘录为标题）`
          : "该热榜条目已在灵感库中，未重复创建",
        href: `/inspirations?highlight=${card.id}`,
      });
    } catch (err) {
      setNotice({ text: `转灵感失败：${errorMessage(err)}` });
    } finally {
      setBusyInspId(null);
    }
  }, []);

  const missingInDay = overview ? overview.expected_slots - overview.filled_slots : 0;
  const selectedInDay = overview?.slots.find((slot) => slot.snapshot_at === selectedSlot) ?? null;
  const selectedCrossDay = Boolean(selectedSlot && overview && !selectedInDay);

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-ink">榜单 · 平台热榜</h1>
          <p className="mt-1 text-[13px] text-ink-2">
            每 30 分钟一个快照批次，保留最近热榜的完整历史；缺采槽位明示，并可发起补采；标题命中订阅词/赛道关键词的批次与条目会高亮标记。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-1 text-xs text-ink-2">
            榜单
            <select
              value={boardType}
              onChange={(event) => {
                setBoardType(event.target.value);
                setSelectedSlot(null);
              }}
              className="rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
            >
              {(overview?.board_types ?? [{ value: "trending", label: "抖音热榜" }]).map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-1 text-xs text-ink-2">
            日期
            <input
              type="date"
              value={date}
              max={today}
              onChange={(event) => {
                if (event.target.value) {
                  setDate(event.target.value);
                  setSelectedSlot(null);
                }
              }}
              className="rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
            />
          </label>
          <button type="button" className="btn-ghost px-3 py-1.5 text-xs" onClick={() => setReloadKey((key) => key + 1)} disabled={loading}>
            {loading ? "刷新中…" : "刷新"}
          </button>
          <button
            type="button"
            className="btn-primary px-3 py-1.5 text-xs disabled:opacity-60"
            onClick={() => void handleBackfill()}
            disabled={backfilling}
            title="为当日缺采槽位入队补采任务"
          >
            {backfilling ? "提交中…" : "补采缺失批次"}
          </button>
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

      {loading && !overview ? (
        <div className="space-y-3">
          <div className="grid gap-3 sm:grid-cols-4">
            {Array.from({ length: 4 }).map((_, index) => (
              <div key={index} className="skeleton h-20 w-full" />
            ))}
          </div>
          <div className="skeleton h-28 w-full" />
        </div>
      ) : null}

      {overview ? (
        <>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
            <div className="panel px-3.5 py-3">
              <div className="text-[11px] text-ink-3">当日应采槽位（每 {overview.interval_minutes} 分钟一批）</div>
              <div className="mt-1 text-lg font-semibold text-ink">{overview.expected_slots}</div>
              <div className="mt-0.5 text-[11px] text-ink-3">
                {overview.date} · {overview.timezone}
                {overview.date === today ? "（今天截至当前槽位）" : ""}
              </div>
            </div>
            <div className="panel px-3.5 py-3">
              <div className="text-[11px] text-ink-3">已采批次</div>
              <div className="mt-1 text-lg font-semibold text-emerald-700">{overview.filled_slots}</div>
              <div className="mt-0.5 text-[11px] text-ink-3">
                覆盖 {overview.expected_slots ? Math.round((overview.filled_slots / overview.expected_slots) * 100) : 0}%
              </div>
            </div>
            <div className={clsx("rounded-xl border px-3.5 py-3", missingInDay > 0 ? "border-amber-200 bg-amber-50/60" : "border-line bg-surface")}>
              <div className="text-[11px] text-ink-3">缺采批次</div>
              <div className={clsx("mt-1 text-lg font-semibold", missingInDay > 0 ? "text-amber-800" : "text-ink")}>{missingInDay}</div>
              <div className="mt-0.5 text-[11px] text-ink-3">{missingInDay > 0 ? "可点击「补采缺失批次」补齐" : "当日槽位已齐全"}</div>
            </div>
            <div className="panel px-3.5 py-3">
              <div className="text-[11px] text-ink-3">最近快照时间</div>
              <div className="mt-1 text-[15px] font-semibold text-ink">{formatDateTime(overview.latest_snapshot_at)}</div>
              <div className="mt-0.5 text-[11px] text-ink-3">系统内最早可追溯到的最热榜批次</div>
            </div>
            <div className={clsx("rounded-xl border px-3.5 py-3", overview.matched_count > 0 ? "border-amber-200 bg-amber-50/70" : "border-line bg-surface")}>
              <div className="text-[11px] text-ink-3">关键词命中条目</div>
              <div className={clsx("mt-1 text-lg font-semibold", overview.matched_count > 0 ? "text-amber-800" : "text-ink")}>{overview.matched_count}</div>
              <div className="mt-0.5 text-[11px] text-ink-3">标题命中订阅词 / 赛道关键词（当日已采批次）</div>
            </div>
          </div>

          <div className="panel p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-ink">批次槽位（{overview.date}）</h2>
              <span className="text-[11px] text-ink-3">
                绿色 = 已采（数字为条数）；琥珀色 = 该批次含关键词命中（右上角圆点，悬停可见命中数）；虚线 = 缺采。点击已采槽位查看该批次完整榜单。
              </span>
            </div>
            {overview.slots.length === 0 ? (
              <p className="mt-3 text-xs text-ink-3">当日暂无到期槽位或暂无数据。</p>
            ) : (
              <div className="mt-3 grid grid-cols-6 gap-1.5 sm:grid-cols-8 xl:grid-cols-12">
                {overview.slots.map((slot) => {
                  const active = slot.snapshot_at === selectedSlot;
                  return (
                    <button
                      key={slot.snapshot_at}
                      type="button"
                      disabled={!slot.filled}
                      onClick={() => setSelectedSlot(slot.snapshot_at)}
                      title={
                        slot.filled
                          ? `${slotClock(slot.snapshot_at)} 已采 ${slot.count} 条${slot.matched > 0 ? ` · 命中关键词 ${slot.matched} 条` : ""}`
                          : `${slotClock(slot.snapshot_at)} 缺采（未采集）`
                      }
                      className={clsx(
                        "relative flex flex-col items-center rounded-lg border px-1 py-1.5 text-[11px] transition-colors",
                        slot.filled
                          ? active
                            ? "border-brand bg-brand text-white"
                            : slot.matched > 0
                              ? "border-amber-300 bg-amber-50 text-amber-900 hover:border-amber-400"
                              : "border-emerald-200 bg-emerald-50 text-emerald-800 hover:border-emerald-400"
                          : "cursor-not-allowed border-dashed border-slate-300 bg-surface-2/50 text-slate-400",
                      )}
                    >
                      {slot.filled && slot.matched > 0 ? (
                        <span
                          className={clsx(
                            "absolute right-1 top-1 h-1.5 w-1.5 rounded-full",
                            active ? "bg-amber-300" : "bg-amber-500",
                          )}
                          aria-hidden="true"
                        />
                      ) : null}
                      <span className="font-medium tabular-nums">{slotClock(slot.snapshot_at)}</span>
                      <span
                        className={clsx(
                          "text-[10px]",
                          active ? "text-white/85" : slot.filled ? (slot.matched > 0 ? "text-amber-800" : "text-emerald-700") : "text-slate-400",
                        )}
                      >
                        {slot.filled ? `${slot.count} 条` : "缺采"}
                      </span>
                      {slot.filled && slot.matched > 0 ? (
                        <span className={clsx("text-[10px] font-medium", active ? "text-white" : "text-amber-800")}>命中 {slot.matched}</span>
                      ) : null}
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          <div className="panel p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-ink">
                  批次条目
                  {selectedSlot ? (
                    <span className="ml-2 font-normal text-ink-2">
                      {slotClock(selectedSlot)} 槽位 · {new Date(selectedSlot).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false })}
                      {selectedCrossDay ? "（跨日最近批次）" : ""}
                    </span>
                  ) : null}
                </h2>
                <p className="mt-0.5 text-[11px] text-ink-3">
                  Rank 为快照内名次（上游未给名次或名次重复时按返回顺序 1..N 编号）；热度缺失显示「—」。
                </p>
              </div>
              {selectedInDay && !selectedInDay.filled ? (
                <span className="chip bg-amber-50 text-amber-800">该槽位缺采</span>
              ) : null}
            </div>

            {itemsError ? (
              <ErrorBlock className="mt-3" title="加载批次条目失败" message={errorMessage(itemsError)} />
            ) : itemsLoading ? (
              <div className="mt-3 space-y-2">
                {Array.from({ length: 6 }).map((_, index) => (
                  <div key={index} className="skeleton h-8 w-full" />
                ))}
              </div>
            ) : !selectedSlot ? (
              <EmptyState
                className="mt-3"
                icon="trends"
                title={`${overview.date} 暂无热榜批次`}
                description="当日还没有已采槽位。可以点击「补采缺失批次」入队补采任务，或等待下一轮定时快照（每 30 分钟）。"
              />
            ) : !items ? (
              <p className="mt-3 text-xs text-ink-3">该批次暂无条目。</p>
            ) : (
              <div className="mt-3 overflow-x-auto rounded-lg border border-line">
                <table className="w-full min-w-[720px] text-left text-[13px]">
                  <thead className="bg-surface-2/60 text-xs text-ink-2">
                    <tr>
                      <th className="w-16 px-3 py-2 font-medium">Rank</th>
                      <th className="px-3 py-2 font-medium">标题</th>
                      <th className="px-3 py-2 text-right font-medium">热度</th>
                      <th className="px-3 py-2 text-right font-medium">内容数</th>
                      <th className="px-3 py-2 font-medium">分类</th>
                      <th className="px-3 py-2 font-medium">命中词</th>
                      <th className="px-3 py-2 font-medium">操作</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line">
                    {items.items.map((item) => (
                      <tr
                        key={item.id}
                        className={clsx("align-middle", item.matched_keyword ? "bg-amber-50/70 hover:bg-amber-50" : "hover:bg-surface-2/40")}
                      >
                        <td className="px-3 py-2 tabular-nums">
                          <span
                            className={clsx(
                              "inline-flex h-6 min-w-6 items-center justify-center rounded-md px-1.5 text-xs font-semibold",
                              item.rank <= 3 ? "bg-rose-50 text-rose-700" : "bg-slate-100 text-slate-600",
                            )}
                          >
                            {item.rank}
                          </span>
                        </td>
                        <td className="px-3 py-2">
                          {item.item_url ? (
                            <a
                              href={item.item_url}
                              target="_blank"
                              rel="noreferrer"
                              className="font-medium text-ink hover:text-brand-strong hover:underline"
                            >
                              {item.title} <span className="text-xs text-ink-3">↗</span>
                            </a>
                          ) : (
                            <span className="font-medium text-ink">{item.title}</span>
                          )}
                        </td>
                        <td className="px-3 py-2 text-right tabular-nums text-ink-2">
                          {item.heat === null ? "—" : formatCompact(item.heat)}
                          {item.heat !== null && item.heat >= 10_000 ? (
                            <span className="ml-1 text-[10px] text-ink-3" title={`精确值 ${formatCount(item.heat)}`}>
                              ({formatCount(item.heat)})
                            </span>
                          ) : null}
                        </td>
                        <td className="px-3 py-2 text-right tabular-nums text-ink-2">
                          {item.content_count === null ? "—" : formatCount(item.content_count)}
                        </td>
                        <td className="px-3 py-2 text-ink-2">{item.category ?? "—"}</td>
                        <td className="px-3 py-2">
                          {item.matched_keyword ? (
                            <span
                              className="chip bg-amber-100 text-amber-900 ring-1 ring-inset ring-amber-300"
                              title={`命中关键词「${item.matched_keyword}」`}
                            >
                              命中 · {item.matched_keyword}
                            </span>
                          ) : (
                            <span className="text-ink-3">—</span>
                          )}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2">
                          {inspired[item.id] ? (
                            <span className="inline-flex items-center gap-1.5">
                              <span className="chip bg-emerald-50 text-emerald-700">已入灵感</span>
                              <Link href={`/inspirations?highlight=${inspired[item.id]}`} className="text-xs text-brand-strong hover:underline">
                                查看
                              </Link>
                            </span>
                          ) : (
                            <button
                              type="button"
                              className="btn-primary px-2.5 py-1 text-xs disabled:opacity-60"
                              disabled={busyInspId === item.id}
                              onClick={() => void handleHotItemInspiration(item)}
                              title="将该热榜条目写入灵感库（source_type=hot_item）"
                            >
                              {busyInspId === item.id ? "处理中…" : "＋ 灵感"}
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      ) : null}

      <div className="panel p-4">
        <h2 className="text-sm font-semibold text-ink">相关榜单入口</h2>
        <p className="mt-1 text-xs leading-6 text-ink-2">
          起飞榜 / 低粉爆款榜 / 高互动榜 / 神评榜见上方「自建榜」Tab；赛道热词周报（含关键词命中高亮）见「赛道热词」Tab；
          本页提供平台热榜 30 分钟槽位快照、缺采标注、补采与命中高亮。
        </p>
      </div>
    </div>
  );
}
