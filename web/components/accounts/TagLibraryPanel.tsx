"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError, createTag, deleteTag, listTags, mergeTag, updateTag, type TagItem } from "@/lib/api";

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const suffix = error.requestId ? ` · request_id=${error.requestId}` : "";
    return `${error.message}（${error.code}）${suffix}`;
  }
  if (error instanceof Error) return error.message;
  return "请求失败，请检查 API 是否可用";
}

const SYSTEM_CATEGORIES = ["量级", "更新频率", "爆款率", "内容形式"];

export function TagLibraryPanel({ onChanged }: { onChanged?: () => void }) {
  const [tags, setTags] = useState<TagItem[] | null>(null);
  const [name, setName] = useState("");
  const [category, setCategory] = useState("");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingName, setEditingName] = useState("");
  const [mergeSource, setMergeSource] = useState("");
  const [mergeTarget, setMergeTarget] = useState("");

  const load = useCallback(async () => {
    try {
      const result = await listTags();
      setTags(result.items);
      setError(null);
    } catch (err) {
      setError(errorMessage(err));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const systemTags = useMemo(() => (tags ?? []).filter((tag) => tag.kind === "system"), [tags]);
  const customTags = useMemo(() => (tags ?? []).filter((tag) => tag.kind === "custom"), [tags]);

  const run = useCallback(
    async (action: () => Promise<void>) => {
      setBusy(true);
      setError(null);
      try {
        await action();
        await load();
        onChanged?.();
      } catch (err) {
        setError(errorMessage(err));
      } finally {
        setBusy(false);
      }
    },
    [load, onChanged],
  );

  const handleCreate = () =>
    run(async () => {
      const cleaned = name.trim();
      if (!cleaned) return;
      const created = await createTag({
        name: cleaned,
        category: category.trim() || null,
        description: description.trim() || null,
      });
      setNotice(`已创建自定义标签「${created.name}」`);
      setName("");
      setCategory("");
      setDescription("");
    });

  const handleRename = (tag: TagItem) =>
    run(async () => {
      const cleaned = editingName.trim();
      if (!cleaned || cleaned === tag.name) {
        setEditingId(null);
        return;
      }
      await updateTag(tag.id, { name: cleaned });
      setNotice(`已重命名为「${cleaned}」`);
      setEditingId(null);
    });

  const handleDelete = (tag: TagItem) => {
    if (typeof window !== "undefined") {
      const confirmed = window.confirm(
        `删除标签「${tag.name}」？将解除它与 ${tag.account_count} 个账号的关联，账号与作品数据不会删除。`,
      );
      if (!confirmed) return;
    }
    void run(async () => {
      const result = await deleteTag(tag.id);
      setNotice(`已删除标签「${tag.name}」，解除 ${result.affected_accounts} 个账号关联（账号均保留）`);
      if (mergeSource === tag.id) setMergeSource("");
      if (mergeTarget === tag.id) setMergeTarget("");
    });
  };

  const handleMerge = () => {
    const source = customTags.find((tag) => tag.id === mergeSource);
    const target = customTags.find((tag) => tag.id === mergeTarget);
    if (!source || !target) return;
    if (typeof window !== "undefined") {
      const confirmed = window.confirm(`将「${source.name}」合并到「${target.name}」？原标签将被删除，账号引用转移到目标标签。`);
      if (!confirmed) return;
    }
    void run(async () => {
      const result = await mergeTag(source.id, target.id);
      setNotice(`已将「${source.name}」合并到「${target.name}」，转移 ${result.moved_accounts} 条账号引用`);
      setMergeSource("");
      setMergeTarget("");
    });
  };

  return (
    <section className="panel p-6">
      <div className="flex flex-wrap items-center gap-2">
        <span className="chip bg-brand-soft text-brand-strong">T2-F3</span>
        <h3 className="text-base font-semibold text-ink">标签库管理</h3>
      </div>
      <p className="mt-2 text-sm leading-6 text-ink-2">
        系统标签（量级 / 更新频率 / 爆款率 / 内容形式）由系统自动维护，不可修改或删除；自定义标签可创建、重命名、删除与合并，删除或合并只影响标签关联，不会删除账号与作品。
      </p>

      {error ? (
        <div
          role="alert"
          className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-[13px] leading-6 text-rose-700"
        >
          {error}
        </div>
      ) : null}
      {notice ? (
        <div
          role="status"
          className="mt-3 rounded-lg border border-brand/20 bg-brand-soft px-3 py-2 text-[13px] leading-6 text-brand-strong"
        >
          {notice}
        </div>
      ) : null}

      <form
        className="mt-4 flex flex-col gap-2 sm:flex-row sm:items-center"
        onSubmit={(event) => {
          event.preventDefault();
          void handleCreate();
        }}
      >
        <input
          value={name}
          onChange={(event) => setName(event.target.value)}
          disabled={busy}
          maxLength={30}
          placeholder="新自定义标签名称，如：家装赛道 / 低粉爆款型"
          aria-label="新自定义标签名称"
          className="min-w-0 flex-1 rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink outline-none placeholder:text-ink-3 focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-60"
        />
        <input
          value={category}
          onChange={(event) => setCategory(event.target.value)}
          disabled={busy}
          maxLength={20}
          placeholder="分类（可选），如：赛道"
          aria-label="自定义标签分类"
          className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink outline-none placeholder:text-ink-3 focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-60 sm:w-44"
        />
        <input
          value={description}
          onChange={(event) => setDescription(event.target.value)}
          disabled={busy}
          maxLength={200}
          placeholder="说明（可选）"
          aria-label="自定义标签说明"
          className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink outline-none placeholder:text-ink-3 focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-60 sm:w-52"
        />
        <button type="submit" className="btn-primary" disabled={busy || !name.trim()}>
          {busy ? "处理中…" : "创建标签"}
        </button>
      </form>

      {tags === null ? (
        <p className="mt-4 text-xs text-ink-3">正在读取标签库…</p>
      ) : (
        <>
          <div className="mt-5">
            <h4 className="text-sm font-semibold text-ink">自定义标签（{customTags.length}）</h4>
            {customTags.length === 0 ? (
              <p className="mt-2 text-xs text-ink-3">还没有自定义标签，可在上方创建。</p>
            ) : (
              <ul className="mt-3 divide-y divide-line rounded-lg border border-line">
                {customTags.map((tag) => (
                  <li key={tag.id} className="flex flex-wrap items-center gap-2 px-3 py-2.5 text-[13px]">
                    {editingId === tag.id ? (
                      <>
                        <input
                          value={editingName}
                          onChange={(event) => setEditingName(event.target.value)}
                          maxLength={30}
                          aria-label={`重命名标签 ${tag.name}`}
                          className="min-w-0 flex-1 rounded-lg border border-line bg-surface px-2 py-1 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
                        />
                        <button
                          type="button"
                          className="btn-primary px-2.5 py-1 text-xs"
                          disabled={busy}
                          onClick={() => void handleRename(tag)}
                        >
                          保存
                        </button>
                        <button
                          type="button"
                          className="btn-ghost px-2.5 py-1 text-xs"
                          disabled={busy}
                          onClick={() => setEditingId(null)}
                        >
                          取消
                        </button>
                      </>
                    ) : (
                      <>
                        <span className="font-medium text-ink">{tag.name}</span>
                        {tag.category ? <span className="chip bg-slate-100 text-ink-2">{tag.category}</span> : null}
                        <span className="text-xs text-ink-3">
                          账号 {tag.account_count}
                          {tag.pending_count > 0 ? `（待确认 ${tag.pending_count}）` : ""}
                        </span>
                        <span className="ml-auto flex items-center gap-1.5">
                          <button
                            type="button"
                            className="btn-ghost px-2.5 py-1 text-xs"
                            disabled={busy}
                            onClick={() => {
                              setEditingId(tag.id);
                              setEditingName(tag.name);
                            }}
                          >
                            重命名
                          </button>
                          <button
                            type="button"
                            className="btn-ghost px-2.5 py-1 text-xs text-rose-700"
                            disabled={busy}
                            onClick={() => handleDelete(tag)}
                          >
                            删除
                          </button>
                        </span>
                      </>
                    )}
                  </li>
                ))}
              </ul>
            )}

            {customTags.length >= 2 ? (
              <div className="mt-3 flex flex-col gap-2 rounded-lg border border-line bg-surface-2/40 p-3 sm:flex-row sm:items-center">
                <span className="text-xs font-medium text-ink-2">合并标签</span>
                <select
                  value={mergeSource}
                  disabled={busy}
                  onChange={(event) => setMergeSource(event.target.value)}
                  aria-label="选择被合并的标签"
                  className="min-w-0 flex-1 rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-60"
                >
                  <option value="">被合并（将删除）…</option>
                  {customTags
                    .filter((tag) => tag.id !== mergeTarget)
                    .map((tag) => (
                      <option key={tag.id} value={tag.id}>
                        {tag.name}（{tag.account_count}）
                      </option>
                    ))}
                </select>
                <span className="text-xs text-ink-3">→</span>
                <select
                  value={mergeTarget}
                  disabled={busy}
                  onChange={(event) => setMergeTarget(event.target.value)}
                  aria-label="选择合并到的目标标签"
                  className="min-w-0 flex-1 rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-60"
                >
                  <option value="">合并到（保留）…</option>
                  {customTags
                    .filter((tag) => tag.id !== mergeSource)
                    .map((tag) => (
                      <option key={tag.id} value={tag.id}>
                        {tag.name}（{tag.account_count}）
                      </option>
                    ))}
                </select>
                <button
                  type="button"
                  className="btn-ghost px-3 py-1.5 text-xs"
                  disabled={busy || !mergeSource || !mergeTarget}
                  onClick={handleMerge}
                >
                  合并
                </button>
              </div>
            ) : null}
          </div>

          <div className="mt-5">
            <h4 className="text-sm font-semibold text-ink">系统标签（{systemTags.length}，只读）</h4>
            <div className="mt-3 flex flex-col gap-2">
              {SYSTEM_CATEGORIES.map((cat) => {
                const group = systemTags.filter((tag) => tag.category === cat);
                if (group.length === 0) return null;
                return (
                  <div key={cat} className="flex flex-wrap items-center gap-1.5">
                    <span className="w-16 shrink-0 text-xs text-ink-3">{cat}</span>
                    {group.map((tag) => (
                      <span
                        key={tag.id}
                        className="chip bg-slate-100 text-ink-2"
                        title={`${tag.description ?? ""}（当前账号数 ${tag.account_count}）`}
                      >
                        {tag.name.replace(`${cat}·`, "")}
                        <span className="ml-1 text-[10px] text-ink-3">{tag.account_count}</span>
                      </span>
                    ))}
                  </div>
                );
              })}
            </div>
          </div>
        </>
      )}
    </section>
  );
}
