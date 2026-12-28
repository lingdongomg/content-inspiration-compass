"use client";

import { useCallback, useEffect, useState } from "react";
import clsx from "clsx";
import { ErrorBlock } from "@/components/ui/AsyncStates";
import {
  getMyReviews,
  scanMyReviews,
  type BaselineState,
  type ReviewListResult,
  type ReviewSlotStatus,
  type ReviewSlotStage,
  type ReviewSummary,
} from "@/lib/api";
import { errorMessage, formatCount, formatDateTime } from "@/lib/format";

const STATUS_CHIP: Record<ReviewSlotStatus, string> = {
  pending: "bg-slate-100 text-slate-600",
  due: "bg-amber-50 text-amber-800",
  filled: "bg-emerald-50 text-emerald-700",
  missed: "bg-rose-50 text-rose-700",
};
const STATUS_LABEL: Record<ReviewSlotStatus, string> = { pending: "待到期", due: "已到期", filled: "已回填", missed: "已错过" };
const VERDICT_CHIP: Record<BaselineState, string> = {
  above: "bg-emerald-50 text-emerald-700",
  on_track: "bg-sky-50 text-sky-700",
  below: "bg-rose-50 text-rose-700",
  unknown: "bg-slate-100 text-slate-600",
};
const EMPTY_SUMMARY: ReviewSummary = { pending: 0, due: 0, filled: 0, missed: 0 };
const FILTER_SELECT =
  "rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-50";

