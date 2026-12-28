"use client";

import { useCallback, useEffect, useState } from "react";
import clsx from "clsx";
import { HotBoardPanel } from "@/components/trends/HotBoardPanel";
import { TrendBoardsPanel } from "@/components/trends/TrendBoardsPanel";
import { TrendWordsPanel } from "@/components/trends/TrendWordsPanel";
import { getKeywordHits, type KeywordHit } from "@/lib/api";
import { formatTime } from "@/lib/format";

type TrendTab = "boards" | "words" | "hot";

const TABS: { value: TrendTab; label: string; hint: string }[] = [
  { value: "boards", label: "自建榜", hint: "起飞 / 低粉爆款 / 高互动 / 神评（基于作品与评论实时计算）" },
  { value: "words", label: "赛道热词", hint: "按赛道按周提取热词：提及、环比、新词与示例作品" },
  { value: "hot", label: "平台热榜", hint: "抖音热榜 30 分钟槽位快照与缺采补采" },
];

function tabParamValue(tab: TrendTab): string | null {
  if (tab === "hot") return "hot";
  if (tab === "words") return "words";
  return null;
}

export function TrendsDashboard() {
  const [tab, setTab] = useState<TrendTab>("boards");
  const [hitTotal, setHitTotal] = useState(0);
  const [latestHit, setLatestHit] = useState<KeywordHit | null>(null);

  // 深链：/trends?tab=words / ?tab=hot 直接打开对应 Tab（仅客户端读取，避免静态页 useSearchParams 限制）
  useEffect(() => {
    const raw = new URLSearchParams(window.location.search).get("tab");
    if (raw === "hot" || raw === "words") setTab(raw);
  }, []);

  // 站内提示点：最近 24h 关键词命中（与 P1 推送复用同一 /api/keywords/hits 数据源）；在平台热榜 Tab 内不重复提示
  useEffect(() => {
    if (tab === "hot") return;
    let cancelled = false;
    void getKeywordHits({ hours: 24, limit: 1 })
      .then((data) => {
        if (cancelled) return;
        setHitTotal(data.total);
        setLatestHit(data.items[0] ?? null);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [tab]);

  const selectTab = useCallback((next: TrendTab) => {
    setTab(next);
    const url = new URL(window.location.href);
    const param = tabParamValue(next);
    if (param) url.searchParams.set("tab", param);
    else url.searchParams.delete("tab");
    if (next !== "words") url.searchParams.delete("word");
    window.history.replaceState(null, "", url);
  }, []);

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap gap-1.5">
        {TABS.map((item) => (
          <button
            key={item.value}
            type="button"
            onClick={() => selectTab(item.value)}
            title={item.hint}
            className={clsx(
              "rounded-lg border px-4 py-2 text-sm font-medium transition-colors",
              tab === item.value
                ? "border-brand bg-brand-soft text-brand-strong"
                : "border-line bg-surface text-ink-2 hover:bg-slate-50",
            )}
            aria-pressed={tab === item.value}
          >
            {item.label}
          </button>
        ))}
      </div>
      {tab !== "hot" && hitTotal > 0 ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2 text-[13px] text-amber-900">
          <span>
            关键词命中提示：近 24 小时热榜命中 <span className="font-semibold">{hitTotal}</span> 条
            {latestHit ? (
              <>
                ，最新「{latestHit.title}」命中「<span className="font-semibold">{latestHit.matched_keyword}</span>」（{formatTime(latestHit.snapshot_at)}）
              </>
            ) : null}
          </span>
          <button type="button" className="shrink-0 text-xs font-medium underline underline-offset-2" onClick={() => selectTab("hot")}>
            查看平台热榜 →
          </button>
        </div>
      ) : null}
      {tab === "boards" ? <TrendBoardsPanel /> : null}
      {tab === "words" ? <TrendWordsPanel /> : null}
      {tab === "hot" ? <HotBoardPanel /> : null}
    </div>
  );
}
