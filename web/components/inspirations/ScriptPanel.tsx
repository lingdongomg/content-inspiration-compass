"use client";

import { useCallback, useEffect, useState } from "react";
import clsx from "clsx";
import { ApiError, generateTopicScript, getTopicScript, saveTopicScript, type TopicScript, type TopicScriptDraft } from "@/lib/api";
import { errorMessage, formatDateTime } from "@/lib/format";

const INPUT_CLS =
  "w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink placeholder:text-ink-3 outline-none transition-colors focus:border-brand focus:ring-2 focus:ring-brand-ring";

const SCRIPT_STATUS_LABEL: Record<string, string> = {
  none: "未生成",
  draft: "AI 草稿",
  edited: "已人工编辑",
  final: "终稿",
};

interface OutlineRow {
  part: string;
  content: string;
}

interface EditState {
  hooksText: string;
  outline: OutlineRow[];
  script: string;
  titlesText: string;
  notesText: string;
}

function splitLines(text: string): string[] {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
}

function draftToEditState(draft: TopicScriptDraft): EditState {
  return {
    hooksText: draft.hooks.join("\n"),
    outline: draft.outline.map((item) => ({ part: item.part, content: item.content })),
    script: draft.script,
    titlesText: draft.title_variants.join("\n"),
    notesText: draft.shooting_notes.join("\n"),
  };
}

