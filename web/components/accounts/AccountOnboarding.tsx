"use client";

import { useCallback, useEffect, useState, type ClipboardEvent } from "react";
import Link from "next/link";
import clsx from "clsx";
import { LoadingBlock } from "@/components/ui/AsyncStates";
import { AccountStatusNotice } from "@/components/ui/AccountStatusNotice";
import { EmptyState } from "@/components/ui/EmptyState";
import { AccountTagsPanel } from "@/components/accounts/AccountTagsPanel";
import { GroupsPanel } from "@/components/accounts/GroupsPanel";
import { TagLibraryPanel } from "@/components/accounts/TagLibraryPanel";
import {
  ApiError,
  addAccount,
  getAccountDetail,
  getAccountResolve,
  getMeBinding,
  rebuildAccount,
  updateAccount,
  type AccountDetail,
  type AccountRole,
  type AccountUpdatePatch,
  type MeBinding,
} from "@/lib/api";

const STORAGE_KEY = "tracklens.accounts.onboarding.v1";
const MAX_REMEMBERED = 8;
const POLL_INTERVAL_MS = 2000;

interface ItemState {
  created?: boolean;
  detail?: AccountDetail;
  error?: string;
  rebuilding?: boolean;
  updating?: boolean;
}

const BUILD_META: Record<string, { label: string; className: string }> = {
  pending: { label: "建档中", className: "bg-amber-50 text-amber-800 ring-amber-600/20" },
  ready: { label: "已建档", className: "bg-emerald-50 text-emerald-700 ring-emerald-600/20" },
  failed: { label: "建档失败", className: "bg-rose-50 text-rose-700 ring-rose-600/20" },
};

const ROLE_OPTIONS: { value: AccountRole; label: string }[] = [
  { value: "me", label: "我的账号" },
  { value: "benchmark", label: "对标" },
  { value: "cross", label: "跨界参考" },
  { value: "observe", label: "观察" },
  { value: "dropped", label: "已弃用" },
];

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const suffix = error.requestId ? ` · request_id=${error.requestId}` : "";
    return `${error.message}（${error.code}）${suffix}`;
  }
  if (error instanceof Error) return error.message;
  return "请求失败，请检查 API 是否可用";
}

function loadRememberedIds(): string[] {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed)
      ? parsed.filter((value): value is string => typeof value === "string").slice(0, MAX_REMEMBERED)
      : [];
  } catch {
    return [];
  }
}

function saveRememberedIds(ids: string[]): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(ids.slice(0, MAX_REMEMBERED)));
  } catch {
    // localStorage 不可用时忽略（仅影响刷新后的回看）
  }
}

function formatCount(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return value.toLocaleString("zh-CN");
}

function formatTime(value: string | null): string {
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

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="meta-label">{label}</dt>
      <dd className="mt-1 text-[15px] font-semibold tabular-nums text-ink">{value}</dd>
    </div>
  );
}

function NoteEditor({
  note,
  disabled,
  onSave,
}: {
  note: string | null;
  disabled?: boolean;
  onSave: (value: string) => Promise<void>;
}) {
  const [value, setValue] = useState(note ?? "");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setValue(note ?? "");
  }, [note]);

  const dirty = (note ?? "") !== value.trim();

  const save = async () => {
    setSaving(true);
    try {
      await onSave(value);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-center">
      <span className="meta-label sm:w-12">备注</span>
      <input
        value={value}
        onChange={(event) => setValue(event.target.value)}
        disabled={disabled || saving}
        maxLength={500}
        placeholder="例如：头部但商单多，参考选题不参考口播"
        aria-label="账号备注"
        className="min-w-0 flex-1 rounded-lg border border-line bg-surface px-3 py-1.5 text-[13px] text-ink outline-none placeholder:text-ink-3 focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-60"
      />
      <button
        type="button"
        className="btn-ghost px-3 py-1.5 text-xs"
        onClick={() => void save()}
        disabled={disabled || saving || !dirty}
      >
        {saving ? "保存中…" : "保存备注"}
      </button>
    </div>
  );
}

