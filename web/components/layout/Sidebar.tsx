import { Icon } from "@/components/icons";
import { SidebarNav } from "@/components/layout/SidebarNav";

export function Sidebar() {
  return (
    <aside className="sticky top-0 flex h-screen w-[232px] shrink-0 flex-col bg-sidebar text-sidebar-text">
      <div className="flex items-center gap-2.5 px-5 pb-3 pt-5">
        <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-brand text-white shadow-sm">
          <Icon name="compass" className="h-[18px] w-[18px]" />
        </span>
        <div className="leading-tight">
          <p className="text-[15px] font-semibold tracking-wide text-white">灵感罗盘</p>
          <p className="mt-0.5 text-[11px] text-sidebar-muted">TrackLens · 创作情报台</p>
        </div>
      </div>

      <SidebarNav />

      <div className="border-t border-white/10 px-5 py-4">
        <p className="text-[11px] text-sidebar-muted">P0 开发中 · v0.1.0</p>
        <p className="mt-1 text-[11px] text-sidebar-muted">本地模式 · 数据不出本机</p>
      </div>
    </aside>
  );
}
