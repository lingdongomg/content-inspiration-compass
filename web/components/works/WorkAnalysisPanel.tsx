"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import clsx from "clsx";
import { ErrorBlock } from "@/components/ui/AsyncStates";
import {
  createBreakdownInspiration,
  generateWorkAnalysis,
  getWorkAnalysis,
  getWorkTranscript,
  regenerateWorkAnalysis,
  triggerWorkTranscript,
  updateWorkAnalysis,
  updateWorkTranscript,
  type AnalysisStatus,
  type BreakdownPoint,
  type BreakdownReport,
  type InspirationCard,
  type TranscriptStatus,
  type WorkAnalysisState,
  type WorkTranscriptState,
} from "@/lib/api";
import { errorMessage, formatDateTime, formatDuration } from "@/lib/format";

const INPUT_CLS =
  "w-full rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs text-ink placeholder:text-ink-3 outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring";

const POLL_MS = 2500;

const TRANSCRIPT_STATUS_LABEL: Record<TranscriptStatus, string> = {
  none: "未转写",
  pending: "排队中",
  running: "转写中",
  done: "已转写",
  failed: "转写失败",
};

const TRANSCRIPT_STATUS_CLS: Record<TranscriptStatus, string> = {
  none: "bg-slate-100 text-slate-600",
  pending: "bg-amber-50 text-amber-700",
  running: "bg-amber-50 text-amber-700",
  done: "bg-emerald-50 text-emerald-700",
  failed: "bg-rose-50 text-rose-700",
};

const POINT_LABEL: Record<BreakdownPoint, string> = {
  hook: "钩子",
  structure: "结构分段",
  golden_line: "金句",
  risk: "风险点",
};

function analysisChip(state: WorkAnalysisState): { label: string; className: string } {
  if (state.status === "failed") return { label: "拆解失败", className: "bg-rose-50 text-rose-700" };
  if (state.analysis) {
    if (state.analysis.edited_by_user) return { label: "人工修订 · 最终稿", className: "bg-brand-soft text-brand-strong" };
    if (state.status === "done") return { label: "草稿 · 待复核", className: "bg-emerald-50 text-emerald-700" };
  }
  const map: Record<AnalysisStatus, { label: string; className: string }> = {
    none: { label: "未拆解", className: "bg-slate-100 text-slate-600" },
    pending: { label: "排队中", className: "bg-amber-50 text-amber-700" },
    running: { label: "拆解中", className: "bg-amber-50 text-amber-700" },
    done: { label: "已拆解", className: "bg-emerald-50 text-emerald-700" },
    failed: { label: "拆解失败", className: "bg-rose-50 text-rose-700" },
  };
  return map[state.status] ?? map.none;
}

function cloneReport(report: BreakdownReport): BreakdownReport {
  return {
    topic_type: report.topic_type,
    audience: report.audience,
    hook: report.hook,
    structure: report.structure.map((item) => ({ part: item.part, content: item.content })),
    emotion: report.emotion,
    golden_lines: [...report.golden_lines],
    playbook: [...report.playbook],
    risks: [...report.risks],
  };
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-line bg-surface-2/40 p-3">
      <div className="text-[11px] text-ink-3">{label}</div>
      <div className="mt-1 text-[13px] font-medium leading-5 text-ink">{value || "—"}</div>
    </div>
  );
}

function Notice({ notice, onClose }: { notice: { text: string; href?: string; tone: "ok" | "error" }; onClose: () => void }) {
  return (
    <div
      className={clsx(
        "flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-[12.5px]",
        notice.tone === "error"
          ? "border-rose-200 bg-rose-50/70 text-rose-700"
          : "border-brand/30 bg-brand-soft/60 text-brand-strong",
      )}
      role="status"
    >
      <span className="min-w-0 break-words">{notice.text}</span>
      <span className="flex shrink-0 items-center gap-3">
        {notice.href ? (
          <Link href={notice.href} className="underline underline-offset-2">
            查看灵感卡
          </Link>
        ) : null}
        <button type="button" className="text-xs text-ink-2 hover:text-ink" onClick={onClose}>
          关闭
        </button>
      </span>
    </div>
  );
}

interface WorkAnalysisPanelProps {
  workId: string;
  onInspirationCreated?: (card: InspirationCard) => void;
  onRefreshWork?: () => void;
}

/**
 * 文案转写（T5-F1）+ 爆款拆解报告（T5-F2/F3）+ 要点转灵感（T5-F4）。
 * 任务由 worker 异步执行：本组件在 pending/running 时每 2.5s 轮询，完成后自动刷新。
 */