export function ScriptPanel({ topicId }: { topicId: string }) {
  const [script, setScript] = useState<TopicScript | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [requirements, setRequirements] = useState("");
  const [duration, setDuration] = useState("");
  const [generating, setGenerating] = useState(false);
  const [needsConfirm, setNeedsConfirm] = useState(false);
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState<EditState | null>(null);
  const [notice, setNotice] = useState<{ text: string; tone: "ok" | "error" } | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await getTopicScript(topicId);
      setScript(result);
      setRequirements(result.requirements ?? "");
      setDuration(result.duration_sec ? String(result.duration_sec) : "");
      setEditing(null);
      setNeedsConfirm(false);
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }, [topicId]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleGenerate = useCallback(
    async (confirm: boolean) => {
      if (generating) return;
      setGenerating(true);
      setNotice(null);
      try {
        const durationValue = duration.trim() === "" ? null : Number(duration);
        const result = await generateTopicScript(topicId, {
          requirements: requirements.trim() || undefined,
          duration_sec: Number.isFinite(durationValue as number) ? durationValue : null,
          confirm,
        });
        setScript(result);
        setEditing(null);
        setNeedsConfirm(false);
        setNotice({ text: "脚本大纲已生成", tone: "ok" });
      } catch (err) {
        const apiError = err instanceof ApiError ? err : null;
        const code = apiError?.code;
        if (code === "SCRIPT_OVERWRITE_CONFIRM") {
          setNeedsConfirm(true);
          setNotice({ text: "当前草稿已被人工编辑，重新生成会覆盖你的修改；请确认后再继续。", tone: "error" });
        } else if (code === "LLM_NOT_CONFIGURED") {
          setNotice({ text: "未配置 LLM：请先在 .env 中填写 LLM_API_KEY 后重启服务再试。", tone: "error" });
        } else if (code === "LLM_BUDGET_EXCEEDED") {
          setNotice({ text: `今日 LLM 预算已用尽：${errorMessage(err)}`, tone: "error" });
        } else {
          setNotice({ text: `生成失败：${errorMessage(err)}`, tone: "error" });
        }
      } finally {
        setGenerating(false);
      }
    },
    [duration, generating, requirements, topicId],
  );

  const handleSave = useCallback(async () => {
    if (!editing || saving) return;
    setSaving(true);
    setNotice(null);
    try {
      const draft: TopicScriptDraft = {
        hooks: splitLines(editing.hooksText),
        outline: editing.outline
          .map((row) => ({ part: row.part.trim(), content: row.content.trim() }))
          .filter((row) => row.part || row.content),
        script: editing.script.trim(),
        title_variants: splitLines(editing.titlesText),
        shooting_notes: splitLines(editing.notesText),
      };
      const result = await saveTopicScript(topicId, draft);
      setScript(result);
      setEditing(null);
      setNotice({ text: "修改已保存", tone: "ok" });
    } catch (err) {
      setNotice({ text: `保存失败：${errorMessage(err)}`, tone: "error" });
    } finally {
      setSaving(false);
    }
  }, [editing, saving, topicId]);

  const copyText = useCallback(async (label: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setNotice({ text: `${label}已复制到剪贴板`, tone: "ok" });
    } catch {
      setNotice({ text: "复制失败，请手动选择文本复制", tone: "error" });
    }
  }, []);

  const draft = script?.draft ?? null;

  return (
    <section className="rounded-xl border border-line bg-surface-2/60 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-xs font-semibold text-ink">AI 脚本大纲</h3>
          {script ? (
            <span
              className={clsx(
                "rounded-full border px-2 py-0.5 text-[10px]",
                script.status === "edited"
                  ? "border-amber-200 bg-amber-50 text-amber-700"
                  : script.status === "draft"
                    ? "border-brand/30 bg-brand-soft text-brand-strong"
                    : "border-line bg-slate-50 text-ink-2",
              )}
            >
              {SCRIPT_STATUS_LABEL[script.status] ?? script.status}
            </span>
          ) : null}
          {script?.model ? <span className="text-[11px] text-ink-3">{script.model}</span> : null}
          {script?.prompt_version ? <span className="text-[11px] text-ink-3">· {script.prompt_version}</span> : null}
          {script?.generated_at ? <span className="text-[11px] text-ink-3">· 生成于 {formatDateTime(script.generated_at)}</span> : null}
        </div>
        {draft && !editing ? (
          <div className="flex flex-wrap gap-1.5">
            <button
              type="button"
              onClick={() => void copyText("口播稿", draft.script)}
              className="rounded-lg border border-line bg-surface px-2.5 py-1 text-[11px] text-ink-2 hover:border-brand hover:text-brand"
            >
              复制口播稿
            </button>
            <button
              type="button"
              onClick={() => {
                setEditing(draftToEditState(draft));
                setNotice(null);
                setNeedsConfirm(false);
              }}
              className="rounded-lg border border-line bg-surface px-2.5 py-1 text-[11px] text-ink-2 hover:border-brand hover:text-brand"
            >
              编辑脚本
            </button>
          </div>
        ) : null}
      </div>

      {loading ? (
        <p className="mt-2 text-[11px] text-ink-3">正在加载脚本草稿…</p>
      ) : error ? (
        <div className="mt-2 flex items-center gap-2 text-[11px] text-rose-700">
          <span>加载脚本失败：{errorMessage(error)}</span>
          <button type="button" onClick={() => void load()} className="underline">
            重试
          </button>
        </div>
      ) : (
        <>
          <div className="mt-2.5 grid gap-2 md:grid-cols-[1fr_120px_auto]">
            <textarea
              value={requirements}
              onChange={(event) => setRequirements(event.target.value)}
              rows={2}
              maxLength={2000}
              disabled={generating}
              placeholder="补充要求（可选）：语气、切入角度、必须提到的点、不要出现的内容…"
              className={clsx(INPUT_CLS, "resize-y text-xs")}
            />
            <label className="flex flex-col gap-1 text-[11px] text-ink-3">
              目标时长（秒）
              <input
                type="number"
                min={15}
                max={600}
                value={duration}
                onChange={(event) => setDuration(event.target.value)}
                disabled={generating}
                placeholder="60"
                className={clsx(INPUT_CLS, "py-1.5 text-xs")}
              />
            </label>
            <div className="flex flex-col justify-end gap-1.5">
              <button
                type="button"
                disabled={generating}
                onClick={() => void handleGenerate(false)}
                className="rounded-lg bg-brand px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50"
              >
                {generating ? "生成中…" : draft ? "重新生成" : "生成脚本"}
              </button>
            </div>
          </div>

          {needsConfirm ? (
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50/80 px-3 py-2 text-[11px] text-amber-800">
              <span>该选题已有你手动编辑的脚本，重新生成会覆盖当前草稿（AI 原始输出记录会更新）。</span>
              <div className="flex gap-1.5">
                <button
                  type="button"
                  disabled={generating}
                  onClick={() => void handleGenerate(true)}
                  className="rounded-lg bg-amber-600 px-2.5 py-1 text-[11px] font-medium text-white disabled:opacity-50"
                >
                  {generating ? "生成中…" : "确认覆盖并重新生成"}
                </button>
                <button
                  type="button"
                  disabled={generating}
                  onClick={() => setNeedsConfirm(false)}
                  className="rounded-lg border border-amber-300 bg-white px-2.5 py-1 text-[11px] text-amber-800"
                >
                  取消
                </button>
              </div>
            </div>
          ) : null}

          {notice ? (
            <div
              className={clsx(
                "mt-2 rounded-lg border px-3 py-1.5 text-[11px]",
                notice.tone === "error"
                  ? "border-rose-200 bg-rose-50/70 text-rose-700"
                  : "border-brand/30 bg-brand-soft/50 text-brand-strong",
              )}
            >
              {notice.text}
            </div>
          ) : null}

          {editing ? (
            <div className="mt-3 space-y-3">
              <label className="block text-xs text-ink-2">
                钩子（每行 1 条，最多 6 条）
                <textarea
                  value={editing.hooksText}
                  onChange={(event) => setEditing({ ...editing, hooksText: event.target.value })}
                  rows={4}
                  className={clsx(INPUT_CLS, "mt-1 resize-y text-xs leading-5")}
                />
              </label>
              <div>
                <div className="flex items-center justify-between">
                  <span className="text-xs text-ink-2">分段大纲（{editing.outline.length} 段）</span>
                  <button
                    type="button"
                    onClick={() => setEditing({ ...editing, outline: [...editing.outline, { part: "", content: "" }] })}
                    className="rounded-lg border border-line bg-surface px-2 py-1 text-[11px] text-ink-2 hover:border-brand hover:text-brand"
                  >
                    + 添加分段
                  </button>
                </div>
                <div className="mt-1.5 space-y-2">
                  {editing.outline.map((row, index) => (
                    <div key={index} className="rounded-lg border border-line bg-surface p-2">
                      <div className="flex items-center gap-2">
                        <input
                          value={row.part}
                          onChange={(event) => {
                            const next = [...editing.outline];
                            next[index] = { ...row, part: event.target.value };
                            setEditing({ ...editing, outline: next });
                          }}
                          placeholder={`第 ${index + 1} 段名称（如：开场钩子）`}
                          className={clsx(INPUT_CLS, "py-1.5 text-xs")}
                        />
                        <button
                          type="button"
                          onClick={() =>
                            setEditing({ ...editing, outline: editing.outline.filter((_, i) => i !== index) })
                          }
                          className="shrink-0 text-[11px] text-ink-3 hover:text-rose-600"
                        >
                          删除
                        </button>
                      </div>
                      <textarea
                        value={row.content}
                        onChange={(event) => {
                          const next = [...editing.outline];
                          next[index] = { ...row, content: event.target.value };
                          setEditing({ ...editing, outline: next });
                        }}
                        rows={2}
                        placeholder="这一段讲什么、画面/节奏提示"
                        className={clsx(INPUT_CLS, "mt-1.5 resize-y text-xs leading-5")}
                      />
                    </div>
                  ))}
                </div>
              </div>
              <label className="block text-xs text-ink-2">
                完整口播稿
                <textarea
                  value={editing.script}
                  onChange={(event) => setEditing({ ...editing, script: event.target.value })}
                  rows={10}
                  className={clsx(INPUT_CLS, "mt-1 resize-y text-xs leading-6")}
                />
              </label>
              <div className="grid gap-3 md:grid-cols-2">
                <label className="block text-xs text-ink-2">
                  标题变体（每行 1 条）
                  <textarea
                    value={editing.titlesText}
                    onChange={(event) => setEditing({ ...editing, titlesText: event.target.value })}
                    rows={3}
                    className={clsx(INPUT_CLS, "mt-1 resize-y text-xs leading-5")}
                  />
                </label>
                <label className="block text-xs text-ink-2">
                  拍摄提示（每行 1 条）
                  <textarea
                    value={editing.notesText}
                    onChange={(event) => setEditing({ ...editing, notesText: event.target.value })}
                    rows={3}
                    className={clsx(INPUT_CLS, "mt-1 resize-y text-xs leading-5")}
                  />
                </label>
              </div>
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={saving}
                  onClick={() => void handleSave()}
                  className="rounded-lg bg-brand px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50"
                >
                  {saving ? "保存中…" : "保存修改"}
                </button>
                <button
                  type="button"
                  disabled={saving}
                  onClick={() => {
                    setEditing(null);
                    setNotice(null);
                  }}
                  className="rounded-lg border border-line bg-surface px-3 py-1.5 text-xs text-ink-2"
                >
                  取消
                </button>
              </div>
            </div>
          ) : !draft ? (
            <p className="mt-3 rounded-lg border border-dashed border-line bg-surface px-3 py-4 text-center text-[11px] text-ink-3">
              还没有脚本草稿。填写补充要求与目标时长后点击「生成脚本」，AI 会结合选题卡、来源灵感与参考作品生成钩子、分段大纲、口播稿、标题变体与拍摄提示（需要配置 LLM_API_KEY）。
            </p>
          ) : (
            <div className="mt-3 space-y-3 text-xs">
              <div>
                <p className="text-[11px] font-medium text-ink-3">开场钩子（{draft.hooks.length}）</p>
                <ul className="mt-1 space-y-1">
                  {draft.hooks.map((hook, index) => (
                    <li key={index} className="flex items-start gap-2 rounded-lg border border-line bg-surface px-2.5 py-1.5 text-ink">
                      <span className="shrink-0 text-ink-3">{index + 1}.</span>
                      <span className="leading-5">{hook}</span>
                    </li>
                  ))}
                </ul>
              </div>
              <div>
                <p className="text-[11px] font-medium text-ink-3">分段大纲（{draft.outline.length} 段）</p>
                <ol className="mt-1 space-y-1.5">
                  {draft.outline.map((item, index) => (
                    <li key={`${item.part}-${index}`} className="rounded-lg border border-line bg-surface px-2.5 py-2">
                      <div className="font-medium text-ink">
                        {index + 1}. {item.part}
                      </div>
                      <p className="mt-0.5 whitespace-pre-wrap leading-5 text-ink-2">{item.content}</p>
                    </li>
                  ))}
                </ol>
              </div>
              <div>
                <p className="text-[11px] font-medium text-ink-3">完整口播稿</p>
                <pre className="mt-1 whitespace-pre-wrap rounded-lg border border-line bg-surface p-3 font-sans text-xs leading-6 text-ink">
                  {draft.script}
                </pre>
              </div>
              <div className="grid gap-3 md:grid-cols-2">
                <div>
                  <p className="text-[11px] font-medium text-ink-3">标题变体（{draft.title_variants.length}）</p>
                  <div className="mt-1 flex flex-wrap gap-1.5">
                    {draft.title_variants.map((title, index) => (
                      <span key={index} className="rounded-full border border-line bg-surface px-2 py-1 text-[11px] text-ink-2">
                        {title}
                      </span>
                    ))}
                  </div>
                </div>
                <div>
                  <p className="text-[11px] font-medium text-ink-3">拍摄提示（{draft.shooting_notes.length}）</p>
                  {draft.shooting_notes.length === 0 ? (
                    <p className="mt-1 text-[11px] text-ink-3">暂无</p>
                  ) : (
                    <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[11px] leading-5 text-ink-2">
                      {draft.shooting_notes.map((note, index) => (
                        <li key={index}>{note}</li>
                      ))}
                    </ul>
                  )}
                </div>
              </div>
            </div>
          )}
        </>
      )}
    </section>
  );
}