function AccountCard({
  id,
  state,
  updating = false,
  tagsVersion = 0,
  onRebuild,
  onRefresh,
  onUpdate,
}: {
  id: string;
  state: ItemState;
  updating?: boolean;
  tagsVersion?: number;
  onRebuild: () => void;
  onRefresh: () => void;
  onUpdate: (patch: AccountUpdatePatch) => Promise<void>;
}) {
  const detail = state.detail;

  if (!detail) {
    return (
      <article className="panel p-5">
        <LoadingBlock rows={2} />
        {state.error ? (
          <div
            role="alert"
            className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-[13px] text-rose-700"
          >
            加载账号信息失败：{state.error}{" "}
            <button type="button" className="font-medium underline" onClick={onRefresh}>
              重新加载
            </button>
          </div>
        ) : (
          <p className="mt-2 text-xs text-ink-3">正在读取账号详情…</p>
        )}
      </article>
    );
  }

  const build = BUILD_META[detail.build_status] ?? BUILD_META.pending;
  const displayName = detail.nickname || (detail.build_status === "pending" ? "建档中…" : "未命名账号");

  return (
    <article className="panel p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          {detail.avatar_url ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={detail.avatar_url}
              alt=""
              className="h-11 w-11 shrink-0 rounded-full border border-line object-cover"
              referrerPolicy="no-referrer"
            />
          ) : (
            <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-brand-soft text-sm font-semibold text-brand-strong">
              {displayName.slice(0, 1)}
            </span>
          )}
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="truncate text-[15px] font-semibold text-ink">{displayName}</h3>
              <span className={clsx("chip ring-1 ring-inset", build.className)}>{build.label}</span>
              {state.created === false ? (
                <span className="chip bg-slate-100 text-ink-2">已存在于号池</span>
              ) : null}
              {detail.role !== "benchmark" ? (
                <span className="chip bg-slate-100 text-ink-2">角色 {detail.role}</span>
              ) : null}
            </div>
            <p className="mt-1 truncate font-mono text-[11px] text-ink-3" title={detail.sec_uid}>
              {detail.sec_uid}
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <Link href={`/accounts/${detail.id}`} className="btn-ghost px-2.5 py-1.5 text-xs">
            画像卡
          </Link>
          <button type="button" className="btn-ghost px-2.5 py-1.5 text-xs" onClick={onRefresh}>
            刷新
          </button>
          {detail.build_status === "failed" ? (
            <button
              type="button"
              className="btn-primary px-3 py-1.5 text-xs"
              onClick={onRebuild}
              disabled={state.rebuilding}
            >
              {state.rebuilding ? "重试中…" : "重试建档"}
            </button>
          ) : null}
        </div>
      </div>

      {state.error ? (
        <div
          role="alert"
          className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-[13px] leading-6 text-rose-700"
        >
          {state.error}
        </div>
      ) : null}

      <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-line pt-3">
        <label className="flex items-center gap-1.5 text-xs text-ink-2">
          角色
          <select
            value={detail.role}
            disabled={updating}
            onChange={(event) => {
              void onUpdate({ role: event.target.value as AccountRole });
            }}
            aria-label="账号角色"
            className="rounded-lg border border-line bg-surface px-2 py-1 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-60"
          >
            {ROLE_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>

        {detail.role !== "dropped" && detail.status === "active" ? (
          <button
            type="button"
            className="btn-ghost px-3 py-1.5 text-xs"
            disabled={updating}
            onClick={() => void onUpdate({ status: "paused" })}
          >
            暂停采集
          </button>
        ) : null}
        {detail.role !== "dropped" && detail.status === "paused" ? (
          <button
            type="button"
            className="btn-primary px-3 py-1.5 text-xs"
            disabled={updating}
            onClick={() => void onUpdate({ status: "active" })}
          >
            恢复采集
          </button>
        ) : null}
        {detail.role === "dropped" ? (
          <span className="text-xs text-ink-3">已弃用：不再生成新的定时任务，历史数据仍保留可查。</span>
        ) : null}
        {detail.status === "login_required" || detail.status === "error" ? (
          <span className="text-xs text-ink-3">
            登录态异常：请在采集器控制台重新登录后恢复采集（T1-F4）。
          </span>
        ) : null}
        {updating ? <span className="text-xs text-ink-3">保存中…</span> : null}
      </div>

      <NoteEditor
        note={detail.note}
        disabled={updating}
        onSave={(value) => onUpdate({ note: value.trim() ? value : null })}
      />

      <AccountTagsPanel accountId={detail.id} refreshKey={tagsVersion} />

      {detail.build_status === "pending" ? (
        <p className="mt-3 text-[13px] leading-6 text-ink-2">
          正在后台拉取账号资料与最近作品（自动刷新，通常数秒完成）…
          {detail.build_error ? ` 最近一次失败：${detail.build_error}` : ""}
        </p>
      ) : null}

      {detail.build_status === "failed" ? (
        <div
          role="alert"
          className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-[13px] leading-6 text-rose-700"
        >
          建档失败：{detail.build_error || "未知原因"}。请检查采集器登录态与任务中心后点击「重试建档」。
        </div>
      ) : null}

      {detail.status !== "active" ? (
        <div className="mt-3">
          <AccountStatusNotice status={detail.status} onResumeHref={`/accounts`} />
        </div>
      ) : null}

      {detail.build_status === "ready" ? (
        <>
          <dl className="mt-4 grid grid-cols-2 gap-3 border-t border-line pt-4 sm:grid-cols-4">
            <Stat label="粉丝" value={formatCount(detail.followers)} />
            <Stat label="获赞" value={formatCount(detail.total_likes)} />
            <Stat label="作品数" value={formatCount(detail.works_count)} />
            <Stat label="抖音号" value={detail.douyin_id || "—"} />
          </dl>
          {detail.bio ? (
            <p className="mt-3 line-clamp-2 text-[13px] leading-6 text-ink-2">简介：{detail.bio}</p>
          ) : null}

          <div className="mt-4 border-t border-line pt-4">
            <h4 className="text-sm font-semibold text-ink">最近作品（{detail.recent_works.length}）</h4>
            {detail.recent_works.length === 0 ? (
              <p className="mt-2 text-[13px] text-ink-3">
                暂未采集到最近作品；可稍后点击「重试建档」重新拉取。
              </p>
            ) : (
              <ul className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-2">
                {detail.recent_works.map((work) => (
                  <li
                    key={work.work_id}
                    className="flex gap-3 rounded-lg border border-line bg-surface-2/50 p-2.5"
                  >
                    {work.cover_url ? (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img
                        src={work.cover_url}
                        alt=""
                        className="h-16 w-12 shrink-0 rounded-md border border-line object-cover"
                        referrerPolicy="no-referrer"
                      />
                    ) : (
                      <span className="flex h-16 w-12 shrink-0 items-center justify-center rounded-md bg-slate-100 text-[10px] text-ink-3">
                        无封面
                      </span>
                    )}
                    <div className="min-w-0 flex-1">
                      <p className="line-clamp-2 text-[13px] leading-5 text-ink" title={work.title ?? undefined}>
                        {work.title || "（无标题）"}
                      </p>
                      <p className="mt-1 text-[11px] text-ink-3">
                        {formatTime(work.publish_time)} · 赞 {formatCount(work.stats.digg)} · 评{" "}
                        {formatCount(work.stats.comment)}
                      </p>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </>
      ) : null}
    </article>
  );
}

export function AccountOnboarding() {
  const [input, setInput] = useState("");
  const [order, setOrder] = useState<string[]>([]);
  const [items, setItems] = useState<Record<string, ItemState>>({});
  const [busy, setBusy] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [resolvingNotice, setResolvingNotice] = useState<string | null>(null);
  const [meBinding, setMeBinding] = useState<MeBinding | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [tagsVersion, setTagsVersion] = useState(0);
  const handleTagLibraryChanged = useCallback(() => setTagsVersion((value) => value + 1), []);

  const refreshOne = useCallback(async (id: string) => {
    try {
      const detail = await getAccountDetail(id);
      setItems((prev) => ({ ...prev, [id]: { ...prev[id], detail, error: undefined } }));
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) {
        setOrder((prev) => {
          const next = prev.filter((value) => value !== id);
          saveRememberedIds(next);
          return next;
        });
        setItems((prev) => {
          const next = { ...prev };
          delete next[id];
          return next;
        });
        return;
      }
      setItems((prev) => ({ ...prev, [id]: { ...prev[id], error: errorMessage(error) } }));
    }
  }, []);

  useEffect(() => {
    const ids = loadRememberedIds();
    if (ids.length === 0) return;
    setOrder(ids);
    for (const id of ids) {
      void refreshOne(id);
    }
  }, [refreshOne]);

  useEffect(() => {
    void (async () => {
      try {
        setMeBinding(await getMeBinding());
      } catch {
        // 仅用于提示，失败不阻断页面
      }
    })();
  }, []);

  const pendingKey = order
    .filter((id) => {
      const detail = items[id]?.detail;
      return !detail || detail.build_status === "pending";
    })
    .join(",");

  useEffect(() => {
    if (!pendingKey) return;
    const ids = pendingKey.split(",");
    const timer = window.setInterval(() => {
      for (const id of ids) {
        void refreshOne(id);
      }
    }, POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [pendingKey, refreshOne]);

  const rememberAccount = useCallback((accountId: string, created: boolean) => {
    setOrder((prev) => {
      const next = [accountId, ...prev.filter((value) => value !== accountId)].slice(0, MAX_REMEMBERED);
      saveRememberedIds(next);
      return next;
    });
    setItems((prev) => ({
      ...prev,
      [accountId]: { ...prev[accountId], created },
    }));
  }, []);

  const pollResolve = useCallback(
    async (resolveId: string) => {
      const maxAttempts = 45;
      for (let attempt = 0; attempt < maxAttempts; attempt += 1) {
        await new Promise((resolve) => window.setTimeout(resolve, 1500));
        try {
          const state = await getAccountResolve(resolveId);
          if (state.status === "succeeded" && state.account) {
            setResolvingNotice(null);
            rememberAccount(state.account.id, state.created);
            await refreshOne(state.account.id);
            setNotice(`链接解析完成，已${state.created ? "创建账号并" : "复用已有账号，已"}开始后台建档。`);
            return;
          }
          if (state.status === "failed") {
            setResolvingNotice(null);
            setSubmitError(
              `链接解析失败：${state.error_message || "请打开链接后粘贴最终主页链接（含 /user/）"}`,
            );
            return;
          }
        } catch (error) {
          setResolvingNotice(null);
          setSubmitError(errorMessage(error));
          return;
        }
      }
      setResolvingNotice(null);
      setSubmitError("链接解析仍在后台进行，请稍后刷新页面查看；也可直接粘贴最终主页链接。");
    },
    [refreshOne, rememberAccount],
  );

  const submit = useCallback(
    async (raw: string) => {
      const text = raw.trim();
      if (!text || busy) return;
      setBusy(true);
      setSubmitError(null);
      try {
        const result = await addAccount(text);
        if (result.status === "resolving" && result.resolve_id) {
          setInput("");
          setResolvingNotice("短链/分享口令已提交后台解析，解析完成后会自动加入列表并开始建档…");
          setNotice(null);
          void pollResolve(result.resolve_id);
          return;
        }
        if (!result.account) {
          throw new Error("账号添加响应缺少账号信息");
        }
        setInput("");
        rememberAccount(result.account.id, result.created);
        await refreshOne(result.account.id);
      } catch (error) {
        setSubmitError(errorMessage(error));
      } finally {
        setBusy(false);
      }
    },
    [busy, refreshOne, rememberAccount, pollResolve],
  );

  const handlePaste = (event: ClipboardEvent<HTMLInputElement>) => {
    const text = event.clipboardData.getData("text");
    if (!text.trim()) return;
    event.preventDefault();
    setInput(text);
    void submit(text);
  };

  const rebuild = async (id: string) => {
    setItems((prev) => ({ ...prev, [id]: { ...prev[id], rebuilding: true, error: undefined } }));
    try {
      await rebuildAccount(id);
      await refreshOne(id);
    } catch (error) {
      setItems((prev) => ({ ...prev, [id]: { ...prev[id], error: errorMessage(error) } }));
    } finally {
      setItems((prev) => ({ ...prev, [id]: { ...prev[id], rebuilding: false } }));
    }
  };

  const updateOne = useCallback(
    async (id: string, patch: AccountUpdatePatch) => {
      setItems((prev) => ({ ...prev, [id]: { ...prev[id], updating: true, error: undefined } }));
      try {
        const result = await updateAccount(id, patch);
        setMeBinding({ me_account_id: result.me_account_id, hint: result.hint });
        if (result.previous_me_account_id) {
          setNotice(
            `已将原「我的账号」自动改为对标（${result.previous_me_account_id.slice(0, 8)}…）。`,
          );
        } else if (patch.role === "me") {
          setNotice("已设为「我的账号」。");
        } else {
          setNotice(null);
        }
        await refreshOne(id);
      } catch (error) {
        setItems((prev) => ({
          ...prev,
          [id]: { ...prev[id], updating: false, error: errorMessage(error) },
        }));
        return;
      }
      setItems((prev) => ({ ...prev, [id]: { ...prev[id], updating: false } }));
    },
    [refreshOne],
  );

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-5">
      <section className="panel p-6">
        <div className="flex flex-wrap items-center gap-2">
          <span className="chip bg-brand-soft text-brand-strong">模块 T2</span>
          <span className="chip bg-emerald-50 text-emerald-700">能力规格 account-library</span>
          <span className="chip bg-slate-100 text-ink-2">入口任务 T2-F1</span>
        </div>
        <h2 className="mt-4 text-xl font-semibold tracking-tight text-ink">账号池 · 添加与自动建档</h2>
        <p className="mt-2 max-w-3xl text-sm leading-6 text-ink-2">
          粘贴抖音主页链接、分享口令或 sec_uid（粘贴后自动提交）。系统会创建「待建档」账号并交给后台任务采集资料与最近 10
          条作品，通常数秒完成；建档失败可在卡片上查看原因并重试。
        </p>
        <form
          className="mt-4 flex flex-col gap-2 sm:flex-row"
          onSubmit={(event) => {
            event.preventDefault();
            void submit(input);
          }}
        >
          <input
            value={input}
            onChange={(event) => setInput(event.target.value)}
            onPaste={handlePaste}
            disabled={busy}
            placeholder="例如 https://www.douyin.com/user/MS4wLjABAAAA... 或分享口令"
            aria-label="抖音账号链接或 sec_uid"
            className="min-w-0 flex-1 rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink outline-none placeholder:text-ink-3 focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-60"
          />
          <button type="submit" className="btn-primary" disabled={busy || !input.trim()}>
            {busy ? "提交中…" : "添加并建档"}
          </button>
        </form>
        {submitError ? (
          <div
            role="alert"
            className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-[13px] text-rose-700"
          >
            {submitError}
          </div>
        ) : null}
        {resolvingNotice ? (
          <div
            role="status"
            className="mt-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[13px] leading-6 text-amber-800"
          >
            {resolvingNotice}
          </div>
        ) : null}
        {meBinding?.hint ? (
          <div className="mt-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[13px] leading-6 text-amber-800">
            {meBinding.hint}
          </div>
        ) : meBinding?.me_account_id ? (
          <p className="mt-3 text-xs text-ink-3">
            当前「我的账号」：
            <span className="font-mono">{meBinding.me_account_id.slice(0, 8)}…</span>
          </p>
        ) : null}
        {notice ? (
          <div
            role="status"
            className="mt-2 rounded-lg border border-brand/20 bg-brand-soft px-3 py-2 text-[13px] leading-6 text-brand-strong"
          >
            {notice}
          </div>
        ) : null}
        <p className="mt-2 text-xs text-ink-3">
          提示：短链或分享口令会提交后台任务异步解析（不阻塞页面），解析完成后自动加入列表并建档；解析失败时请打开链接后粘贴最终主页链接（含 /user/）。角色改为「已弃用」后不再生成新的定时任务，历史数据保留；「我的账号」支持多账号矩阵切换。
        </p>
      </section>

      {order.length === 0 ? (
        <EmptyState
          icon="accounts"
          title="还没有添加账号"
          description="在上方粘贴一个抖音主页链接或 sec_uid，系统会自动创建账号并完成后台建档，随后展示资料与最近作品。"
          note="完整账号池列表、标签、分组与批量操作将在 T2-F2–T2-F6 提供。"
        />
      ) : (
        <section className="flex flex-col gap-4" aria-live="polite">
          {order.map((id) => (
            <AccountCard
              key={id}
              id={id}
              state={items[id] ?? {}}
              updating={Boolean(items[id]?.updating)}
              tagsVersion={tagsVersion}
              onRebuild={() => void rebuild(id)}
              onRefresh={() => void refreshOne(id)}
              onUpdate={(patch) => updateOne(id, patch)}
            />
          ))}
        </section>
      )}

      <TagLibraryPanel onChanged={handleTagLibraryChanged} />

      <GroupsPanel />
    </div>
  );
}