export function WorkAnalysisPanel({ workId, onInspirationCreated, onRefreshWork }: WorkAnalysisPanelProps) {
  // ---- 文案转写状态 ----
  const [transcript, setTranscript] = useState<WorkTranscriptState | null>(null);
  const [transcriptLoading, setTranscriptLoading] = useState(true);
  const [transcriptLoadError, setTranscriptLoadError] = useState<unknown>(null);
  const [transcriptBusy, setTranscriptBusy] = useState(false);
  const [transcriptDraft, setTranscriptDraft] = useState("");
  const [transcriptDirty, setTranscriptDirty] = useState(false);
  const [transcriptNotice, setTranscriptNotice] = useState<{ text: string; href?: string; tone: "ok" | "error" } | null>(null);

  // ---- 爆款拆解状态 ----
  const [analysis, setAnalysis] = useState<WorkAnalysisState | null>(null);
  const [analysisLoading, setAnalysisLoading] = useState(true);
  const [analysisLoadError, setAnalysisLoadError] = useState<unknown>(null);
  const [analysisBusy, setAnalysisBusy] = useState<"generate" | "save" | "regenerate" | null>(null);
  const [analysisNotice, setAnalysisNotice] = useState<{ text: string; href?: string; tone: "ok" | "error" } | null>(null);
  const [editMode, setEditMode] = useState(false);
  const [draft, setDraft] = useState<BreakdownReport | null>(null);
  const [confirmRegenerate, setConfirmRegenerate] = useState(false);
  const [inspBusy, setInspBusy] = useState<string | null>(null);

  const transcriptWasRunning = useRef(false);
  const analysisWasRunning = useRef(false);

  const refreshWorkSafe = useCallback(() => {
    onRefreshWork?.();
  }, [onRefreshWork]);

  const loadTranscript = useCallback(async () => {
    try {
      const data = await getWorkTranscript(workId);
      setTranscript(data);
      setTranscriptLoadError(null);
      const wasRunning = transcriptWasRunning.current;
      transcriptWasRunning.current = data.status === "pending" || data.status === "running";
      if (wasRunning && !transcriptWasRunning.current) refreshWorkSafe();
    } catch (err) {
      setTranscriptLoadError(err);
    } finally {
      setTranscriptLoading(false);
    }
  }, [workId, refreshWorkSafe]);

  const loadAnalysis = useCallback(async () => {
    try {
      const data = await getWorkAnalysis(workId);
      setAnalysis(data);
      setAnalysisLoadError(null);
      const wasRunning = analysisWasRunning.current;
      analysisWasRunning.current = data.status === "pending" || data.status === "running";
      if (wasRunning && !analysisWasRunning.current) refreshWorkSafe();
    } catch (err) {
      setAnalysisLoadError(err);
    } finally {
      setAnalysisLoading(false);
    }
  }, [workId, refreshWorkSafe]);

  // 首次加载与 workId 变化
  useEffect(() => {
    setTranscriptLoading(true);
    setAnalysisLoading(true);
    setTranscript(null);
    setAnalysis(null);
    setTranscriptDirty(false);
    setTranscriptDraft("");
    setEditMode(false);
    setDraft(null);
    setConfirmRegenerate(false);
    setTranscriptNotice(null);
    setAnalysisNotice(null);
    transcriptWasRunning.current = false;
    analysisWasRunning.current = false;
    void loadTranscript();
    void loadAnalysis();
  }, [loadTranscript, loadAnalysis]);

  // 轮询：转写进行中
  useEffect(() => {
    if (transcript?.status !== "pending" && transcript?.status !== "running") return;
    const timer = setInterval(() => void loadTranscript(), POLL_MS);
    return () => clearInterval(timer);
  }, [transcript?.status, loadTranscript]);

  // 轮询：拆解进行中
  useEffect(() => {
    if (analysis?.status !== "pending" && analysis?.status !== "running") return;
    const timer = setInterval(() => void loadAnalysis(), POLL_MS);
    return () => clearInterval(timer);
  }, [analysis?.status, loadAnalysis]);

  // 转写完成/切换时同步可编辑草稿（用户已改动时不覆盖）
  useEffect(() => {
    if (transcriptDirty) return;
    setTranscriptDraft(transcript?.transcript?.transcript ?? "");
  }, [transcript?.transcript?.transcript, transcriptDirty, transcript]);

  // ---- 转写动作 ----

  const handleTranscript = useCallback(
    async (force: boolean) => {
      if (transcriptBusy) return;
      setTranscriptBusy(true);
      setTranscriptNotice(null);
      try {
        const res = await triggerWorkTranscript(workId, force);
        if (res.cached && res.transcript) {
          setTranscript({ work_id: res.work_id, status: "done", error: null, transcript: res.transcript });
          setTranscriptNotice({ text: "已命中缓存：直接返回已有转写文案，未重新转写。", tone: "ok" });
        } else {
          setTranscript((prev) => ({
            work_id: res.work_id,
            status: res.status,
            error: res.error ?? null,
            transcript: res.transcript ?? prev?.transcript ?? null,
          }));
          transcriptWasRunning.current = true;
          setTranscriptNotice({
            text: res.already_running
              ? "转写任务已在进行中，完成后自动刷新。"
              : force
                ? "已提交重新转写任务（忽略缓存），完成后自动刷新。"
                : "已提交转写任务（本地 Whisper），完成后自动刷新。",
            tone: "ok",
          });
        }
      } catch (err) {
        setTranscriptNotice({ text: `发起转写失败：${errorMessage(err)}`, tone: "error" });
      } finally {
        setTranscriptBusy(false);
      }
    },
    [transcriptBusy, workId],
  );

  const handleSaveTranscript = useCallback(async () => {
    if (transcriptBusy) return;
    setTranscriptBusy(true);
    setTranscriptNotice(null);
    try {
      const res = await updateWorkTranscript(workId, transcriptDraft);
      setTranscript(res);
      setTranscriptDirty(false);
      setTranscriptDraft(res.transcript?.transcript ?? "");
      setTranscriptNotice({ text: "转写文案已保存（保留媒体指纹缓存，后续拆解将使用修订后的文本）。", tone: "ok" });
    } catch (err) {
      setTranscriptNotice({ text: `保存失败：${errorMessage(err)}`, tone: "error" });
    } finally {
      setTranscriptBusy(false);
    }
  }, [transcriptBusy, transcriptDraft, workId]);

  // ---- 拆解动作 ----

  const handleGenerate = useCallback(async () => {
    if (analysisBusy) return;
    setAnalysisBusy("generate");
    setAnalysisNotice(null);
    try {
      const res = await generateWorkAnalysis(workId);
      setAnalysis((prev) =>
        prev
          ? { ...prev, status: res.status, error: null }
          : { work_id: workId, status: res.status, error: null, analysis_mark: "none", analysis: null },
      );
      analysisWasRunning.current = true;
      setAnalysisNotice({
        text: res.already_running ? "拆解任务已在进行中，完成后自动刷新。" : "已提交拆解任务（LLM），生成后自动刷新。",
        tone: "ok",
      });
    } catch (err) {
      setAnalysisNotice({ text: `发起拆解失败：${errorMessage(err)}`, tone: "error" });
    } finally {
      setAnalysisBusy(null);
    }
  }, [analysisBusy, workId]);

  const handleRegenerate = useCallback(async () => {
    if (analysisBusy) return;
    setAnalysisBusy("regenerate");
    setAnalysisNotice(null);
    try {
      const res = await regenerateWorkAnalysis(workId, true);
      setAnalysis((prev) => (prev ? { ...prev, status: res.status, error: null } : prev));
      analysisWasRunning.current = true;
      setConfirmRegenerate(false);
      setEditMode(false);
      setDraft(null);
      setAnalysisNotice({ text: "已提交重新生成；新报告成功前保留当前报告。", tone: "ok" });
    } catch (err) {
      setAnalysisNotice({ text: `重新生成失败：${errorMessage(err)}`, tone: "error" });
    } finally {
      setAnalysisBusy(null);
    }
  }, [analysisBusy, workId]);

  const startEdit = useCallback(() => {
    if (!analysis?.analysis) return;
    setDraft(cloneReport(analysis.analysis.report));
    setEditMode(true);
    setConfirmRegenerate(false);
    setAnalysisNotice(null);
  }, [analysis]);

  const handleSaveAnalysis = useCallback(async () => {
    if (!draft || analysisBusy) return;
    setAnalysisBusy("save");
    setAnalysisNotice(null);
    try {
      const res = await updateWorkAnalysis(workId, draft);
      setAnalysis(res);
      setEditMode(false);
      setDraft(null);
      setAnalysisNotice({ text: "人工修订已保存为最终稿（edited_by_user=true），AI 原文已保留。", tone: "ok" });
      refreshWorkSafe();
    } catch (err) {
      setAnalysisNotice({ text: `保存修订失败：${errorMessage(err)}`, tone: "error" });
    } finally {
      setAnalysisBusy(null);
    }
  }, [analysisBusy, draft, refreshWorkSafe, workId]);

  const handlePointInspiration = useCallback(
    async (point: BreakdownPoint, index?: number) => {
      const key = `${point}:${index ?? 0}`;
      if (inspBusy) return;
      setInspBusy(key);
      setAnalysisNotice(null);
      try {
        const card = await createBreakdownInspiration(workId, index === undefined ? { point } : { point, index });
        setAnalysisNotice({
          text: card.created
            ? `已将「${POINT_LABEL[point]}」存为灵感卡（${card.insight_type}），来源作品已回填「已参考」。`
            : `该要点在灵感库中已有同来源同类型卡片（${card.insight_type}），未重复创建。`,
          href: `/inspirations?highlight=${card.id}`,
          tone: "ok",
        });
        onInspirationCreated?.(card);
      } catch (err) {
        setAnalysisNotice({ text: `存为灵感失败：${errorMessage(err)}`, tone: "error" });
      } finally {
        setInspBusy(null);
      }
    },
    [inspBusy, onInspirationCreated, workId],
  );

  // ---- 编辑草稿辅助 ----
  const patchDraft = useCallback((patch: Partial<BreakdownReport>) => {
    setDraft((prev) => (prev ? { ...prev, ...patch } : prev));
  }, []);

  const patchStructure = useCallback((index: number, patch: Partial<{ part: string; content: string }>) => {
    setDraft((prev) =>
      prev
        ? { ...prev, structure: prev.structure.map((item, i) => (i === index ? { ...item, ...patch } : item)) }
        : prev,
    );
  }, []);

  const patchList = useCallback((key: "golden_lines" | "playbook" | "risks", index: number, value: string) => {
    setDraft((prev) => (prev ? { ...prev, [key]: prev[key].map((item, i) => (i === index ? value : item)) } : prev));
  }, []);

  const addListItem = useCallback((key: "golden_lines" | "playbook" | "risks") => {
    setDraft((prev) => (prev ? { ...prev, [key]: [...prev[key], ""] } : prev));
  }, []);

  const removeListItem = useCallback((key: "golden_lines" | "playbook" | "risks", index: number) => {
    setDraft((prev) => (prev ? { ...prev, [key]: prev[key].filter((_, i) => i !== index) } : prev));
  }, []);

  const addStructure = useCallback(() => {
    setDraft((prev) => (prev ? { ...prev, structure: [...prev.structure, { part: "", content: "" }] } : prev));
  }, []);

  const removeStructure = useCallback((index: number) => {
    setDraft((prev) => (prev ? { ...prev, structure: prev.structure.filter((_, i) => i !== index) } : prev));
  }, []);

  const renderInspButton = (point: BreakdownPoint, index?: number) => {
    const key = `${point}:${index ?? 0}`;
    const busy = inspBusy === key;
    return (
      <button
        type="button"
        onClick={() => void handlePointInspiration(point, index)}
        disabled={inspBusy !== null}
        className="shrink-0 rounded-md border border-brand/40 bg-brand-soft/50 px-2 py-1 text-[11px] font-medium text-brand-strong hover:bg-brand-soft disabled:cursor-not-allowed disabled:opacity-50"
      >
        {busy ? "保存中…" : "存为灵感"}
      </button>
    );
  };

  const transcriptStatus: TranscriptStatus = transcript?.status ?? "none";
  const report = analysis?.analysis?.report ?? null;
  const analysisRunning = analysis?.status === "pending" || analysis?.status === "running";
  const analysisChipInfo = analysis ? analysisChip(analysis) : { label: "未拆解", className: "bg-slate-100 text-slate-600" };

  return (
    <section id="work-analysis" className="panel p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-ink">文案转写与爆款拆解</h2>
          <p className="mt-0.5 text-[11px] text-ink-3">
            本地 Whisper 转写口播文案（不上传云端）；LLM 输出结构化拆解报告，支持人工修订与要点一键存为灵感。
          </p>
        </div>
      </div>

      {/* ------------------------------ 文案转写 ------------------------------ */}
      <div id="work-analysis-transcript" className="mt-4 rounded-xl border border-line p-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <div className="flex items-center gap-2">
              <h3 className="text-[13px] font-semibold text-ink">文案转写</h3>
              <span className={clsx("chip", TRANSCRIPT_STATUS_CLS[transcriptStatus])}>
                {TRANSCRIPT_STATUS_LABEL[transcriptStatus]}
              </span>
            </div>
            <p className="mt-1 text-[11px] text-ink-3">
              本地 faster-whisper · 转写结果写入 work_transcripts 并按「作品 + 媒体指纹」缓存，重复触发不重转；结果可人工编辑。
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {transcriptStatus === "done" ? (
              <button
                type="button"
                className="btn-ghost px-2.5 py-1 text-xs"
                disabled={transcriptBusy}
                onClick={() => void handleTranscript(true)}
              >
                {transcriptBusy ? "提交中…" : "重新转写"}
              </button>
            ) : null}
            {transcriptStatus === "none" || transcriptStatus === "failed" ? (
              <button
                type="button"
                className="btn-primary px-3 py-1.5 text-xs"
                disabled={transcriptBusy}
                onClick={() => void handleTranscript(false)}
              >
                {transcriptBusy ? "提交中…" : transcriptStatus === "failed" ? "重试转写" : "提取文案"}
              </button>
            ) : null}
          </div>
        </div>

        {transcriptNotice ? (
          <div className="mt-3">
            <Notice notice={transcriptNotice} onClose={() => setTranscriptNotice(null)} />
          </div>
        ) : null}

        <div className="mt-3">
          {transcriptLoadError ? (
            <ErrorBlock
              title="加载转写状态失败"
              message={errorMessage(transcriptLoadError)}
              action={
                <button type="button" className="btn-primary px-3 py-1.5 text-xs" onClick={() => void loadTranscript()}>
                  重试
                </button>
              }
            />
          ) : transcriptLoading && !transcript ? (
            <div className="skeleton h-24 w-full" />
          ) : transcriptStatus === "pending" || transcriptStatus === "running" ? (
            <div className="flex items-center gap-2 rounded-lg border border-amber-200 bg-amber-50/60 px-3 py-3 text-xs text-amber-800">
              <span className="inline-block h-2 w-2 animate-pulse rounded-full bg-amber-500" />
              {transcriptStatus === "pending"
                ? "转写任务已排队，等待 worker 执行…"
                : "正在本地转写（首次需加载 Whisper 模型，可能耗时 1–3 分钟）…"}
            </div>
          ) : null}

          {transcriptStatus === "failed" ? (
            <div className="mt-2">
              <ErrorBlock title="转写失败" message={transcript?.error || "未知原因（可点击「重试转写」重新入队）"} />
            </div>
          ) : null}

          {transcriptStatus === "done" && transcript?.transcript ? (
            <div className="space-y-2">
              <textarea
                value={transcriptDraft}
                onChange={(event) => {
                  setTranscriptDraft(event.target.value);
                  setTranscriptDirty(true);
                }}
                rows={6}
                maxLength={20000}
                className={clsx(INPUT_CLS, "resize-y leading-6")}
                aria-label="转写文案（可编辑）"
              />
              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-ink-3">
                <span>
                  语言 {transcript.transcript.language ?? "—"} · 模型 {transcript.transcript.model ?? "—"} · 时长{" "}
                  {formatDuration(transcript.transcript.duration_sec)} · 更新于 {formatDateTime(transcript.transcript.updated_at)}
                  {transcriptDirty ? <span className="ml-2 text-amber-700">有未保存的修改</span> : null}
                </span>
                <span className="flex items-center gap-2">
                  <button
                    type="button"
                    className="btn-ghost px-2.5 py-1 text-xs"
                    disabled={!transcriptDirty || transcriptBusy}
                    onClick={() => {
                      setTranscriptDraft(transcript.transcript?.transcript ?? "");
                      setTranscriptDirty(false);
                    }}
                  >
                    还原
                  </button>
                  <button
                    type="button"
                    className="btn-primary px-3 py-1.5 text-xs"
                    disabled={!transcriptDirty || transcriptBusy}
                    onClick={() => void handleSaveTranscript()}
                  >
                    {transcriptBusy ? "保存中…" : "保存修改"}
                  </button>
                </span>
              </div>
            </div>
          ) : null}

          {transcriptStatus === "none" && !transcript?.transcript ? (
            <div className="rounded-lg border border-dashed border-line-strong bg-surface-2/40 px-3 py-4 text-xs leading-6 text-ink-2">
              尚未转写。点击右上角「提取文案」后，worker 会获取作品视频流并用本地 Whisper 转写为可编辑文案；
              若作品没有可用视频流（图文或上游未返回地址），会进入失败态并展示原因，可重试。
            </div>
          ) : null}
        </div>
      </div>

      {/* ------------------------------ 爆款拆解 ------------------------------ */}
      <div id="work-analysis-breakdown" className="mt-4 rounded-xl border border-line p-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <div className="flex items-center gap-2">
              <h3 className="text-[13px] font-semibold text-ink">爆款拆解</h3>
              <span className={clsx("chip", analysisChipInfo.className)}>{analysisChipInfo.label}</span>
              {analysis?.analysis ? (
                <span className="text-[11px] text-ink-3">
                  {analysis.analysis.model ?? "—"} · {analysis.analysis.prompt_version ?? "—"}
                </span>
              ) : null}
            </div>
            <p className="mt-1 text-[11px] text-ink-3">
              LLM 依据标题、文案、话题、互动数据与口播转写输出结构化报告；JSON 校验失败自动重试 1 次；人工修订优先展示并保留 AI 原文。
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {!analysis?.analysis && !analysisRunning ? (
              <button
                type="button"
                className="btn-primary px-3 py-1.5 text-xs"
                disabled={analysisBusy !== null}
                onClick={() => void handleGenerate()}
              >
                {analysisBusy === "generate" ? "提交中…" : analysis?.status === "failed" ? "重试生成拆解" : "生成拆解"}
              </button>
            ) : null}
            {analysis?.analysis && !analysisRunning && !editMode ? (
              <>
                <button type="button" className="btn-ghost px-2.5 py-1 text-xs" onClick={startEdit} disabled={analysisBusy !== null}>
                  编辑报告
                </button>
                <button
                  type="button"
                  className="btn-ghost px-2.5 py-1 text-xs"
                  disabled={analysisBusy !== null}
                  onClick={() => setConfirmRegenerate((value) => !value)}
                >
                  AI 重新生成
                </button>
              </>
            ) : null}
          </div>
        </div>

        {analysisNotice ? (
          <div className="mt-3">
            <Notice notice={analysisNotice} onClose={() => setAnalysisNotice(null)} />
          </div>
        ) : null}

        {confirmRegenerate && analysis?.analysis ? (
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2 text-xs text-amber-800">
            <span>
              重新生成将覆盖当前报告{analysis.analysis.edited_by_user ? "（包括你的人工修订）" : ""}；新报告成功前旧报告仍保留可见。
            </span>
            <span className="flex items-center gap-2">
              <button
                type="button"
                className="btn-primary px-3 py-1.5 text-xs"
                disabled={analysisBusy !== null}
                onClick={() => void handleRegenerate()}
              >
                {analysisBusy === "regenerate" ? "提交中…" : "确认覆盖并重新生成"}
              </button>
              <button type="button" className="btn-ghost px-2.5 py-1 text-xs" onClick={() => setConfirmRegenerate(false)}>
                取消
              </button>
            </span>
          </div>
        ) : null}

        <div className="mt-3">
          {analysisLoadError ? (
            <ErrorBlock
              title="加载拆解状态失败"
              message={errorMessage(analysisLoadError)}
              action={
                <button type="button" className="btn-primary px-3 py-1.5 text-xs" onClick={() => void loadAnalysis()}>
                  重试
                </button>
              }
            />
          ) : analysisLoading && !analysis ? (
            <div className="skeleton h-28 w-full" />
          ) : analysisRunning ? (
            <div className="flex items-center gap-2 rounded-lg border border-amber-200 bg-amber-50/60 px-3 py-3 text-xs text-amber-800">
              <span className="inline-block h-2 w-2 animate-pulse rounded-full bg-amber-500" />
              {analysis?.status === "pending" ? "拆解任务已排队，等待 worker 执行…" : "正在生成拆解报告（通常 10–60 秒）…"}
              {report ? "（下方暂展示上一次报告）" : ""}
            </div>
          ) : null}

          {analysis?.status === "failed" ? (
            <div className="mt-2">
              <ErrorBlock
                title="拆解失败"
                message={analysis.error || "未知原因"}
                action={
                  analysis.analysis ? (
                    <button
                      type="button"
                      className="btn-primary px-3 py-1.5 text-xs"
                      disabled={analysisBusy !== null}
                      onClick={() => setConfirmRegenerate(true)}
                    >
                      重新生成
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="btn-primary px-3 py-1.5 text-xs"
                      disabled={analysisBusy !== null}
                      onClick={() => void handleGenerate()}
                    >
                      {analysisBusy === "generate" ? "提交中…" : "重试生成拆解"}
                    </button>
                  )
                }
              />
            </div>
          ) : null}

          {/* 编辑态 */}
          {editMode && draft ? (
            <div className="space-y-4 rounded-lg border border-brand/30 bg-brand-soft/20 p-3">
              <div className="grid gap-3 md:grid-cols-3">
                <label className="block text-xs text-ink-2">
                  选题类型（≤30 字）
                  <input
                    value={draft.topic_type}
                    maxLength={30}
                    onChange={(event) => patchDraft({ topic_type: event.target.value })}
                    className={clsx(INPUT_CLS, "mt-1")}
                  />
                </label>
                <label className="block text-xs text-ink-2">
                  目标人群（≤60 字）
                  <input
                    value={draft.audience}
                    maxLength={60}
                    onChange={(event) => patchDraft({ audience: event.target.value })}
                    className={clsx(INPUT_CLS, "mt-1")}
                  />
                </label>
                <label className="block text-xs text-ink-2">
                  情绪走向（≤80 字）
                  <input
                    value={draft.emotion}
                    maxLength={80}
                    onChange={(event) => patchDraft({ emotion: event.target.value })}
                    className={clsx(INPUT_CLS, "mt-1")}
                  />
                </label>
              </div>
              <label className="block text-xs text-ink-2">
                前 3 秒钩子（≤200 字）
                <textarea
                  value={draft.hook}
                  maxLength={200}
                  rows={2}
                  onChange={(event) => patchDraft({ hook: event.target.value })}
                  className={clsx(INPUT_CLS, "mt-1 resize-y")}
                />
              </label>

              <div>
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-ink-2">结构分段（2–8 段）</span>
                  <button type="button" className="btn-ghost px-2 py-1 text-xs" disabled={draft.structure.length >= 8} onClick={addStructure}>
                    ＋ 添加分段
                  </button>
                </div>
                <div className="mt-1.5 space-y-2">
                  {draft.structure.map((item, index) => (
                    <div key={index} className="flex items-start gap-2 rounded-lg border border-line bg-surface p-2">
                      <input
                        value={item.part}
                        maxLength={20}
                        placeholder="段落名称（≤20 字）"
                        onChange={(event) => patchStructure(index, { part: event.target.value })}
                        className={clsx(INPUT_CLS, "w-36 shrink-0")}
                      />
                      <textarea
                        value={item.content}
                        maxLength={120}
                        rows={2}
                        placeholder="该段内容与作用（≤120 字）"
                        onChange={(event) => patchStructure(index, { content: event.target.value })}
                        className={clsx(INPUT_CLS, "resize-y")}
                      />
                      <button
                        type="button"
                        className="shrink-0 px-1.5 py-1 text-xs text-rose-600 hover:text-rose-700 disabled:opacity-40"
                        disabled={draft.structure.length <= 2}
                        onClick={() => removeStructure(index)}
                      >
                        删除
                      </button>
                    </div>
                  ))}
                </div>
              </div>

              <div className="grid gap-4 md:grid-cols-2">
                {(
                  [
                    { key: "golden_lines", label: "金句（1–6 条，每条 ≤80 字）", max: 6, min: 1, maxLen: 80 },
                    { key: "playbook", label: "可复用套路（1–6 条，每条 ≤120 字）", max: 6, min: 1, maxLen: 120 },
                  ] as const
                ).map((cfg) => (
                  <div key={cfg.key}>
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-medium text-ink-2">{cfg.label}</span>
                      <button
                        type="button"
                        className="btn-ghost px-2 py-1 text-xs"
                        disabled={(draft[cfg.key] as string[]).length >= cfg.max}
                        onClick={() => addListItem(cfg.key)}
                      >
                        ＋ 添加
                      </button>
                    </div>
                    <div className="mt-1.5 space-y-2">
                      {(draft[cfg.key] as string[]).map((item, index) => (
                        <div key={index} className="flex items-start gap-2">
                          <textarea
                            value={item}
                            maxLength={cfg.maxLen}
                            rows={2}
                            onChange={(event) => patchList(cfg.key, index, event.target.value)}
                            className={clsx(INPUT_CLS, "resize-y")}
                          />
                          <button
                            type="button"
                            className="shrink-0 px-1.5 py-1 text-xs text-rose-600 hover:text-rose-700 disabled:opacity-40"
                            disabled={(draft[cfg.key] as string[]).length <= cfg.min}
                            onClick={() => removeListItem(cfg.key, index)}
                          >
                            删除
                          </button>
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>

              <div>
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-ink-2">风险点（0–5 条，每条 ≤120 字）</span>
                  <button
                    type="button"
                    className="btn-ghost px-2 py-1 text-xs"
                    disabled={draft.risks.length >= 5}
                    onClick={() => addListItem("risks")}
                  >
                    ＋ 添加
                  </button>
                </div>
                <div className="mt-1.5 space-y-2">
                  {draft.risks.map((item, index) => (
                    <div key={index} className="flex items-start gap-2">
                      <textarea
                        value={item}
                        maxLength={120}
                        rows={2}
                        onChange={(event) => patchList("risks", index, event.target.value)}
                        className={clsx(INPUT_CLS, "resize-y")}
                      />
                      <button
                        type="button"
                        className="shrink-0 px-1.5 py-1 text-xs text-rose-600 hover:text-rose-700"
                        onClick={() => removeListItem("risks", index)}
                      >
                        删除
                      </button>
                    </div>
                  ))}
                  {draft.risks.length === 0 ? <p className="text-[11px] text-ink-3">暂无风险点，可点击「添加」补充。</p> : null}
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  className="btn-primary px-3.5 py-2 text-xs"
                  disabled={analysisBusy !== null}
                  onClick={() => void handleSaveAnalysis()}
                >
                  {analysisBusy === "save" ? "保存中…" : "保存人工修订"}
                </button>
                <button
                  type="button"
                  className="btn-ghost px-3 py-2 text-xs"
                  disabled={analysisBusy !== null}
                  onClick={() => {
                    setEditMode(false);
                    setDraft(null);
                    setAnalysisNotice(null);
                  }}
                >
                  取消
                </button>
                <span className="text-[11px] text-ink-3">
                  保存后整份报告按同一 Schema 校验（必填/长度/数量），标记为最终稿并保留 AI 原文用于对照。
                </span>
              </div>
            </div>
          ) : report && analysis?.analysis ? (
            /* 展示态 */
            <div className="space-y-4">
              <div className="grid gap-3 sm:grid-cols-3">
                <Field label="选题类型" value={report.topic_type} />
                <Field label="目标人群" value={report.audience} />
                <Field label="情绪走向" value={report.emotion} />
              </div>

              <div className="rounded-lg border border-line p-3">
                <div className="flex items-center justify-between gap-2">
                  <h4 className="text-xs font-semibold text-ink">前 3 秒钩子</h4>
                  {renderInspButton("hook")}
                </div>
                <p className="mt-1.5 text-[13px] leading-6 text-ink-2">{report.hook}</p>
              </div>

              <div>
                <h4 className="text-xs font-semibold text-ink">结构分段（{report.structure.length}）</h4>
                <div className="mt-1.5 space-y-2">
                  {report.structure.map((item, index) => (
                    <div key={index} className="flex items-start justify-between gap-3 rounded-lg border border-line p-2.5">
                      <div className="min-w-0">
                        <span className="chip bg-slate-100 text-slate-700">{item.part}</span>
                        <p className="mt-1 text-[13px] leading-6 text-ink-2">{item.content}</p>
                      </div>
                      {renderInspButton("structure", index)}
                    </div>
                  ))}
                </div>
              </div>

              <div className="grid gap-4 md:grid-cols-2">
                <div>
                  <h4 className="text-xs font-semibold text-ink">金句（{report.golden_lines.length}）</h4>
                  <ul className="mt-1.5 space-y-2">
                    {report.golden_lines.map((line, index) => (
                      <li key={index} className="flex items-start justify-between gap-3 rounded-lg border border-line p-2.5">
                        <span className="text-[13px] leading-6 text-ink-2">“{line}”</span>
                        {renderInspButton("golden_line", index)}
                      </li>
                    ))}
                  </ul>
                </div>
                <div>
                  <h4 className="text-xs font-semibold text-ink">可复用套路（{report.playbook.length}）</h4>
                  <ol className="mt-1.5 list-decimal space-y-1.5 rounded-lg border border-line p-2.5 pl-7 text-[13px] leading-6 text-ink-2">
                    {report.playbook.map((item, index) => (
                      <li key={index}>{item}</li>
                    ))}
                  </ol>
                </div>
              </div>

              <div>
                <h4 className="text-xs font-semibold text-ink">风险点（{report.risks.length}）</h4>
                {report.risks.length === 0 ? (
                  <p className="mt-1.5 text-xs text-ink-3">报告未列出风险点。</p>
                ) : (
                  <ul className="mt-1.5 space-y-2">
                    {report.risks.map((item, index) => (
                      <li
                        key={index}
                        className="flex items-start justify-between gap-3 rounded-lg border border-amber-200/70 bg-amber-50/40 p-2.5"
                      >
                        <span className="text-[13px] leading-6 text-ink-2">{item}</span>
                        {renderInspButton("risk", index)}
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line pt-2 text-[11px] text-ink-3">
                <span>
                  报告状态：{analysis.analysis.status === "final" ? "最终稿" : "草稿"} ·{" "}
                  {analysis.analysis.edited_by_user ? "已人工修订" : "AI 原始草稿"} · 更新于{" "}
                  {formatDateTime(analysis.analysis.updated_at)}
                </span>
                {analysis.analysis.edited_by_user && analysis.analysis.ai_report_original ? (
                  <details className="w-full">
                    <summary className="cursor-pointer text-[11px] text-brand-strong">查看 AI 原始输出（对照人工修订）</summary>
                    <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap rounded-lg bg-surface-2/60 p-3 text-[11px] leading-5 text-ink-2">
                      {JSON.stringify(analysis.analysis.ai_report_original, null, 2)}
                    </pre>
                  </details>
                ) : null}
              </div>
            </div>
          ) : analysis?.status === "none" || (!report && !analysisRunning && analysis?.status !== "failed") ? (
            <div className="rounded-lg border border-dashed border-line-strong bg-surface-2/40 px-3 py-4 text-xs leading-6 text-ink-2">
              尚未生成拆解报告。点击右上角「生成拆解」发起：
              <span className="text-ink-3">
                选题类型 / 目标人群 / 前 3 秒钩子 / 结构分段 / 情绪走向 / 金句 / 可复用套路 / 风险点
              </span>
              。需要已配置 LLM（未配置时返回 LLM_NOT_CONFIGURED），单次调用受每日 token 预算守卫约束。
            </div>
          ) : null}
        </div>
      </div>
    </section>
  );
}
