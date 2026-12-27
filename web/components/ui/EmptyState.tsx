import type { ReactNode } from "react";
import clsx from "clsx";
import { Icon, type IconName } from "@/components/icons";

export function EmptyState({
  title,
  description,
  note,
  action,
  icon = "spark",
  className,
}: {
  title: string;
  description: string;
  note?: string;
  action?: ReactNode;
  icon?: IconName;
  className?: string;
}) {
  return (
    <div
      className={clsx(
        "flex h-full flex-col items-center justify-center rounded-xl border border-dashed border-line-strong bg-surface-2/60 px-6 py-10 text-center",
        className,
      )}
    >
      <div className="flex h-10 w-10 items-center justify-center rounded-full bg-brand-soft text-brand">
        <Icon name={icon} className="h-5 w-5" />
      </div>
      <h3 className="mt-3 text-sm font-semibold text-ink">{title}</h3>
      <p className="mt-1.5 max-w-md text-[13px] leading-6 text-ink-2">{description}</p>
      {note ? <p className="mt-2 max-w-md text-xs leading-5 text-ink-3">{note}</p> : null}
      {action ? <div className="mt-4">{action}</div> : null}
    </div>
  );
}
