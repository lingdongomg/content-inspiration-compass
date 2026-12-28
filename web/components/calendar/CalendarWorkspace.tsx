"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import clsx from "clsx";
import { ErrorBlock, LoadingBlock } from "@/components/ui/AsyncStates";
import {
  getTopicCalendar,
  updateTopic,
  type TopicCalendarDay,
  type TopicCalendarItem,
  type TopicCalendarResult,
  type TopicStatus,
} from "@/lib/api";
import { errorMessage, formatDateTime } from "@/lib/format";

const STATUS_DOT: Record<TopicStatus, string> = {
  backlog: "bg-slate-400",
  planned: "bg-sky-500",
  scripting: "bg-violet-500",
  published: "bg-emerald-500",
  reviewed: "bg-teal-500",
  dropped: "bg-rose-400",
};
const STATUS_CHIP: Record<TopicStatus, string> = {
  backlog: "bg-slate-50 text-slate-700 border-slate-200",
  planned: "bg-sky-50 text-sky-700 border-sky-200",
  scripting: "bg-violet-50 text-violet-700 border-violet-200",
  published: "bg-emerald-50 text-emerald-700 border-emerald-200",
  reviewed: "bg-teal-50 text-teal-700 border-teal-200",
  dropped: "bg-rose-50 text-rose-700 border-rose-200",
};
const WEEKDAY_HEADERS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];

type CalendarMode = "month" | "week";

function pad(value: number): string {
  return String(value).padStart(2, "0");
}

function toIso(day: Date): string {
  return `${day.getFullYear()}-${pad(day.getMonth() + 1)}-${pad(day.getDate())}`;
}

function fromIso(raw: string): Date {
  const [y, m, d] = raw.split("-").map(Number);
  return new Date(y, (m || 1) - 1, d || 1);
}

function addDays(day: Date, offset: number): Date {
  const copy = new Date(day.getFullYear(), day.getMonth(), day.getDate());
  copy.setDate(copy.getDate() + offset);
  return copy;
}

function startOfWeek(day: Date): Date {
  const offset = (day.getDay() + 6) % 7;
  return addDays(day, -offset);
}

function todayDate(): Date {
  const now = new Date();
  return new Date(now.getFullYear(), now.getMonth(), now.getDate());
}

function computeGrid(mode: CalendarMode, cursor: Date): { fetchStart: string; fetchEnd: string; cells: Date[]; title: string } {
  if (mode === "month") {
    const monthStart = new Date(cursor.getFullYear(), cursor.getMonth(), 1);
    const monthEnd = new Date(cursor.getFullYear(), cursor.getMonth() + 1, 0);
    const gridStart = startOfWeek(monthStart);
    const gridEnd = addDays(startOfWeek(monthEnd), 6);
    const cells: Date[] = [];
    for (let d = gridStart; d <= gridEnd; d = addDays(d, 1)) cells.push(d);
    return {
      fetchStart: toIso(monthStart),
      fetchEnd: toIso(monthEnd),
      cells,
      title: `${cursor.getFullYear()} 年 ${cursor.getMonth() + 1} 月`,
    };
  }
  const weekStart = startOfWeek(cursor);
  const weekEnd = addDays(weekStart, 6);
  const cells: Date[] = [];
  for (let i = 0; i < 7; i += 1) cells.push(addDays(weekStart, i));
  return {
    fetchStart: toIso(weekStart),
    fetchEnd: toIso(weekEnd),
    cells,
    title: `${toIso(weekStart)} ~ ${toIso(weekEnd)}`,
  };
}

