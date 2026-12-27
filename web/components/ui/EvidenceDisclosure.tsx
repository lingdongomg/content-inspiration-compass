import type { ReactNode } from "react";

/**
 * 「查看依据」折叠区（T0-F4 规范）：
 * 所有 AI 结论、灵感卡、拆解报告与评论问答都必须能用它展开原文出处；默认收起。
 */
export function EvidenceDisclosure({
  summary = "查看依据",
  count,
  children,
}: {
  summary?: string;
  count?: number;
  children: ReactNode;
}) {
  return (
    <details className="group rounded-lg border border-line bg-surface-2/70 px-3 py-2 text-[13px] text-ink-2 open:bg-surface">
      <summary className="flex cursor-pointer list-none items-center gap-1.5 font-medium text-brand-strong [&::-webkit-details-marker]:hidden">
        <svg
          viewBox="0 0 12 12"
          aria-hidden="true"
          className="h-3 w-3 shrink-0 transition-transform group-open:rotate-90"
        >
          <path
            d="M4 2.5 8 6 4 9.5"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.5"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
        <span>
          {summary}
          {typeof count === "number" ? `（${count} 条引用）` : ""}
        </span>
      </summary>
      <div className="mt-2 space-y-2 border-t border-line pt-2 leading-6">{children}</div>
    </details>
  );
}
