"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import clsx from "clsx";
import {
  ApiError,
  CONTENT_FORMS,
  attachAccountTag,
  classifyAccountForm,
  confirmAccountTag,
  detachAccountTag,
  getAccountTags,
  listTags,
  recomputeAccountTags,
  setAccountForm,
  type AccountTag,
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

const CATEGORY_STYLE: Record<string, string> = {
  量级: "bg-blue-50 text-blue-700 ring-blue-600/20",
  更新频率: "bg-emerald-50 text-emerald-700 ring-emerald-600/20",
  爆款率: "bg-amber-50 text-amber-800 ring-amber-600/20",
  内容形式: "bg-violet-50 text-violet-700 ring-violet-600/20",
};

function formFromTagName(name: string): string {
  return name.startsWith("内容形式·") ? name.slice("内容形式·".length) : name;
}

export function AccountTagsPanel({ accountId, refreshKey = 0 }: { accountId: string; refreshKey?: number }) {
  const [tags, setTags] = useState<AccountTag[] | null>(null);
  const [library, setLibrary] = useState<TagItem[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [tagToAdd, setTagToAdd] = useState("");
  const [formValue, setFormValue] = useState("");

  const load = useCallback(async () => {
    try {
      const [accountTags, tagLibrary] = await Promise.all([getAccountTags(accountId), listTags()]);
      setTags(accountTags.items);
      setLibrary(tagLibrary.items);
      const confirmedForm = accountTags.items.find((tag) => tag.category === "内容形式" && tag.confirmed);
      setFormValue(confirmedForm ? formFromTagName(confirmedForm.name) : "");
      setError(null);
    } catch (err) {
      setError(errorMessage(err));
    }
  }, [accountId]);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  const customLibrary = useMemo(
    () => library.filter((tag) => tag.kind === "custom"),
    [library],
  );
  const attachedIds = useMemo(() => new Set((tags ?? []).map((tag) => tag.id)), [tags]);
  const addableCustom = useMemo(
    () => customLibrary.filter((tag) => !attachedIds.has(tag.id)),
    [customLibrary, attachedIds],
  );

  const run = useCallback(
    async (action: () => Promise<void>) => {
      setBusy(true);
      setError(null);
      try {
        await action();
      } catch (err) {
        setError(errorMessage(err));
      } finally {
        setBusy(false);
      }
    },
    [],
  );

  const handleRecompute = () =>
    run(async () => {
      const result = await recomputeAccountTags(accountId);
      setNotice(
        `已重算系统标签：近 30 天 ${result.posts_30d} 条作品（周均 ${result.weekly_posts}），` +
          (result.burst_rate === null
            ? "爆款样本不足"
            : `爆款率 ${Math.round(result.burst_rate * 1000) / 10}%`),
      );
      await load();
    });

  const handleAdd = () =>
    run(async () => {
      if (!tagToAdd) return;
      const result = await attachAccountTag(accountId, tagToAdd);
      setNotice(`已添加自定义标签「${result.name}」`);
      setTagToAdd("");
      await load();
    });

  const handleRemove = (tag: AccountTag) =>
    run(async () => {
      await detachAccountTag(accountId, tag.id);
      setNotice(`已移除标签「${tag.name}」`);
      await load();
    });

  const handleConfirm = (tag: AccountTag) =>
    run(async () => {
      await confirmAccountTag(accountId, tag.id);
      setNotice(`已确认内容形式「${formFromTagName(tag.name)}」`);
      await load();
    });

  const handleClassify = () =>
    run(async () => {
      const result = await classifyAccountForm(accountId);
      const pct = Math.round(result.confidence * 100);
      setNotice(
        `AI 初判内容形式：${result.suggested_form}（置信度 ${pct}%${result.low_confidence ? "，低置信度" : ""}）` +
          (result.needs_confirmation ? "，请在下方确认或改选。" : "，与已确认形式一致。"),
      );
      await load();
    });

  const handleSetForm = () =>
    run(async () => {
      if (!formValue) return;
      await setAccountForm(accountId, formValue);
      setNotice(`已手动设置内容形式为「${formValue}」（后续 AI 初判仅作建议，不覆盖人工选择）`);
      await load();
    });

  const formTags = (tags ?? []).filter((tag) => tag.category === "内容形式");
  const pendingForm = formTags.find((tag) => !tag.confirmed);
  const confirmedForm = formTags.find((tag) => tag.confirmed);
  const otherTags = (tags ?? []).filter((tag) => tag.category !== "内容形式");

  const chipClass = (tag: AccountTag) =>
    clsx(
      "chip ring-1 ring-inset",
      CATEGORY_STYLE[tag.category ?? ""] ?? "bg-slate-100 text-ink-2 ring-slate-300/60",
    );

  return (
    <div className="mt-4 border-t border-line pt-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="text-sm font-semibold text-ink">标签</h4>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            className="btn-ghost px-2.5 py-1.5 text-xs"
            disabled={busy}
            onClick={() => void handleRecompute()}
          >
            重算系统标签
          </button>
          <button
            type="button"
            className="btn-ghost px-2.5 py-1.5 text-xs"
            disabled={busy}
            onClick={() => void handleClassify()}
          >
            {busy ? "处理中…" : "AI 初判内容形式"}
          </button>
        </div>
      </div>

      {error ? (
        <div
          role="alert"
          className="mt-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-[13px] leading-6 text-rose-700"
        >
          {error}
        </div>
      ) : null}
      {notice ? (
        <div
          role="status"
          className="mt-2 rounded-lg border border-brand/20 bg-brand-soft px-3 py-2 text-[13px] leading-6 text-brand-strong"
        >
          {notice}
        </div>
      ) : null}

      {tags === null ? (
        <p className="mt-2 text-xs text-ink-3">正在读取标签…</p>
      ) : (
        <>
          <div className="mt-3 flex flex-wrap items-center gap-1.5">
            {otherTags.length === 0 && formTags.length === 0 ? (
              <span className="text-xs text-ink-3">暂无标签，可点击「重算系统标签」或添加自定义标签。</span>
            ) : null}
            {otherTags.map((tag) => (
              <span key={tag.id} className={chipClass(tag)} title={tag.confidence ? `置信度 ${tag.confidence}` : undefined}>
                {tag.name}
                {tag.kind === "custom" ? (
                  <button
                    type="button"
                    aria-label={`移除标签 ${tag.name}`}
                    className="ml-1 text-ink-3 hover:text-rose-600 disabled:opacity-50"
                    disabled={busy}
                    onClick={() => void handleRemove(tag)}
                  >
                    ×
                  </button>
                ) : null}
              </span>
            ))}
            {confirmedForm ? (
              <span className={chipClass(confirmedForm)} title={`来源：${confirmedForm.source === "manual" ? "人工设置" : "AI 初判已确认"}`}>
                {confirmedForm.name}
              </span>
            ) : null}
          </div>

          {pendingForm ? (
            <div className="mt-3 flex flex-wrap items-center gap-2 rounded-lg border border-violet-200 bg-violet-50 px-3 py-2 text-[13px] text-violet-800">
              <span>
                AI 建议：<strong>{pendingForm.name}</strong>
                {pendingForm.confidence !== null
                  ? `（置信度 ${Math.round(pendingForm.confidence * 100)}%${pendingForm.confidence < 0.6 ? "，建议人工核对" : ""}）`
                  : ""}
              </span>
              <button
                type="button"
                className="btn-primary px-2.5 py-1 text-xs"
                disabled={busy}
                onClick={() => void handleConfirm(pendingForm)}
              >
                确认内容形式
              </button>
              <button
                type="button"
                className="btn-ghost px-2.5 py-1 text-xs"
                disabled={busy}
                onClick={() => void handleRemove(pendingForm)}
              >
                忽略建议
              </button>
            </div>
          ) : null}

          <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-center">
            <label className="flex min-w-0 flex-1 items-center gap-1.5 text-xs text-ink-2">
              <span className="shrink-0">自定义标签</span>
              <select
                value={tagToAdd}
                disabled={busy || addableCustom.length === 0}
                onChange={(event) => setTagToAdd(event.target.value)}
                aria-label="选择要添加的自定义标签"
                className="min-w-0 flex-1 rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-60"
              >
                <option value="">
                  {addableCustom.length === 0 ? "（暂无可添加的自定义标签，先在下方标签库创建）" : "选择标签…"}
                </option>
                {addableCustom.map((tag) => (
                  <option key={tag.id} value={tag.id}>
                    {tag.name}
                    {tag.category ? ` · ${tag.category}` : ""}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              className="btn-ghost px-3 py-1.5 text-xs"
              disabled={busy || !tagToAdd}
              onClick={() => void handleAdd()}
            >
              添加标签
            </button>
          </div>

          <div className="mt-2 flex flex-col gap-2 sm:flex-row sm:items-center">
            <label className="flex min-w-0 flex-1 items-center gap-1.5 text-xs text-ink-2">
              <span className="shrink-0">内容形式</span>
              <select
                value={formValue}
                disabled={busy}
                onChange={(event) => setFormValue(event.target.value)}
                aria-label="手动设置内容形式"
                className="min-w-0 flex-1 rounded-lg border border-line bg-surface px-2 py-1.5 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-60"
              >
                <option value="">未设置（选择后点击右侧保存）</option>
                {CONTENT_FORMS.map((form) => (
                  <option key={form} value={form}>
                    {form}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              className="btn-ghost px-3 py-1.5 text-xs"
              disabled={busy || !formValue || formValue === (confirmedForm ? formFromTagName(confirmedForm.name) : "")}
              onClick={() => void handleSetForm()}
            >
              保存内容形式
            </button>
          </div>
        </>
      )}
    </div>
  );
}
