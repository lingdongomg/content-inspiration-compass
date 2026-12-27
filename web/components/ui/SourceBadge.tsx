import clsx from "clsx";

export type SourceType = "work" | "comment" | "hot_item" | "hot_word" | "manual";

const SOURCE_META: Record<SourceType, { label: string; className: string }> = {
  work: { label: "作品", className: "bg-sky-50 text-sky-700 ring-sky-600/15" },
  comment: { label: "评论", className: "bg-violet-50 text-violet-700 ring-violet-600/15" },
  hot_item: { label: "热榜", className: "bg-amber-50 text-amber-800 ring-amber-600/15" },
  hot_word: { label: "热词", className: "bg-teal-50 text-teal-700 ring-teal-600/15" },
  manual: { label: "手动", className: "bg-slate-100 text-slate-600 ring-slate-500/15" },
};

export function SourceBadge({
  type,
  href,
  className,
}: {
  type: SourceType;
  href?: string;
  className?: string;
}) {
  const meta = SOURCE_META[type];
  const badge = (
    <span
      className={clsx(
        "inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ring-inset",
        meta.className,
      )}
      title={`来源类型：${meta.label}`}
    >
      来源 · {meta.label}
    </span>
  );

  if (!href) {
    return <span className={className}>{badge}</span>;
  }
  return (
    <a
      href={href}
      className={clsx(
        "inline-flex rounded-full hover:opacity-80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-ring",
        className,
      )}
      title={`跳转到来源：${meta.label}`}
    >
      {badge}
    </a>
  );
}