export function ReviewPlanPanel({ accountId, onChanged }: { accountId: string; onChanged?: () => void }) {
  const [statusFilter, setStatusFilter] = useState<ReviewSlotStatus | "">("");
  const [stageFilter, setStageFilter] = useState<ReviewSlotStage | "">("");
  const [data, setData] = useState<ReviewListResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [scanBusy, setScanBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await getMyReviews({ status: statusFilter, stage: stageFilter });
      setData(res);
      setError(null);
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }, [statusFilter, stageFilter]);

  useEffect(() => {
    setData(null);
    setNotice(null);
    void load();
  }, [accountId, load]);

  const handleScan = useCallback(async () => {
    if (scanBusy) return;
    setScanBusy(true);
    setNotice(null);
    try {
      const res = await scanMyReviews();
      setNotice(`扫描完成：新到期 ${res.marked_due} 条，新错过 ${res.marked_missed} 条。`);
      await load();
      onChanged?.();
    } catch (err) {
      setNotice(`扫描失败：${errorMessage(err)}`);
    } finally {
      setScanBusy(false);
    }
  }, [scanBusy, load, onChanged]);

  const summary = data?.summary ?? EMPTY_SUMMARY;

  return (
    <section className="panel space-y-3 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-ink">复盘计划（T+3 / T+7 自动回写）</h2>
          <p className="mt-0.5 text-[11px] text-ink-3">
            按发布时间自动创建 T+3（+72h）与 T+7（+168h）复盘占位；到期未回填超过 7 天标为已错过；录入 72h / 7d 快照或更新作品互动量时回填并对比个人基线中位数。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value as ReviewSlotStatus | "")}
            className={FILTER_SELECT}
            aria-label="按状态筛选复盘占位"
          >
            <option value="">全部状态</option>
            <option value="pending">待到期</option>
            <option value="due">已到期</option>
            <option value="filled">已回填</option>
            <option value="missed">已错过</option>
          </select>
          <select
            value={stageFilter}
            onChange={(e) => setStageFilter(e.target.value as ReviewSlotStage | "")}
            className={FILTER_SELECT}
            aria-label="按阶段筛选复盘占位"
          >
            <option value="">全部阶段</option>
            <option value="3d">T+3 复盘</option>
            <option value="7d">T+7 复盘</option>
          </select>
          <button type="button" className="btn-primary px-3 py-1.5 text-xs" disabled={scanBusy} onClick={() => void handleScan()}>
            {scanBusy ? "扫描中…" : "扫描到期"}
          </button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2 text-[11px]">
        <span className="chip bg-slate-100 text-slate-600">待到期 {summary.pending}</span>
        <span className="chip bg-amber-50 text-amber-800">已到期 {summary.due}</span>
        <span className="chip bg-emerald-50 text-emerald-700">已回填 {summary.filled}</span>
        <span className="chip bg-rose-50 text-rose-700">已错过 {summary.missed}</span>
        {notice ? <span className="text-ink-2">{notice}</span> : null}
      </div>

      {error && !data ? (
        <ErrorBlock
          title="加载复盘计划失败"
          message={errorMessage(error)}
          action={
            <button type="button" className="btn-primary px-3 py-1.5 text-xs" onClick={() => void load()}>
              重试
            </button>
          }
        />
      ) : loading && !data ? (
        <div className="space-y-2">
          {Array.from({ length: 3 }).map((_, index) => (
            <div key={index} className="skeleton h-9 w-full" />
          ))}
        </div>
      ) : data && data.items.length === 0 ? (
        <div className="rounded-lg border border-dashed border-line px-3 py-6 text-center text-xs text-ink-3">
          暂无复盘占位。为我的作品填写发布时间后，会自动生成 T+3 / T+7 复盘计划。
        </div>
      ) : data ? (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[820px] text-left text-xs">
            <thead className="bg-surface-2/60 text-ink-2">
              <tr>
                <th className="px-3 py-2 font-medium">作品</th>
                <th className="px-3 py-2 font-medium">阶段</th>
                <th className="px-3 py-2 font-medium">截止时间</th>
                <th className="px-3 py-2 font-medium">状态</th>
                <th className="px-3 py-2 text-right font-medium">互动量 E</th>
                <th className="px-3 py-2 font-medium">对比基线</th>
                <th className="px-3 py-2 font-medium">回填来源</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {data.items.map((item) => (
                <tr key={item.id} className="align-top hover:bg-slate-50/60">
                  <td className="max-w-60 px-3 py-2">
                    <div className="line-clamp-2 font-medium text-ink" title={item.my_work_title}>{item.my_work_title}</div>
                    <div className="text-[11px] text-ink-3">发布 {formatDateTime(item.publish_time)}</div>
                  </td>
                  <td className="whitespace-nowrap px-3 py-2 text-ink-2">{item.stage_label}</td>
                  <td className="whitespace-nowrap px-3 py-2 text-ink-2">{formatDateTime(item.due_at)}</td>
                  <td className="whitespace-nowrap px-3 py-2">
                    <span className={clsx("chip", STATUS_CHIP[item.status])}>{STATUS_LABEL[item.status]}</span>
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums text-ink-2">{item.engagement === null ? "—" : formatCount(item.engagement)}</td>
                  <td className="whitespace-nowrap px-3 py-2">
                    {item.verdict ? (
                      <>
                        <span className={clsx("chip", VERDICT_CHIP[item.verdict])}>{item.verdict_label ?? item.verdict}</span>
                        {item.ratio !== null ? <span className="ml-1 text-[11px] text-ink-3">×{item.ratio}</span> : null}
                        {item.baseline_median !== null ? (
                          <div className="text-[11px] text-ink-3">基线中位数 {formatCount(item.baseline_median)}（{item.baseline_sample_size ?? 0} 条）</div>
                        ) : (
                          <div className="text-[11px] text-ink-3">历史样本不足（{item.baseline_sample_size ?? 0}/20 条）</div>
                        )}
                      </>
                    ) : (
                      <span className="text-ink-3">—</span>
                    )}
                  </td>
                  <td className="whitespace-nowrap px-3 py-2 text-ink-3">
                    {item.filled_source ? (
                      <>
                        <div>{item.filled_source.startsWith("snapshot:") ? `快照 ${item.filled_source.slice(9)}` : "当前互动量"}</div>
                        <div className="text-[11px]">{formatDateTime(item.filled_at)}</div>
                      </>
                    ) : (
                      "—"
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </section>
  );
}