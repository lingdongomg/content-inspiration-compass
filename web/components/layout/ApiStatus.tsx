"use client";

import { useEffect, useState } from "react";
import clsx from "clsx";
import { API_BASE_URL, getApiHealth, type ApiHealth } from "@/lib/api";

type Status = "checking" | "ok" | "degraded" | "offline";

const META: Record<Status, { label: string; dot: string; text: string }> = {
  checking: { label: "API 检测中", dot: "bg-slate-300", text: "text-ink-3" },
  ok: { label: "API 正常", dot: "bg-emerald-500", text: "text-emerald-700" },
  degraded: { label: "API 降级", dot: "bg-amber-500", text: "text-amber-700" },
  offline: { label: "API 不可用", dot: "bg-rose-500", text: "text-rose-700" },
};

export function ApiStatus() {
  const [status, setStatus] = useState<Status>("checking");
  const [detail, setDetail] = useState<string>(`${API_BASE_URL}/api/health`);

  useEffect(() => {
    let cancelled = false;

    const check = async () => {
      try {
        const health: ApiHealth = await getApiHealth();
        if (cancelled) return;
        if (health.status === "ok") {
          setStatus("ok");
          setDetail(`API v${health.version} · ${API_BASE_URL}`);
        } else {
          setStatus("degraded");
          const failed = Object.entries(health.checks ?? {})
            .filter(([, check]) => check.status !== "ok")
            .map(([name, check]) => `${name}:${check.error ?? "error"}`);
          setDetail(`依赖异常 · ${failed.join(", ") || "degraded"}`);
        }
      } catch (error) {
        if (cancelled) return;
        setStatus("offline");
        setDetail(
          error instanceof Error
            ? `无法访问 ${API_BASE_URL}/api/health（${error.name}）`
            : "无法访问 API",
        );
      }
    };

    void check();
    const timer = window.setInterval(() => {
      void check();
    }, 30_000);

    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  const meta = META[status];
  return (
    <span
      className={clsx(
        "inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-2.5 py-1 text-xs font-medium",
        meta.text,
      )}
      title={detail}
      aria-live="polite"
    >
      <span className={clsx("h-1.5 w-1.5 rounded-full", meta.dot)} aria-hidden="true" />
      {meta.label}
    </span>
  );
}
