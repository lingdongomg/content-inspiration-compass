"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Icon } from "@/components/icons";
import { API_BASE_URL, getApiHealth, type ApiHealth } from "@/lib/api";
import { errorMessage } from "@/lib/format";

const SHORTCUTS: Array<{
  href: string;
  title: string;
  description: string;
  icon: "jobs" | "report" | "accounts" | "inspirations";
}> = [
  {
    href: "/jobs",
    title: "采集任务与数据导入",
    description: "查看采集队列、失败尝试记录与重试，或上传 CSV / Excel 导入数据。",
    icon: "jobs",
  },
  {
    href: "/reports",
    title: "周报与推送",
    description: "生成每周汇总、查看历史周报并复制摘要或推送到已配置渠道。",
    icon: "report",
  },
  {
    href: "/accounts",
    title: "账号池与分组",
    description: "管理对标账号、我的账号、标签库与静态 / 智能分组。",
    icon: "accounts",
  },
  {
    href: "/inspirations",
    title: "灵感与选题",
    description: "管理灵感卡、选题卡片与内容发布状态流转。",
    icon: "inspirations",
  },
];

function serviceName(key: string): string {
  const labels: Record<string, string> = {
    database: "数据库（PostgreSQL）",
    redis: "Redis",
  };
  return labels[key] ?? key;
}

