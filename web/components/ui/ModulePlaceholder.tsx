import Link from "next/link";
import type { ReactNode } from "react";
import { Icon } from "@/components/icons";
import { EmptyState } from "@/components/ui/EmptyState";
import { getNavItem } from "@/lib/navigation";

/**
 * 模块占位页（T0-F4）：说明「这里将有什么、现在缺什么、下一步做什么」，
 * 数据接入后由各模块的真实页面替换。
 */
export function ModulePlaceholder({
  navKey,
  children,
}: {
  navKey: string;
  children?: ReactNode;
}) {
  const item = getNavItem(navKey);
  const specRef = item.capability ? `specs/${item.capability}/spec.md` : null;
  const specRefFull = item.capability
    ? `openspec/changes/tracklens-product/specs/${item.capability}/spec.md`
    : undefined;

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-5">
      <section className="panel p-6">
        <div className="flex flex-wrap items-center gap-2">
          <span className="chip bg-brand-soft text-brand-strong">模块 {item.module}</span>
          <span className="chip bg-slate-100 text-ink-2">开发中 · 占位页</span>
          {item.capability ? (
            <span className="chip bg-emerald-50 text-emerald-700">能力规格 {item.capability}</span>
          ) : null}
        </div>
        <h2 className="mt-4 text-xl font-semibold tracking-tight text-ink">{item.title}</h2>
        <p className="mt-2 max-w-3xl text-sm leading-6 text-ink-2">{item.summary}</p>
        <dl className="mt-5 grid grid-cols-1 gap-4 border-t border-line pt-4 sm:grid-cols-3">
          <div>
            <dt className="meta-label">入口任务</dt>
            <dd className="mt-1 font-mono text-[13px] text-ink">{item.taskRef}</dd>
          </div>
          <div className="min-w-0">
            <dt className="meta-label">能力规格</dt>
            <dd
              title={specRefFull}
              className="mt-1 break-words font-mono text-[12px] leading-5 text-ink"
            >
              {specRef ?? "跨模块（暂无独立规格）"}
            </dd>
          </div>
          <div>
            <dt className="meta-label">当前状态</dt>
            <dd className="mt-1 text-[13px] text-ink">规划完成，待开发</dd>
          </div>
        </dl>
      </section>

      <section className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <div className="panel p-6">
          <h3 className="text-sm font-semibold text-ink">规划中的能力</h3>
          <ul className="mt-4 space-y-2.5">
            {item.capabilities.map((capability) => (
              <li
                key={capability}
                className="flex items-start gap-2.5 text-[13px] leading-6 text-ink-2"
              >
                <span className="mt-1 flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-brand-soft text-brand">
                  <Icon name="check" className="h-3 w-3" />
                </span>
                <span>{capability}</span>
              </li>
            ))}
          </ul>
        </div>

        <EmptyState
          icon={item.icon}
          title="这里还没有数据"
          description={item.nextStep}
          note="本页是 T0-F4 的模块占位与空状态引导；对应任务完成后将展示真实内容。"
          action={
            item.action ? (
              <Link className="btn-primary" href={item.action.href}>
                {item.action.label}
              </Link>
            ) : undefined
          }
        />
      </section>

      {children}
    </div>
  );
}
