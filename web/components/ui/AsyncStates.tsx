import type { ReactNode } from "react";
import clsx from "clsx";

export function LoadingBlock({
  rows = 3,
  className,
}: {
  rows?: number;
  className?: string;
}) {
  return (
    <div role="status" aria-busy="true" aria-label="加载中" className={clsx("space-y-3", className)}>
      {Array.from({ length: rows }).map((_, index) => (
        <div
          key={index}
          className={clsx(
            "skeleton h-4",
            index === 0 ? "w-2/3" : index % 2 === 0 ? "w-full" : "w-5/6",
          )}
        />
      ))}
    </div>
  );
}

export function ErrorBlock({
  title = "加载失败",
  message,
  code,
  requestId,
  action,
  className,
}: {
  title?: string;
  message: string;
  code?: string | null;
  requestId?: string | null;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div
      role="alert"
      className={clsx("rounded-xl border border-rose-200 bg-rose-50/70 px-5 py-4", className)}
    >
      <p className="text-sm font-semibold text-rose-800">{title}</p>
      <p className="mt-1 text-[13px] leading-6 text-rose-700">{message}</p>
      {code || requestId ? (
        <p className="mt-2 font-mono text-[11px] text-rose-600/90">
          {code ? `code=${code}` : null}
          {code && requestId ? " · " : null}
          {requestId ? `request_id=${requestId}` : null}
        </p>
      ) : null}
      {action ? <div className="mt-3">{action}</div> : null}
    </div>
  );
}