export function CalendarWorkspace() {
  const [mode, setMode] = useState<CalendarMode>("month");
  const [cursor, setCursor] = useState<string>(() => toIso(todayDate()));
  const [data, setData] = useState<TopicCalendarResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [reloadTick, setReloadTick] = useState(0);
  const [selected, setSelected] = useState<TopicCalendarItem | null>(null);
  const [draftDate, setDraftDate] = useState("");
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<{ text: string; tone: "ok" | "error" } | null>(null);

  const cursorDate = useMemo(() => fromIso(cursor), [cursor]);
  const grid = useMemo(() => computeGrid(mode, cursorDate), [mode, cursorDate]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    getTopicCalendar(grid.fetchStart, grid.fetchEnd)
      .then((result) => {
        if (!cancelled) setData(result);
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
  }, [grid.fetchStart, grid.fetchEnd, reloadTick]);

  const dayMap = useMemo(() => {
    const map = new Map<string, TopicCalendarDay>();
    for (const day of data?.days ?? []) map.set(day.date, day);
    return map;
  }, [data]);

  const todayIso = toIso(todayDate());

  const shift = useCallback(
    (direction: -1 | 1) => {
      const base = fromIso(cursor);
      if (mode === "month") {
        setCursor(toIso(new Date(base.getFullYear(), base.getMonth() + direction, 1)));
      } else {
        setCursor(toIso(addDays(base, direction * 7)));
      }
      setSelected(null);
    },
    [cursor, mode],
  );

  const openItem = useCallback((item: TopicCalendarItem) => {
    setSelected(item);
    setDraftDate(item.planned_date ?? "");
    setNotice(null);
  }, []);

  const savePlannedDate = useCallback(async () => {
    if (!selected) return;
    setSaving(true);
    setNotice(null);
    try {
      await updateTopic(selected.id, { planned_date: draftDate || null });
      setNotice({ text: `已把「${selected.title}」的排期更新为 ${draftDate || "未排期"}`, tone: "ok" });
      setSelected({ ...selected, planned_date: draftDate || null });
      setReloadTick((tick) => tick + 1);
    } catch (err) {
      setNotice({ text: errorMessage(err), tone: "error" });
    } finally {
      setSaving(false);
    }
  }, [draftDate, selected]);

  const currentMonth = cursorDate.getMonth();
  const currentYear = cursorDate.getFullYear();

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-ink">内容日历</h1>
          <p className="mt-1 text-[13px] text-ink-2">
            按月 / 周查看选题排期与发布时间线；点击任意选题可改期，或跳回灵感选题页继续编辑。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1 rounded-lg border border-line bg-surface p-1">
            {(["month", "week"] as const).map((item) => (
              <button
                key={item}
                type="button"
                onClick={() => {
                  setMode(item);
                  setSelected(null);
                }}
                aria-pressed={mode === item}
                className={clsx(
                  "rounded-md px-3 py-1.5 text-xs font-medium transition-colors",
                  mode === item ? "bg-brand text-white" : "text-ink-2 hover:bg-slate-50",
                )}
              >
                {item === "month" ? "月视图" : "周视图"}
              </button>
            ))}
          </div>
          <Link
            href="/inspirations"
            className="rounded-lg border border-line bg-surface px-3 py-1.5 text-xs font-medium text-ink-2 hover:border-brand hover:text-brand"
          >
            新建 / 管理选题
          </Link>
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-line bg-surface px-4 py-3">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => shift(-1)}
            className="rounded-lg border border-line px-2.5 py-1.5 text-xs text-ink-2 hover:border-brand hover:text-brand"
            aria-label="上一周期"
          >
            ‹ 上一周期
          </button>
          <button
            type="button"
            onClick={() => {
              setCursor(toIso(todayDate()));
              setSelected(null);
            }}
            className="rounded-lg border border-line px-2.5 py-1.5 text-xs text-ink-2 hover:border-brand hover:text-brand"
          >
            今天
          </button>
          <button
            type="button"
            onClick={() => shift(1)}
            className="rounded-lg border border-line px-2.5 py-1.5 text-xs text-ink-2 hover:border-brand hover:text-brand"
            aria-label="下一周期"
          >
            下一周期 ›
          </button>
        </div>
        <div className="text-sm font-semibold text-ink">{grid.title}</div>
        <div className="flex items-center gap-3 text-xs text-ink-2">
          {data ? (
            <>
              <span>排期 {data.totals.scheduled}</span>
              <span>已发布 {data.totals.published}</span>
            </>
          ) : null}
          <span className="flex items-center gap-1">
            <i className="inline-block h-2 w-2 rounded-full bg-sky-500" /> 排期
          </span>
          <span className="flex items-center gap-1">
            <i className="inline-block h-2 w-2 rounded-full bg-emerald-500" /> 已发布
          </span>
        </div>
      </div>

      {error ? (
        <ErrorBlock
          message={errorMessage(error)}
          code={error instanceof Error && "code" in error ? String((error as { code?: string }).code ?? "") : null}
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
        <LoadingBlock rows={6} className="rounded-xl border border-line bg-surface p-5" />
      ) : (
        <div className="overflow-hidden rounded-xl border border-line bg-surface">
          <div className="grid grid-cols-7 border-b border-line bg-slate-50/70">
            {WEEKDAY_HEADERS.map((label) => (
              <div key={label} className="px-2 py-2 text-center text-[11px] font-medium text-ink-3">
                {label}
              </div>
            ))}
          </div>
          <div className={clsx("grid grid-cols-7", mode === "month" ? "auto-rows-fr" : "")}>
            {grid.cells.map((day) => {
              const iso = toIso(day);
              const bucket = dayMap.get(iso);
              const inPeriod = mode === "week" || (day.getMonth() === currentMonth && day.getFullYear() === currentYear);
              const isToday = iso === todayIso;
              return (
                <div
                  key={iso}
                  className={clsx(
                    "flex min-h-24 flex-col gap-1 border-b border-r border-line/70 p-1.5 last:border-r-0",
                    !inPeriod ? "bg-slate-50/40 text-ink-3" : "text-ink",
                    mode === "week" ? "min-h-80" : "",
                  )}
                >
                  <div className="flex items-center justify-between">
                    <span
                      className={clsx(
                        "inline-flex h-5 min-w-5 items-center justify-center rounded-full px-1 text-[11px] tabular-nums",
                        isToday ? "bg-brand text-white" : !inPeriod ? "text-ink-3" : "text-ink-2",
                      )}
                    >
                      {day.getDate()}
                    </span>
                    {bucket && bucket.scheduled.length + bucket.published.length > 0 ? (
                      <span className="text-[10px] text-ink-3">{bucket.scheduled.length + bucket.published.length}</span>
                    ) : null}
                  </div>
                  <div className="flex flex-col gap-1">
                    {(bucket?.scheduled ?? []).map((item) => (
                      <button
                        key={`s-${item.id}`}
                        type="button"
                        onClick={() => openItem(item)}
                        title={`${item.status_label} · ${item.title}`}
                        className={clsx(
                          "flex items-center gap-1 truncate rounded-md border px-1.5 py-1 text-left text-[11px] leading-4 hover:border-brand",
                          STATUS_CHIP[item.status] ?? "border-line bg-white text-ink",
                          selected?.id === item.id ? "ring-2 ring-brand-ring" : "",
                        )}
                      >
                        <i className={clsx("inline-block h-1.5 w-1.5 shrink-0 rounded-full", STATUS_DOT[item.status] ?? "bg-slate-400")} />
                        <span className="truncate">{item.title}</span>
                      </button>
                    ))}
                    {(bucket?.published ?? []).map((item) => (
                      <button
                        key={`p-${item.id}`}
                        type="button"
                        onClick={() => openItem(item)}
                        title={`已发布 · ${item.title}${item.my_work_title ? ` · ${item.my_work_title}` : ""}`}
                        className={clsx(
                          "flex items-center gap-1 truncate rounded-md border border-emerald-200 bg-emerald-50 px-1.5 py-1 text-left text-[11px] leading-4 text-emerald-700 hover:border-brand",
                          selected?.id === item.id ? "ring-2 ring-brand-ring" : "",
                        )}
                      >
                        <span className="shrink-0">✓</span>
                        <span className="truncate">{item.title}</span>
                      </button>
                    ))}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {selected ? (
        <div className="rounded-xl border border-line bg-surface p-4">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-base font-semibold text-ink">{selected.title}</h2>
                <span className={clsx("chip border", STATUS_CHIP[selected.status] ?? "border-line bg-slate-50 text-slate-700")}>
                  {selected.status_label}
                </span>
              </div>
              {selected.angle ? <p className="mt-1 text-xs text-ink-2">切入角度：{selected.angle}</p> : null}
            </div>
            <button type="button" className="text-xs text-ink-2 hover:text-ink" onClick={() => setSelected(null)}>
              关闭
            </button>
          </div>

          <div className="mt-3 flex flex-wrap items-end gap-3">
            <label className="flex flex-col gap-1 text-xs text-ink-2">
              <span>排期日期</span>
              <input
                type="date"
                value={draftDate}
                onChange={(event) => setDraftDate(event.target.value)}
                className="rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
              />
            </label>
            <button
              type="button"
              disabled={saving}
              onClick={() => void savePlannedDate()}
              className="rounded-lg bg-brand px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50"
            >
              {saving ? "保存中…" : "保存排期"}
            </button>
            {draftDate ? (
              <button
                type="button"
                disabled={saving}
                onClick={() => setDraftDate("")}
                className="rounded-lg border border-line px-3 py-1.5 text-xs text-ink-2 hover:border-brand hover:text-brand disabled:opacity-50"
              >
                清空排期
              </button>
            ) : null}
            <Link
              href={`/inspirations?topic=${encodeURIComponent(selected.id)}`}
              className="rounded-lg border border-line px-3 py-1.5 text-xs text-ink-2 hover:border-brand hover:text-brand"
            >
              前往选题详情
            </Link>
          </div>

          {selected.published_at ? (
            <p className="mt-2 text-xs text-ink-2">
              发布时间：{formatDateTime(selected.published_at)}
              {selected.my_work_title ? ` · 关联我的作品：${selected.my_work_title}` : ""}
            </p>
          ) : null}
          {notice ? (
            <div
              className={clsx(
                "mt-3 rounded-lg border px-3 py-2 text-xs",
                notice.tone === "error"
                  ? "border-rose-200 bg-rose-50/70 text-rose-700"
                  : "border-brand/30 bg-brand-soft/50 text-brand-strong",
              )}
            >
              {notice.text}
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}