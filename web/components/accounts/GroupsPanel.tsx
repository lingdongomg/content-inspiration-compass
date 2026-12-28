"use client";

import { useCallback, useEffect, useState } from "react";
import clsx from "clsx";
import {
  ApiError,
  addGroupMember,
  createGroup,
  deleteGroup,
  getGroup,
  listAccounts,
  listGroups,
  listTags,
  recomputeAllGroups,
  recomputeGroup,
  removeGroupMember,
  updateGroup,
  type AccountListItem,
  type GroupDetail,
  type GroupKind,
  type GroupRule,
  type GroupRuleCondition,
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

const ROLE_OPTIONS = ["me", "benchmark", "cross", "observe", "dropped"];

const OP_LABELS: Record<string, string> = {
  lt: "<",
  lte: "≤",
  gt: ">",
  gte: "≥",
  eq: "=",
  in: "属于",
  has: "包含",
};

interface FieldDef {
  label: string;
  kind: "number" | "percent" | "role" | "tag" | "uuid";
  ops: string[];
}

const FIELD_DEFS: Record<string, FieldDef> = {
  followers: { label: "粉丝数", kind: "number", ops: ["lt", "lte", "gt", "gte"] },
  weekly_posts_30d: { label: "周均更新（近30天）", kind: "number", ops: ["gte", "gt", "lte", "lt"] },
  burst_rate_30d: { label: "近30天爆款率", kind: "percent", ops: ["gte", "gt", "lte", "lt"] },
  role: { label: "角色", kind: "role", ops: ["eq", "in"] },
  tag_id: { label: "拥有标签", kind: "tag", ops: ["has"] },
  track_id: { label: "所属赛道 ID", kind: "uuid", ops: ["eq"] },
};
const FIELD_KEYS = Object.keys(FIELD_DEFS);

interface ConditionDraft {
  field: string;
  op: string;
  value: string;
}

interface RuleDraft {
  match: "all" | "any";
  conditions: ConditionDraft[];
}

function emptyDraftFor(field: string): RuleDraft {
  const def = FIELD_DEFS[field] ?? FIELD_DEFS.followers;
  return { match: "all", conditions: [{ field, op: def.ops[0], value: "" }] };
}

function ruleToDraft(rule: GroupRule | null): RuleDraft {
  if (!rule || !Array.isArray(rule.conditions) || rule.conditions.length === 0) {
    return emptyDraftFor("followers");
  }
  return {
    match: rule.match === "any" ? "any" : "all",
    conditions: rule.conditions.map((condition) => {
      const def = FIELD_DEFS[condition.field];
      let value = "";
      if (Array.isArray(condition.value)) {
        value = condition.value.join(",");
      } else if (def?.kind === "percent" && typeof condition.value === "number") {
        value = String(Math.round(condition.value * 10000) / 100);
      } else {
        value = String(condition.value ?? "");
      }
      return { field: condition.field, op: condition.op, value };
    }),
  };
}

function draftToRule(draft: RuleDraft): { rule?: GroupRule; error?: string } {
  if (draft.conditions.length === 0) return { error: "至少添加一条规则条件" };
  const conditions: GroupRuleCondition[] = [];
  for (const condition of draft.conditions) {
    const def = FIELD_DEFS[condition.field];
    if (!def) return { error: `不支持的字段：${condition.field}` };
    const raw = condition.value.trim();
    if (!raw) return { error: `请填写「${def.label}」的取值` };
    if (def.kind === "number" || def.kind === "percent") {
      const num = Number(raw);
      if (!Number.isFinite(num) || num < 0) return { error: `「${def.label}」需要非负数字` };
      if (def.kind === "percent") {
        if (num > 100) return { error: "爆款率不能超过 100%" };
        conditions.push({ field: condition.field, op: condition.op, value: Math.round((num / 100) * 10000) / 10000 });
      } else {
        conditions.push({ field: condition.field, op: condition.op, value: num });
      }
    } else if (condition.field === "role") {
      if (condition.op === "eq") {
        conditions.push({ field: "role", op: "eq", value: raw });
      } else {
        const list = raw
          .split(/[,，\s]+/)
          .map((item) => item.trim())
          .filter(Boolean);
        if (list.length === 0) return { error: "角色列表不能为空" };
        conditions.push({ field: "role", op: "in", value: list });
      }
    } else {
      conditions.push({ field: condition.field, op: condition.op, value: raw });
    }
  }
  return { rule: { version: 1, match: draft.match, conditions } };
}

function describeCondition(condition: GroupRuleCondition): string {
  const def = FIELD_DEFS[condition.field];
  const label = def?.label ?? condition.field;
  const op = OP_LABELS[condition.op] ?? condition.op;
  if (Array.isArray(condition.value)) {
    return `${label} ${op} [${condition.value.map((v) => ROLE_LABELS[v] ?? v).join("、")}]`;
  }
  if (condition.field === "role") {
    return `${label} ${op} ${ROLE_LABELS[String(condition.value)] ?? condition.value}`;
  }
  if (condition.field === "burst_rate_30d") {
    return `${label} ${op} ${Math.round(Number(condition.value) * 1000) / 10}%`;
  }
  if (condition.field === "tag_id" || condition.field === "track_id") {
    return `${label} ${op} ${String(condition.value).slice(0, 8)}…`;
  }
  return `${label} ${op} ${condition.value}`;
}

function describeRule(rule: GroupRule | null): string {
  if (!rule || !rule.conditions?.length) return "—";
  const joiner = (rule.match ?? "all") === "all" ? " 且 " : " 或 ";
  return rule.conditions.map(describeCondition).join(joiner);
}

function RuleDraftEditor({
  value,
  onChange,
  tags,
}: {
  value: RuleDraft;
  onChange: (next: RuleDraft) => void;
  tags: TagItem[];
}) {
  const updateCondition = (index: number, patch: Partial<ConditionDraft>) => {
    const next = value.conditions.map((condition, i) => (i === index ? { ...condition, ...patch } : condition));
    onChange({ ...value, conditions: next });
  };

  return (
    <div className="mt-2 rounded-lg border border-line bg-surface-2/40 p-3">
      <div className="flex flex-wrap items-center gap-2 text-xs text-ink-2">
        <span>条件组合</span>
        <select
          value={value.match}
          onChange={(event) => onChange({ ...value, match: event.target.value as "all" | "any" })}
          aria-label="规则条件组合方式"
          className="rounded-lg border border-line bg-surface px-2 py-1 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
        >
          <option value="all">满足全部条件（且）</option>
          <option value="any">满足任一条件（或）</option>
        </select>
        <span className="text-ink-3">空值账号（如粉丝未知、样本不足）不会被对应数值条件命中</span>
      </div>

      <div className="mt-2 flex flex-col gap-2">
        {value.conditions.map((condition, index) => {
          const def = FIELD_DEFS[condition.field] ?? FIELD_DEFS.followers;
          return (
            <div key={index} className="flex flex-wrap items-center gap-1.5">
              <select
                value={condition.field}
                aria-label={`条件 ${index + 1} 字段`}
                onChange={(event) => {
                  const field = event.target.value;
                  const nextDef = FIELD_DEFS[field];
                  updateCondition(index, { field, op: nextDef.ops[0], value: "" });
                }}
                className="rounded-lg border border-line bg-surface px-2 py-1 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
              >
                {FIELD_KEYS.map((key) => (
                  <option key={key} value={key}>
                    {FIELD_DEFS[key].label}
                  </option>
                ))}
              </select>
              <select
                value={condition.op}
                aria-label={`条件 ${index + 1} 操作符`}
                onChange={(event) => updateCondition(index, { op: event.target.value })}
                className="rounded-lg border border-line bg-surface px-2 py-1 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
              >
                {def.ops.map((op) => (
                  <option key={op} value={op}>
                    {OP_LABELS[op]}
                  </option>
                ))}
              </select>

              {def.kind === "role" && condition.op === "eq" ? (
                <select
                  value={condition.value || "benchmark"}
                  aria-label={`条件 ${index + 1} 取值`}
                  onChange={(event) => updateCondition(index, { value: event.target.value })}
                  className="rounded-lg border border-line bg-surface px-2 py-1 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
                >
                  {ROLE_OPTIONS.map((role) => (
                    <option key={role} value={role}>
                      {ROLE_LABELS[role]}
                    </option>
                  ))}
                </select>
              ) : def.kind === "role" ? (
                <input
                  value={condition.value}
                  onChange={(event) => updateCondition(index, { value: event.target.value })}
                  placeholder="角色英文名逗号分隔，如 benchmark,cross"
                  aria-label={`条件 ${index + 1} 取值`}
                  className="min-w-0 flex-1 rounded-lg border border-line bg-surface px-2 py-1 text-xs text-ink outline-none placeholder:text-ink-3 focus:border-brand focus:ring-2 focus:ring-brand-ring"
                />
              ) : def.kind === "tag" ? (
                <select
                  value={condition.value}
                  aria-label={`条件 ${index + 1} 取值`}
                  onChange={(event) => updateCondition(index, { value: event.target.value })}
                  className="min-w-0 flex-1 rounded-lg border border-line bg-surface px-2 py-1 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
                >
                  <option value="">选择标签…</option>
                  {tags.map((tag) => (
                    <option key={tag.id} value={tag.id}>
                      {tag.name}
                      {tag.kind === "system" ? "（系统）" : ""}
                    </option>
                  ))}
                </select>
              ) : def.kind === "percent" ? (
                <span className="flex items-center gap-1">
                  <input
                    type="number"
                    min={0}
                    max={100}
                    step={0.1}
                    value={condition.value}
                    onChange={(event) => updateCondition(index, { value: event.target.value })}
                    placeholder="如 20"
                    aria-label={`条件 ${index + 1} 取值`}
                    className="w-24 rounded-lg border border-line bg-surface px-2 py-1 text-xs text-ink outline-none placeholder:text-ink-3 focus:border-brand focus:ring-2 focus:ring-brand-ring"
                  />
                  <span className="text-xs text-ink-3">%</span>
                </span>
              ) : (
                <input
                  type={def.kind === "number" ? "number" : "text"}
                  min={def.kind === "number" ? 0 : undefined}
                  step={def.kind === "number" ? "any" : undefined}
                  value={condition.value}
                  onChange={(event) => updateCondition(index, { value: event.target.value })}
                  placeholder={def.kind === "number" ? "数值" : "UUID"}
                  aria-label={`条件 ${index + 1} 取值`}
                  className="min-w-0 flex-1 rounded-lg border border-line bg-surface px-2 py-1 text-xs text-ink outline-none placeholder:text-ink-3 focus:border-brand focus:ring-2 focus:ring-brand-ring"
                />
              )}

              <button
                type="button"
                className="btn-ghost px-2 py-1 text-xs text-rose-700"
                aria-label={`删除条件 ${index + 1}`}
                onClick={() => onChange({ ...value, conditions: value.conditions.filter((_, i) => i !== index) })}
              >
                删除
              </button>
            </div>
          );
        })}
      </div>

      <button
        type="button"
        className="btn-ghost mt-2 px-2.5 py-1 text-xs"
        disabled={value.conditions.length >= 10}
        onClick={() =>
          onChange({
            ...value,
            conditions: [...value.conditions, { field: "followers", op: "lt", value: "" }],
          })
        }
      >
        添加条件
      </button>
    </div>
  );
}

export function GroupsPanel() {
  const [groups, setGroups] = useState<GroupSummary[] | null>(null);
  const [tags, setTags] = useState<TagItem[]>([]);
  const [accounts, setAccounts] = useState<AccountListItem[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [name, setName] = useState("");
  const [kind, setKind] = useState<GroupKind>("static");
  const [description, setDescription] = useState("");
  const [createDraft, setCreateDraft] = useState<RuleDraft>(emptyDraftFor("followers"));

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<GroupDetail | null>(null);
  const [ruleDraft, setRuleDraft] = useState<RuleDraft | null>(null);
  const [memberAccountId, setMemberAccountId] = useState("");
  const [renameValue, setRenameValue] = useState("");

  const loadList = useCallback(async () => {
    const [groupList, tagList, accountList] = await Promise.all([
      listGroups(),
      listTags(),
      listAccounts({ page_size: 100, sort: "followers", order: "desc" }),
    ]);
    setGroups(groupList.items);
    setTags(tagList.items);
    setAccounts(accountList.items);
  }, []);

  const loadDetail = useCallback(async (groupId: string) => {
    const next = await getGroup(groupId);
    setDetail(next);
    setRenameValue(next.name);
    setMemberAccountId("");
    setRuleDraft(next.kind === "smart" ? ruleToDraft(next.rule_json) : null);
  }, []);

  useEffect(() => {
    void (async () => {
      try {
        await loadList();
      } catch (err) {
        setError(errorMessage(err));
      }
    })();
  }, [loadList]);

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

  const handleCreate = () =>
    run(async () => {
      const cleaned = name.trim();
      if (!cleaned) return;
      let rule: GroupRule | null | undefined;
      if (kind === "smart") {
        const built = draftToRule(createDraft);
        if (!built.rule) {
          setError(built.error ?? "规则无效");
          return;
        }
        rule = built.rule;
      }
      const created = await createGroup({
        name: cleaned,
        kind,
        description: description.trim() || null,
        rule,
      });
      setNotice(
        kind === "smart"
          ? `已创建智能分组「${created.name}」，首次求值匹配 ${created.member_count} 个账号（规则成员）。`
          : `已创建静态分组「${created.name}」。`,
      );
      setName("");
      setDescription("");
      setCreateDraft(emptyDraftFor("followers"));
      setKind("static");
      await loadList();
      setSelectedId(created.id);
      await loadDetail(created.id);
    });

  const handleSelect = (groupId: string) =>
    run(async () => {
      setSelectedId(groupId);
      await loadDetail(groupId);
    });

  const handleRecompute = (group: GroupSummary) =>
    run(async () => {
      const result = await recomputeGroup(group.id);
      setNotice(
        `「${group.name}」重算完成：匹配 ${result.matched}，新增 ${result.added}，移除 ${result.removed}，保留手动 ${result.manual_kept}，当前成员 ${result.member_count}。`,
      );
      await loadList();
      if (selectedId === group.id) await loadDetail(group.id);
    });

  const handleRecomputeAll = () =>
    run(async () => {
      const result = await recomputeAllGroups();
      setNotice(`已重算全部 ${result.groups} 个智能分组。`);
      await loadList();
      if (selectedId) await loadDetail(selectedId);
    });

  const handleDelete = (group: GroupSummary) => {
    if (typeof window !== "undefined") {
      const confirmed = window.confirm(
        `删除分组「${group.name}」？只移除分组成员关系，不会删除账号、作品或标签。`,
      );
      if (!confirmed) return;
    }
    void run(async () => {
      const result = await deleteGroup(group.id);
      setNotice(`已删除分组「${group.name}」，移除 ${result.removed_members} 条成员关系（账号与标签保留）。`);
      if (selectedId === group.id) {
        setSelectedId(null);
        setDetail(null);
        setRuleDraft(null);
      }
      await loadList();
    });
  };

  const handleAddMember = () =>
    run(async () => {
      if (!selectedId) return;
      const accountId = memberAccountId.trim();
      if (!accountId) return;
      const result = await addGroupMember(selectedId, accountId);
      setNotice(
        result.pinned
          ? "已将该规则成员固定为手动成员（后续重算不会移除）。"
          : result.changed
            ? "已手动加入分组。"
            : "该账号已在分组中（手动成员）。",
      );
      setMemberAccountId("");
      await loadList();
      await loadDetail(selectedId);
    });

  const handleRemoveMember = (accountId: string, displayName: string) =>
    run(async () => {
      if (!selectedId) return;
      const result = await removeGroupMember(selectedId, accountId);
      setNotice(
        result.removed
          ? `已移除成员「${displayName}」${detail?.kind === "smart" ? "（若仍满足规则，下次重算会重新加入规则成员）" : ""}。`
          : `「${displayName}」已不在分组中。`,
      );
      await loadList();
      await loadDetail(selectedId);
    });

  const handleSaveRule = () =>
    run(async () => {
      if (!selectedId || !ruleDraft) return;
      const built = draftToRule(ruleDraft);
      if (!built.rule) {
        setError(built.error ?? "规则无效");
        return;
      }
      const updated = await updateGroup(selectedId, { rule: built.rule });
      setNotice(
        updated.recomputed
          ? `规则已保存并立即重算：匹配 ${updated.recomputed.matched}，新增 ${updated.recomputed.added}，移除 ${updated.recomputed.removed}，保留手动 ${updated.recomputed.manual_kept}，当前成员 ${updated.recomputed.member_count}。`
          : "规则已保存。",
      );
      await loadList();
      await loadDetail(selectedId);
    });

  const handleRename = () =>
    run(async () => {
      if (!selectedId || !detail) return;
      const cleaned = renameValue.trim();
      if (!cleaned || cleaned === detail.name) return;
      await updateGroup(selectedId, { name: cleaned });
      setNotice(`分组已重命名为「${cleaned}」。`);
      await loadList();
      await loadDetail(selectedId);
    });

  return (
    <section className="panel p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-base font-semibold text-ink">账号分组（静态 / 智能）</h3>
        </div>
        <button type="button" className="btn-ghost px-3 py-1.5 text-xs" disabled={busy} onClick={() => void handleRecomputeAll()}>
          重算全部智能分组
        </button>
      </div>
      <p className="mt-2 text-sm leading-6 text-ink-2">
        静态分组：手动把账号加入/移出。智能分组：保存固定格式的规则（粉丝区间、近 30 天爆款率、周均更新、角色、标签、赛道），系统按规则求值并按周期（每 6 小时）或手动重算，把匹配账号以「规则成员」写入分组快照；手动加入的成员标记为「手动」并在重算时保留。一个账号可同时属于多个分组；删除分组不会删除账号或标签。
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

      {/* 创建分组 */}
      <div className="mt-4 rounded-lg border border-line bg-surface-2/30 p-4">
        <h4 className="text-sm font-semibold text-ink">新建分组</h4>
        <div className="mt-3 flex flex-col gap-2 sm:flex-row">
          <input
            value={name}
            onChange={(event) => setName(event.target.value)}
            disabled={busy}
            maxLength={40}
            placeholder="分组名称，如：核心对标 / 低粉爆款型"
            aria-label="分组名称"
            className="min-w-0 flex-1 rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink outline-none placeholder:text-ink-3 focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-60"
          />
          <select
            value={kind}
            onChange={(event) => setKind(event.target.value as GroupKind)}
            disabled={busy}
            aria-label="分组类型"
            className="rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-60"
          >
            <option value="static">静态分组（手动入组）</option>
            <option value="smart">智能分组（规则自动）</option>
          </select>
          <input
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            disabled={busy}
            maxLength={200}
            placeholder="说明（可选）"
            aria-label="分组说明"
            className="min-w-0 flex-1 rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink outline-none placeholder:text-ink-3 focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-60"
          />
          <button type="button" className="btn-primary px-4" disabled={busy || !name.trim()} onClick={() => void handleCreate()}>
            {busy ? "处理中…" : "创建分组"}
          </button>
        </div>
        {kind === "smart" ? (
          <RuleDraftEditor value={createDraft} onChange={setCreateDraft} tags={tags} />
        ) : null}
      </div>

      {/* 分组列表 */}
      <div className="mt-5">
        <h4 className="text-sm font-semibold text-ink">
          分组列表{groups ? `（${groups.length}）` : ""}
        </h4>
        {groups === null ? (
          <p className="mt-2 text-xs text-ink-3">正在读取分组…</p>
        ) : groups.length === 0 ? (
          <p className="mt-2 text-xs text-ink-3">还没有分组，可在上方创建静态或智能分组。</p>
        ) : (
          <ul className="mt-3 flex flex-col gap-2">
            {groups.map((group) => (
              <li
                key={group.id}
                className={clsx(
                  "flex flex-wrap items-center gap-2 rounded-lg border px-3 py-2.5 text-[13px]",
                  selectedId === group.id ? "border-brand/40 bg-brand-soft/40" : "border-line bg-surface",
                )}
              >
                <span
                  className={clsx(
                    "chip ring-1 ring-inset",
                    group.kind === "smart"
                      ? "bg-violet-50 text-violet-700 ring-violet-600/20"
                      : "bg-slate-100 text-ink-2 ring-slate-300/60",
                  )}
                >
                  {group.kind === "smart" ? "智能" : "静态"}
                </span>
                <span className="font-medium text-ink">{group.name}</span>
                {group.description ? <span className="text-xs text-ink-3">{group.description}</span> : null}
                <span className="text-xs text-ink-2">
                  成员 {group.member_count}
                  {group.kind === "smart" ? `（规则 ${group.rule_count} · 手动 ${group.manual_count}）` : `（手动 ${group.manual_count}）`}
                </span>
                {group.kind === "smart" ? (
                  <span className="text-xs text-ink-3">最近重算 {formatTime(group.last_recomputed_at)}</span>
                ) : null}
                <span className="ml-auto flex items-center gap-1.5">
                  <button
                    type="button"
                    className="btn-ghost px-2.5 py-1 text-xs"
                    disabled={busy}
                    onClick={() => void handleSelect(group.id)}
                  >
                    {selectedId === group.id ? "刷新详情" : "查看详情"}
                  </button>
                  {group.kind === "smart" ? (
                    <button
                      type="button"
                      className="btn-ghost px-2.5 py-1 text-xs"
                      disabled={busy}
                      onClick={() => void handleRecompute(group)}
                    >
                      重算
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className="btn-ghost px-2.5 py-1 text-xs text-rose-700"
                    disabled={busy}
                    onClick={() => handleDelete(group)}
                  >
                    删除
                  </button>
                </span>
                {group.kind === "smart" && group.rule_json ? (
                  <p className="w-full text-xs leading-5 text-ink-3">规则：{describeRule(group.rule_json)}</p>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* 详情 */}
      {detail ? (
        <div className="mt-5 rounded-lg border border-line p-4">
          <div className="flex flex-wrap items-center gap-2">
            <h4 className="text-sm font-semibold text-ink">
              {detail.name}
              <span className="ml-2 text-xs font-normal text-ink-3">
                {detail.kind === "smart" ? "智能分组" : "静态分组"}
              </span>
            </h4>
            <div className="ml-auto flex flex-wrap items-center gap-1.5">
              <input
                value={renameValue}
                onChange={(event) => setRenameValue(event.target.value)}
                maxLength={40}
                aria-label="重命名分组"
                className="w-40 rounded-lg border border-line bg-surface px-2 py-1 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring"
              />
              <button
                type="button"
                className="btn-ghost px-2.5 py-1 text-xs"
                disabled={busy || !renameValue.trim() || renameValue.trim() === detail.name}
                onClick={() => void handleRename()}
              >
                保存名称
              </button>
            </div>
          </div>

          <div className="mt-3 grid grid-cols-2 gap-3 rounded-lg bg-surface-2/40 p-3 text-[13px] sm:grid-cols-4">
            <div>
              <div className="meta-label">成员</div>
              <div className="mt-1 font-semibold text-ink">
                {detail.stats.member_count}
                <span className="ml-1 text-xs font-normal text-ink-3">
                  （规则 {detail.stats.rule_count} · 手动 {detail.stats.manual_count}）
                </span>
              </div>
            </div>
            <div>
              <div className="meta-label">平均粉丝</div>
              <div className="mt-1 font-semibold tabular-nums text-ink">{formatCount(detail.stats.avg_followers)}</div>
            </div>
            <div>
              <div className="meta-label">粉丝合计</div>
              <div className="mt-1 font-semibold tabular-nums text-ink">{formatCount(detail.stats.total_followers)}</div>
            </div>
            <div>
              <div className="meta-label">角色分布</div>
              <div className="mt-1 flex flex-wrap gap-1 text-xs text-ink-2">
                {ROLE_OPTIONS.filter((role) => (detail.stats.role_counts[role] ?? 0) > 0).map((role) => (
                  <span key={role} className="chip bg-slate-100 text-ink-2">
                    {ROLE_LABELS[role]} {detail.stats.role_counts[role]}
                  </span>
                ))}
                {detail.stats.member_count === 0 ? <span className="text-ink-3">暂无成员</span> : null}
              </div>
            </div>
          </div>

          {detail.kind === "smart" ? (
            <div className="mt-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-xs leading-5 text-ink-2">
                  <span className="font-medium text-ink">当前规则：</span>
                  {describeRule(detail.rule_json)}
                  <span className="ml-2 text-ink-3">最近重算：{formatTime(detail.last_recomputed_at)}</span>
                </p>
                <button
                  type="button"
                  className="btn-ghost px-2.5 py-1 text-xs"
                  disabled={busy}
                  onClick={() => void handleRecompute(detail)}
                >
                  立即重算
                </button>
              </div>
              {ruleDraft ? (
                <>
                  <RuleDraftEditor value={ruleDraft} onChange={setRuleDraft} tags={tags} />
                  <button
                    type="button"
                    className="btn-primary mt-2 px-3 py-1.5 text-xs"
                    disabled={busy}
                    onClick={() => void handleSaveRule()}
                  >
                    保存规则并重算
                  </button>
                </>
              ) : null}
            </div>
          ) : null}

          {/* 成员列表 */}
          <div className="mt-4">
            <h5 className="text-xs font-semibold text-ink-2">成员列表（{detail.members.length}）</h5>
            {detail.members.length === 0 ? (
              <p className="mt-2 text-xs text-ink-3">
                {detail.kind === "smart"
                  ? "当前没有匹配成员；可调整规则后保存重算，或手动加入账号。"
                  : "暂无成员，可在下方选择账号加入。"}
              </p>
            ) : (
              <ul className="mt-2 divide-y divide-line rounded-lg border border-line">
                {detail.members.map((member) => (
                  <li key={member.account_id} className="flex flex-wrap items-center gap-2 px-3 py-2 text-[13px]">
                    {member.avatar_url ? (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img
                        src={member.avatar_url}
                        alt=""
                        className="h-7 w-7 rounded-full border border-line object-cover"
                        referrerPolicy="no-referrer"
                      />
                    ) : (
                      <span className="flex h-7 w-7 items-center justify-center rounded-full bg-slate-100 text-[11px] text-ink-2">
                        {(member.nickname ?? "?").slice(0, 1)}
                      </span>
                    )}
                    <span className="min-w-0 flex-1 truncate font-medium text-ink">
                      {member.nickname || "未命名账号"}
                    </span>
                    <span className="text-xs tabular-nums text-ink-2">粉丝 {formatCount(member.followers)}</span>
                    <span className="chip bg-slate-100 text-xs text-ink-2">{ROLE_LABELS[member.role] ?? member.role}</span>
                    <span
                      className={clsx(
                        "chip ring-1 ring-inset text-xs",
                        member.added_by === "manual"
                          ? "bg-emerald-50 text-emerald-700 ring-emerald-600/20"
                          : "bg-violet-50 text-violet-700 ring-violet-600/20",
                      )}
                    >
                      {member.added_by === "manual" ? "手动" : "规则"}
                    </span>
                    <button
                      type="button"
                      className="btn-ghost px-2 py-1 text-xs text-rose-700"
                      disabled={busy}
                      onClick={() => void handleRemoveMember(member.account_id, member.nickname || member.account_id.slice(0, 8))}
                    >
                      移除
                    </button>
                  </li>
                ))}
              </ul>
            )}

            <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-center">
              {(() => {
                const memberIds = new Set(detail.members.map((member) => member.account_id));
                const availableAccounts = accounts.filter((account) => !memberIds.has(account.id));
                if (accounts.length === 0) {
                  return (
                    <p className="text-xs leading-5 text-ink-3">
                      账号池暂无账号，请先在上方「添加与自动建档」中添加账号后再加入分组。
                    </p>
                  );
                }
                if (availableAccounts.length === 0) {
                  return (
                    <p className="text-xs leading-5 text-ink-3">
                      账号池中的账号均已在该分组中，可在上方成员列表中调整或移除。
                    </p>
                  );
                }
                return (
                  <>
                    <select
                      value={memberAccountId}
                      onChange={(event) => setMemberAccountId(event.target.value)}
                      disabled={busy}
                      aria-label="选择要加入分组的账号"
                      className="min-w-0 flex-1 rounded-lg border border-line bg-surface px-3 py-2 text-xs text-ink outline-none focus:border-brand focus:ring-2 focus:ring-brand-ring disabled:opacity-60"
                    >
                      <option value="">选择要加入分组的账号…</option>
                      {availableAccounts.map((account) => (
                        <option key={account.id} value={account.id}>
                          {(account.nickname || "未命名账号") +
                            (account.douyin_id ? ` · 抖音号 ${account.douyin_id}` : "") +
                            ` · ${ROLE_LABELS[account.role] ?? account.role}` +
                            (account.followers !== null ? ` · 粉丝 ${formatCount(account.followers)}` : "")}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      className="btn-ghost px-3 py-1.5 text-xs"
                      disabled={busy || !memberAccountId}
                      onClick={() => void handleAddMember()}
                    >
                      加入分组
                    </button>
                  </>
                );
              })()}
            </div>
          </div>
        </div>
      ) : null}
    </section>
  );
}
