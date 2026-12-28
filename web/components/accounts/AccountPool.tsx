"use client";

import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import Link from "next/link";
import clsx from "clsx";
import {
  ApiError,
  batchAccounts,
  buildAccountExportUrl,
  listAccounts,
  listGroups,
  listTags,
  type AccountListItem,
  type AccountListQuery,
  type AccountListResult,
  type AccountListSort,
  type AccountRole,
  type BatchAccountAction,
  type BatchAccountsResult,
  type GroupSummary,
  type TagItem,
} from "@/lib/api";

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const suffix = error.requestId ? ` · request_id=${error.requestId}` : "";
    return `${error.message}（${error.code}）${suffix}`;
  }
  if (error instanceof Error) return error.message;
  return "请求失败，请检查 API 是否可用";
}

function formatCount(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return value.toLocaleString("zh-CN");
}

function formatTime(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

const ROLE_LABELS: Record<string, string> = {
  me: "我的账号",
  benchmark: "对标",
  cross: "跨界参考",
  observe: "观察",
  dropped: "已弃用",
};

const STATUS_LABELS: Record<string, string> = {
  active: "采集中",
  paused: "已暂停",
  login_required: "需重新登录",
  error: "采集异常",
};

const BUILD_LABELS: Record<string, string> = {
  pending: "建档中",
  ready: "已建档",
  failed: "建档失败",
};

const ACTION_LABELS: Record<BatchAccountAction, string> = {
  add_tags: "添加标签",
  remove_tags: "移除标签",
  add_to_groups: "加入分组",
  remove_from_groups: "移出分组",
  set_role: "修改角色",
  pause: "暂停采集",
  resume: "恢复采集",
};

const BATCH_ACTIONS: BatchAccountAction[] = [
  "add_tags",
  "remove_tags",
  "add_to_groups",
  "remove_from_groups",
  "set_role",
  "pause",
  "resume",
];

const BATCH_ROLE_OPTIONS: AccountRole[] = ["benchmark", "cross", "observe", "me", "dropped"];

const SORT_OPTIONS: { value: AccountListSort; label: string }[] = [
  { value: "created_at", label: "最近添加" },
  { value: "followers", label: "粉丝数" },
  { value: "last_synced_at", label: "最近同步" },
  { value: "burst_rate_30d", label: "近30天爆款率" },
  { value: "nickname", label: "昵称" },
];

interface PoolFilters {
  role: string;
  status: string;
  size: string;
  tagId: string;
  groupId: string;
  q: string;
  sort: AccountListSort;
  order: "" | "asc" | "desc";
}

const DEFAULT_FILTERS: PoolFilters = {
  role: "",
  status: "",
  size: "",
  tagId: "",
  groupId: "",
  q: "",
  sort: "created_at",
  order: "",
};

export function AccountPool() {
  const [filters, setFilters] = useState<PoolFilters>(DEFAULT_FILTERS);
  const [qInput, setQInput] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [reloadKey, setReloadKey] = useState(0);
  const [result, setResult] = useState<AccountListResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [tags, setTags] = useState<TagItem[]>([]);
  const [groups, setGroups] = useState<GroupSummary[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [batchAction, setBatchAction] = useState<BatchAccountAction>("add_tags");
  const [batchTagId, setBatchTagId] = useState("");
  const [batchGroupId, setBatchGroupId] = useState("");
  const [batchRole, setBatchRole] = useState<AccountRole>("benchmark");
  const [batchBusy, setBatchBusy] = useState(false);

  useEffect(() => {
    void (async () => {
      try {
        const [tagList, groupList] = await Promise.all([listTags(), listGroups()]);
        setTags(tagList.items);
        setGroups(groupList.items);
      } catch {
        // 筛选/批量动作的下拉数据失败时不阻断列表
      }
    })();
  }, []);

  const query = useMemo<AccountListQuery>(
    () => ({
      role: filters.role || undefined,
      status: filters.status || undefined,
      size: filters.size || undefined,
      tags: filters.tagId || undefined,
      groups: filters.groupId || undefined,
      q: filters.q || undefined,
      sort: filters.sort,
      order: filters.order || undefined,
      page,
      page_size: pageSize,
    }),
    [filters, page, pageSize],
  );

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    listAccounts(query)
      .then((data) => {
        if (cancelled) return;
        setResult(data);
        setError(null);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(errorMessage(err));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [query, reloadKey]);

  const updateFilter = useCallback(<K extends keyof PoolFilters>(key: K, value: PoolFilters[K]) => {
    setFilters((prev) => ({ ...prev, [key]: value }));
    setPage(1);
    setSelected(new Set());
  }, []);

  const handleSearchSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    updateFilter("q", qInput.trim());
  };

  const resetFilters = () => {
    setFilters(DEFAULT_FILTERS);
    setQInput("");
    setPage(1);
    setSelected(new Set());
  };

  const items = result?.items ?? [];
  const currentIds = items.map((item) => item.id);
  const allCurrentSelected = currentIds.length > 0 && currentIds.every((id) => selected.has(id));
  const someCurrentSelected = currentIds.some((id) => selected.has(id));

  const toggleOne = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const toggleAllCurrent = () => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (allCurrentSelected) {
        for (const id of currentIds) next.delete(id);
      } else {
        for (const id of currentIds) next.add(id);
      }
      return next;
    });
  };

  const customTags = useMemo(() => tags.filter((tag) => tag.kind === "custom"), [tags]);
  const batchTagOptions = batchAction === "remove_tags" ? tags : customTags;

  const batchLabel = useCallback((): string => {
    switch (batchAction) {
      case "add_tags":
      case "remove_tags": {
        const tag = tags.find((item) => item.id === batchTagId);
        return `${ACTION_LABELS[batchAction]}：${tag?.name ?? "未选择标签"}`;
      }
      case "add_to_groups":
      case "remove_from_groups": {
        const group = groups.find((item) => item.id === batchGroupId);
        return `${ACTION_LABELS[batchAction]}：${group?.name ?? "未选择分组"}`;
      }
      case "set_role":
        return `${ACTION_LABELS[batchAction]}：${ROLE_LABELS[batchRole] ?? batchRole}`;
      default:
        return ACTION_LABELS[batchAction];
    }
  }, [batchAction, batchTagId, batchGroupId, batchRole, tags, groups]);

  const batchReady = (() => {
    if (batchAction === "add_tags" || batchAction === "remove_tags") return Boolean(batchTagId);
    if (batchAction === "add_to_groups" || batchAction === "remove_from_groups") return Boolean(batchGroupId);
    if (batchAction === "set_role") return Boolean(batchRole);
    return true;
  })();

  const runBatch = async () => {
    const ids = Array.from(selected);
    if (ids.length === 0 || !batchReady || batchBusy) return;
    const label = batchLabel();
    if (typeof window !== "undefined") {
      const extra =
        batchAction === "set_role" && batchRole === "dropped"
          ? "（设为已弃用会取消这些账号的排队任务，历史数据保留）"
          : batchAction === "pause"
            ? "（暂停采集会取消这些账号的排队任务）"
            : "";
      if (!window.confirm(`将对已选 ${ids.length} 个账号执行「${label}」${extra}？`)) return;
    }
    setBatchBusy(true);
    setError(null);
    setNotice(null);
    try {
      const payload: Parameters<typeof batchAccounts>[0] = { account_ids: ids, action: batchAction };
      if (batchAction === "add_tags" || batchAction === "remove_tags") payload.tag_ids = [batchTagId];
      if (batchAction === "add_to_groups" || batchAction === "remove_from_groups") payload.group_ids = [batchGroupId];
      if (batchAction === "set_role") payload.role = batchRole;
      const res: BatchAccountsResult = await batchAccounts(payload);
      const parts = [`已完成「${label}」：选中 ${res.requested} 个，生效 ${res.affected} 个`];
      if (res.cancelled_jobs > 0) parts.push(`取消排队任务 ${res.cancelled_jobs} 条`);
      if (res.demoted_me_account_id) {
        parts.push(`原「我的账号」已自动改为对标（${res.demoted_me_account_id.slice(0, 8)}…）`);
      }
      if (res.skipped.length > 0) {
        const detail = res.skipped
          .slice(0, 5)
          .map((item) => `${item.account_id.slice(0, 8)}…（${item.reason}）`)
          .join("、");
        parts.push(`跳过 ${res.skipped.length} 个：${detail}${res.skipped.length > 5 ? " 等" : ""}`);
      }
      setNotice(parts.join("；"));
      setSelected(new Set());
      setReloadKey((value) => value + 1);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBatchBusy(false);
    }
  };

  const exportCsv = () => {
    const url = buildAccountExportUrl({
      role: filters.role || undefined,
      status: filters.status || undefined,
      size: filters.size || undefined,
      tags: filters.tagId || undefined,
      groups: filters.groupId || undefined,
      q: filters.q || undefined,
      sort: filters.sort,
      order: filters.order || undefined,
    });
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.rel = "noopener";
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
  };

  const hasActiveFilters =
    Boolean(filters.role || filters.status || filters.size || filters.tagId || filters.groupId || filters.q) ||
    filters.sort !== "created_at" ||
    Boolean(filters.order);

  return (
    <section className="panel mx-auto w-full max-w-5xl p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="chip bg-brand-soft text-brand-strong">T2-F6</span>
          <h2 className="text-lg font-semibold tracking-tight text-ink">账号池列表与批量操作</h2>
        </div>
        <div className="flex items-center gap-2">
          <button type="button" className="btn-ghost px-3 py-1.5 text-xs" onClick={() => setReloadKey((v) => v + 1)}>
            刷新
          </button>
          <button type="button" className="btn-ghost px-3 py-1.5 text-xs" onClick={exportCsv}>
            导出当前筛选 CSV
          </button>
        </div>
      </div>
      <p className="mt-2 text-sm leading-6 text-ink-2">
        支持按角色、采集状态、量级、标签、分组筛选，以及昵称 / 抖音号 / sec_uid 搜索；勾选账号后可批量打标签、移标签、入组、退组、修改角色、暂停或恢复采集。导出 CSV 与当前筛选、排序条件完全一致（UTF-8 BOM）。
      </p>

      {error ? (
        <div role="alert" className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-[13px] leading-6 text-rose-700">
          {error}
        </div>
      ) : null}
      {notice ? (
        <div role="status" className="mt-3 rounded-lg border border-brand/20 bg-brand-soft px-3 py-2 text-[13px] leading-6 text-brand-strong">
          {notice}
        </div>
      ) : null}

      {/* 筛选栏 */}
      <div className="mt-4 rounded-lg border border-line bg-surface-2/30 p-3">
        <form className="flex flex-col gap-2 sm:flex-row" onSubmit={handleSearchSubmit}>
          <input
            value={qInput}
            onChange={(event) => setQInput(event.target.value)}
            maxLength={100}
            placeholder="搜索昵称 / 抖音号 / sec_uid"
            aria-label="搜索账号"
            className="min-w-0 flex-1 rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink outline-none placeholder:text-ink-3 focus:border-brand focus:ring-2 focus:ring-brand-ring"
          />
          <button type="submit" className="btn-primary px-4 py-1.5 text-sm">
            搜索
          </button>
        </form>
        <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-ink-2">
          <label className="flex items-center gap-1">
            角色
            <select
              value={filters.role}
              onChange={(event) => updateFilter("role", event.target.value)}
              className="rounded-lg border border-line bg-surface px-2 py-1 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
            >
              <option value="">全部</option>
              {Object.entries(ROLE_LABELS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-1">
            状态
            <select
              value={filters.status}
              onChange={(event) => updateFilter("status", event.target.value)}
              className="rounded-lg border border-line bg-surface px-2 py-1 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
            >
              <option value="">全部</option>
              {Object.entries(STATUS_LABELS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-1">
            量级
            <select
              value={filters.size}
              onChange={(event) => updateFilter("size", event.target.value)}
              className="rounded-lg border border-line bg-surface px-2 py-1 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
            >
              <option value="">全部</option>
              <option value="head">头部 ≥100w</option>
              <option value="mid">腰部 10w–100w</option>
              <option value="growth">成长 1w–10w</option>
              <option value="new">新锐 &lt;1w</option>
            </select>
          </label>
          <label className="flex items-center gap-1">
            标签
            <select
              value={filters.tagId}
              onChange={(event) => updateFilter("tagId", event.target.value)}
              className="max-w-40 rounded-lg border border-line bg-surface px-2 py-1 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
            >
              <option value="">全部</option>
              {tags.map((tag) => (
                <option key={tag.id} value={tag.id}>
                  {tag.name}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-1">
            分组
            <select
              value={filters.groupId}
              onChange={(event) => updateFilter("groupId", event.target.value)}
              className="max-w-40 rounded-lg border border-line bg-surface px-2 py-1 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
            >
              <option value="">全部</option>
              {groups.map((group) => (
                <option key={group.id} value={group.id}>
                  {group.name}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-1">
            排序
            <select
              value={filters.sort}
              onChange={(event) => updateFilter("sort", event.target.value as AccountListSort)}
              className="rounded-lg border border-line bg-surface px-2 py-1 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
            >
              {SORT_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          <select
            value={filters.order}
            onChange={(event) => updateFilter("order", event.target.value as PoolFilters["order"])}
            aria-label="排序方向"
            className="rounded-lg border border-line bg-surface px-2 py-1 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
          >
            <option value="">默认方向</option>
            <option value="desc">降序</option>
            <option value="asc">升序</option>
          </select>
          <label className="flex items-center gap-1">
            每页
            <select
              value={pageSize}
              onChange={(event) => {
                setPageSize(Number(event.target.value));
                setPage(1);
              }}
              className="rounded-lg border border-line bg-surface px-2 py-1 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
            >
              {[20, 50, 100].map((size) => (
                <option key={size} value={size}>
                  {size}
                </option>
              ))}
            </select>
          </label>
          {hasActiveFilters ? (
            <button type="button" className="btn-ghost px-2.5 py-1 text-xs" onClick={resetFilters}>
              重置筛选
            </button>
          ) : null}
          {loading ? <span className="text-xs text-ink-3">加载中…</span> : null}
        </div>
      </div>

      {/* 批量操作栏 */}
      {selected.size > 0 ? (
        <div className="mt-3 flex flex-col gap-2 rounded-lg border border-brand/30 bg-brand-soft/50 p-3 sm:flex-row sm:items-center">
          <span className="text-[13px] font-medium text-brand-strong">已选 {selected.size} 个账号</span>
          <select
            value={batchAction}
            onChange={(event) => {
              setBatchAction(event.target.value as BatchAccountAction);
              setBatchTagId("");
              setBatchGroupId("");
            }}
            aria-label="批量动作"
            className="rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
          >
            {BATCH_ACTIONS.map((action) => (
              <option key={action} value={action}>
                {ACTION_LABELS[action]}
              </option>
            ))}
          </select>
          {batchAction === "add_tags" || batchAction === "remove_tags" ? (
            <select
              value={batchTagId}
              onChange={(event) => setBatchTagId(event.target.value)}
              aria-label="批量标签"
              className="max-w-48 rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
            >
              <option value="">选择标签…</option>
              {batchTagOptions.map((tag) => (
                <option key={tag.id} value={tag.id}>
                  {tag.name}
                  {tag.kind === "system" ? "（系统）" : ""}
                </option>
              ))}
            </select>
          ) : null}
          {batchAction === "add_to_groups" || batchAction === "remove_from_groups" ? (
            <select
              value={batchGroupId}
              onChange={(event) => setBatchGroupId(event.target.value)}
              aria-label="批量分组"
              className="max-w-48 rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
            >
              <option value="">选择分组…</option>
              {groups.map((group) => (
                <option key={group.id} value={group.id}>
                  {group.name}（{group.kind === "smart" ? "智能" : "静态"}）
                </option>
              ))}
            </select>
          ) : null}
          {batchAction === "set_role" ? (
            <select
              value={batchRole}
              onChange={(event) => setBatchRole(event.target.value as AccountRole)}
              aria-label="批量角色"
              className="rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
            >
              {BATCH_ROLE_OPTIONS.map((role) => (
                <option key={role} value={role}>
                  {ROLE_LABELS[role]}
                </option>
              ))}
            </select>
          ) : null}
          <button
            type="button"
            className="btn-primary px-3 py-1.5 text-xs"
            disabled={batchBusy || !batchReady}
            onClick={() => void runBatch()}
          >
            {batchBusy ? "执行中…" : `执行${ACTION_LABELS[batchAction]}`}
          </button>
          <button type="button" className="btn-ghost px-2.5 py-1 text-xs" onClick={() => setSelected(new Set())}>
            清空选择
          </button>
          {batchAction === "add_tags" && customTags.length === 0 ? (
            <span className="text-xs text-ink-3">暂无自定义标签，请先在下方标签库创建</span>
          ) : null}
        </div>
      ) : null}

      {/* 表格 */}
      <div className="mt-4 overflow-x-auto rounded-lg border border-line">
        <table className="w-full min-w-[960px] text-left text-[13px]">
          <thead className="bg-surface-2/60 text-xs text-ink-2">
            <tr>
              <th className="w-9 px-3 py-2">
                <input
                  type="checkbox"
                  aria-label="全选当前页"
                  checked={allCurrentSelected}
                  ref={(element) => {
                    if (element) element.indeterminate = someCurrentSelected && !allCurrentSelected;
                  }}
                  onChange={toggleAllCurrent}
                />
              </th>
              <th className="px-3 py-2 font-medium">账号</th>
              <th className="px-3 py-2 font-medium">量级</th>
              <th className="px-3 py-2 font-medium">粉丝</th>
              <th className="px-3 py-2 font-medium">角色</th>
              <th className="px-3 py-2 font-medium">采集状态</th>
              <th className="px-3 py-2 font-medium">建档</th>
              <th className="px-3 py-2 font-medium">近30天爆款率</th>
              <th className="px-3 py-2 font-medium">更新频率</th>
              <th className="px-3 py-2 font-medium">标签</th>
              <th className="px-3 py-2 font-medium">分组</th>
              <th className="px-3 py-2 font-medium">最近同步</th>
              <th className="px-3 py-2 font-medium">操作</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {items.map((item: AccountListItem) => {
              const checked = selected.has(item.id);
              return (
                <tr key={item.id} className={clsx(checked ? "bg-brand-soft/40" : "bg-surface")}>
                  <td className="px-3 py-2 align-top">
                    <input
                      type="checkbox"
                      aria-label={`选择账号 ${item.nickname ?? item.id}`}
                      checked={checked}
                      onChange={() => toggleOne(item.id)}
                    />
                  </td>
                  <td className="px-3 py-2">
                    <div className="flex items-center gap-2">
                      {item.avatar_url ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img
                          src={item.avatar_url}
                          alt=""
                          className="h-8 w-8 rounded-full border border-line object-cover"
                          referrerPolicy="no-referrer"
                        />
                      ) : (
                        <span className="flex h-8 w-8 items-center justify-center rounded-full bg-slate-100 text-xs text-ink-2">
                          {(item.nickname ?? "?").slice(0, 1)}
                        </span>
                      )}
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5">
                          <span className="truncate font-medium text-ink" title={item.nickname ?? undefined}>
                            {item.nickname || "未命名账号"}
                          </span>
                          {item.source === "import" ? (
                            <span className="chip shrink-0 bg-sky-50 text-sky-700" title="来源：批量导入（CSV / Excel）">
                              导入
                            </span>
                          ) : null}
                        </div>
                        <div className="truncate text-[11px] text-ink-3">
                          {item.douyin_id ? `抖音号 ${item.douyin_id}` : item.sec_uid}
                        </div>
                      </div>
                    </div>
                  </td>
                  <td className="px-3 py-2">
                    {item.size_label ? (
                      <span className="chip bg-blue-50 text-blue-700 ring-1 ring-inset ring-blue-600/20">
                        {item.size_label}
                      </span>
                    ) : (
                      <span className="text-ink-3">—</span>
                    )}
                  </td>
                  <td className="px-3 py-2 tabular-nums text-ink-2">{formatCount(item.followers)}</td>
                  <td className="px-3 py-2">
                    <span className="chip bg-slate-100 text-ink-2">{ROLE_LABELS[item.role] ?? item.role}</span>
                  </td>
                  <td className="px-3 py-2">
                    <span
                      className={clsx(
                        "chip ring-1 ring-inset",
                        item.status === "active"
                          ? "bg-emerald-50 text-emerald-700 ring-emerald-600/20"
                          : item.status === "paused"
                            ? "bg-amber-50 text-amber-800 ring-amber-600/20"
                            : "bg-rose-50 text-rose-700 ring-rose-600/20",
                      )}
                    >
                      {STATUS_LABELS[item.status] ?? item.status}
                    </span>
                  </td>
                  <td className="px-3 py-2 text-xs text-ink-2">{BUILD_LABELS[item.build_status] ?? item.build_status}</td>
                  <td className="px-3 py-2 tabular-nums">
                    {item.burst_rate_30d !== null ? (
                      <span>
                        {Math.round(item.burst_rate_30d * 1000) / 10}%
                        {item.burst_label ? <span className="ml-1 text-xs text-ink-3">{item.burst_label}</span> : null}
                      </span>
                    ) : item.metrics_state === "pending" ? (
                      <span className="text-ink-3" title="近 30 天作品尚未完成指标计算；作品详情或快照任务执行后会自动计算">
                        — <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-600">待指标</span>
                      </span>
                    ) : (
                      <span className="text-ink-3" title={`近30天有效样本 ${item.burst_sample_30d} 条（少于 5 条不下结论）`}>
                        — <span className="text-[11px]">样本 {item.burst_sample_30d}</span>
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-2 text-xs text-ink-2">
                    周均 {item.weekly_posts_30d} 条
                    <div className="text-[11px] text-ink-3">近30天 {item.posts_30d} 条</div>
                  </td>
                  <td className="px-3 py-2">
                    <div className="flex max-w-48 flex-wrap gap-1">
                      {item.tags.slice(0, 3).map((tag) => (
                        <span
                          key={tag.id}
                          className={clsx(
                            "chip ring-1 ring-inset",
                            tag.kind === "system"
                              ? "bg-violet-50 text-violet-700 ring-violet-600/20"
                              : "bg-slate-100 text-ink-2 ring-slate-300/60",
                          )}
                        >
                          {tag.name}
                        </span>
                      ))}
                      {item.tags.length > 3 ? (
                        <span className="text-[11px] text-ink-3" title={item.tags.map((t) => t.name).join("、")}>
                          +{item.tags.length - 3}
                        </span>
                      ) : item.tags.length === 0 ? (
                        <span className="text-ink-3">—</span>
                      ) : null}
                    </div>
                  </td>
                  <td className="px-3 py-2">
                    <div className="flex max-w-36 flex-wrap gap-1">
                      {item.groups.length === 0 ? (
                        <span className="text-ink-3">—</span>
                      ) : (
                        item.groups.map((group) => (
                          <span key={group.id} className="chip bg-brand-soft text-brand-strong">
                            {group.name}
                          </span>
                        ))
                      )}
                    </div>
                  </td>
                  <td className="px-3 py-2 text-xs text-ink-3">{formatTime(item.last_synced_at)}</td>
                  <td className="px-3 py-2">
                    <Link href={`/accounts/${item.id}`} className="text-xs font-medium text-brand hover:underline">
                      画像卡
                    </Link>
                  </td>
                </tr>
              );
            })}
            {result !== null && items.length === 0 ? (
              <tr>
                <td colSpan={13} className="px-3 py-8 text-center text-[13px] text-ink-3">
                  {hasActiveFilters ? "没有符合当前筛选条件的账号。" : "账号池还是空的：可在下方粘贴抖音主页链接添加第一个账号。"}
                </td>
              </tr>
            ) : null}
            {result === null && loading ? (
              <tr>
                <td colSpan={13} className="px-3 py-8 text-center text-[13px] text-ink-3">
                  正在加载账号池…
                </td>
              </tr>
            ) : null}
          </tbody>
        </table>
      </div>

      {/* 分页 */}
      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-xs text-ink-2">
        <span>
          共 {result?.total ?? 0} 个账号
          {result && result.pages > 0 ? ` · 第 ${result.page} / ${result.pages} 页` : ""}
        </span>
        <div className="flex items-center gap-2">
          <button
            type="button"
            className="btn-ghost px-3 py-1 text-xs"
            disabled={page <= 1 || loading}
            onClick={() => setPage((value) => Math.max(1, value - 1))}
          >
            上一页
          </button>
          <button
            type="button"
            className="btn-ghost px-3 py-1 text-xs"
            disabled={!result || page >= result.pages || loading}
            onClick={() => setPage((value) => value + 1)}
          >
            下一页
          </button>
        </div>
      </div>
    </section>
  );
}
