"use client";

import { usePathname } from "next/navigation";
import { ApiStatus } from "@/components/layout/ApiStatus";
import { findNavItem } from "@/lib/navigation";

export function Topbar() {
  const pathname = usePathname();
  const item = findNavItem(pathname);

  return (
    <header className="sticky top-0 z-10 flex h-16 items-center justify-between gap-4 border-b border-line bg-bg/85 px-8 backdrop-blur">
      <div className="min-w-0">
        <h1 className="truncate text-[17px] font-semibold tracking-tight text-ink">{item.title}</h1>
        <p className="truncate text-xs text-ink-3">{item.description}</p>
      </div>
      <div className="flex shrink-0 items-center gap-2">
        <span className="chip border border-line bg-surface text-ink-2">本地工作台</span>
        <ApiStatus />
      </div>
    </header>
  );
}