export default function SettingsPage() {
  const [health, setHealth] = useState<ApiHealth | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [checkedAt, setCheckedAt] = useState<string>("");
  const [checkedMs, setCheckedMs] = useState<number | null>(null);
  const [origin, setOrigin] = useState("");

  useEffect(() => {
    setOrigin(window.location.origin);
  }, []);

  const loadHealth = useCallback(async () => {
    setLoading(true);
    setError(null);
    const started = performance.now();
    try {
      const result = await getApiHealth(5_000);
      setHealth(result);
      setCheckedMs(Math.round(performance.now() - started));
    } catch (err) {
      setHealth(null);
      setError(errorMessage(err));
    } finally {
      setCheckedAt(
        new Date().toLocaleString("zh-CN", {
          month: "2-digit",
          day: "2-digit",
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
          hour12: false,
        }),
      );
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadHealth();
  }, [loadHealth]);

  const dbCheck = health?.checks?.database;
  const healthy = health?.status === "ok" && dbCheck?.status === "ok";
  const extraChecks = Object.entries(health?.checks ?? {}).filter(([key]) => key !== "database");

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-5">
      <section className="panel p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-xl font-semibold tracking-tight text-ink">系统状态与本地配置</h2>
              <span
                className={
                  healthy
                    ? "chip bg-emerald-50 text-emerald-700"
                    : error
                      ? "chip bg-rose-50 text-rose-700"
                      : "chip bg-slate-100 text-slate-600"
                }
              >
                {loading ? "检查中…" : healthy ? "运行正常" : "需要关注"}
              </span>
            </div>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-ink-2">
              查看本地工作台的 API、数据库连接状态与访问入口，以及采集、周报、账号与选题的常用维护入口。
            </p>
          </div>
          <button
            type="button"
            className="btn-ghost px-3.5 py-2 text-xs"
            disabled={loading}
            onClick={() => void loadHealth()}
          >
            {loading ? "检查中…" : "重新检查"}
          </button>
        </div>

        {error ? (
          <div
            role="alert"
            className="mt-4 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-[13px] leading-6 text-rose-700"
          >
            无法连接 API 服务：{error}。请确认本地 API 容器或进程已启动。
          </div>
        ) : null}

        <div className="mt-5 grid grid-cols-1 gap-4 border-t border-line pt-5 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <p className="meta-label">API 服务</p>
            <p className={healthy ? "mt-1 text-sm font-semibold text-emerald-700" : "mt-1 text-sm font-semibold text-ink"}>
              {loading ? "检查中…" : health ? (healthy ? "正常" : "降级") : error ? "不可用" : "—"}
            </p>
            <p className="mt-1 text-xs text-ink-3">
              {health ? `版本 ${health.version}` : error ? "接口无响应" : "等待检查"}
              {checkedMs !== null ? ` · ${checkedMs} ms` : ""}
            </p>
          </div>
          <div>
            <p className="meta-label">数据库</p>
            <p
              className={
                dbCheck
                  ? dbCheck.status === "ok"
                    ? "mt-1 text-sm font-semibold text-emerald-700"
                    : "mt-1 text-sm font-semibold text-rose-700"
                  : "mt-1 text-sm font-semibold text-ink"
              }
            >
              {loading && !health ? "检查中…" : dbCheck ? (dbCheck.status === "ok" ? "连接正常" : "连接异常") : "—"}
            </p>
            <p className="mt-1 text-xs text-ink-3">
              {dbCheck?.latency_ms !== undefined ? `延迟 ${dbCheck.latency_ms} ms` : "PostgreSQL 本地存储"}
            </p>
          </div>
          <div>
            <p className="meta-label">运行模式</p>
            <p className="mt-1 text-sm font-semibold text-ink">本地工作台</p>
            <p className="mt-1 text-xs text-ink-3">单机部署 · 数据不出本机</p>
          </div>
          <div>
            <p className="meta-label">最近检查</p>
            <p className="mt-1 text-sm font-semibold text-ink">{checkedAt || "—"}</p>
            <p className="mt-1 text-xs text-ink-3">前端版本 v0.1.0</p>
          </div>
        </div>

        {extraChecks.length > 0 ? (
          <div className="mt-4 flex flex-wrap gap-2 border-t border-line pt-4">
            {extraChecks.map(([key, check]) => (
              <span
                key={key}
                className={
                  check.status === "ok"
                    ? "chip bg-emerald-50 text-emerald-700"
                    : "chip bg-rose-50 text-rose-700"
                }
              >
                {serviceName(key)}：{check.status === "ok" ? "正常" : check.error || check.status}
              </span>
            ))}
          </div>
        ) : null}
      </section>

      <section className="panel p-6">
        <h3 className="text-base font-semibold text-ink">常用维护入口</h3>
        <p className="mt-1.5 text-sm leading-6 text-ink-2">
          常用运维与数据管理操作分布在对应业务页面，可直接前往处理。
        </p>
        <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
          {SHORTCUTS.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              className="group flex items-start gap-3 rounded-xl border border-line bg-surface p-4 transition-colors hover:border-brand/40 hover:bg-brand-soft/20"
            >
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-brand-soft text-brand transition-colors group-hover:bg-brand group-hover:text-white">
                <Icon name={item.icon} className="h-[18px] w-[18px]" />
              </span>
              <span className="min-w-0">
                <span className="block text-[13px] font-semibold text-ink group-hover:text-brand-strong">
                  {item.title}
                </span>
                <span className="mt-1 block text-xs leading-5 text-ink-3">{item.description}</span>
              </span>
            </Link>
          ))}
        </div>
      </section>

      <section className="panel p-6">
        <h3 className="text-base font-semibold text-ink">本地配置说明</h3>
        <p className="mt-1.5 max-w-3xl text-[13px] leading-6 text-ink-2">
          当前为本地单用户工作台，本页提供运行状态只读信息；采集、推送渠道与模型等运行参数由部署环境的环境变量控制，
          修改后重启对应服务生效，不在页面中在线修改。
        </p>
        <dl className="mt-4 grid grid-cols-1 gap-4 border-t border-line pt-4 sm:grid-cols-2">
          <div className="min-w-0">
            <dt className="meta-label">API 基础地址</dt>
            <dd className="mt-1 break-all font-mono text-[12px] leading-5 text-ink">{API_BASE_URL}</dd>
          </div>
          <div className="min-w-0">
            <dt className="meta-label">工作台访问地址</dt>
            <dd className="mt-1 break-all font-mono text-[12px] leading-5 text-ink">{origin || "—"}</dd>
          </div>
          <div>
            <dt className="meta-label">前端版本</dt>
            <dd className="mt-1 text-[13px] text-ink">tracklens-web v0.1.0</dd>
          </div>
          <div>
            <dt className="meta-label">数据存储</dt>
            <dd className="mt-1 text-[13px] text-ink">本机 PostgreSQL</dd>
          </div>
        </dl>
      </section>
    </div>
  );
}