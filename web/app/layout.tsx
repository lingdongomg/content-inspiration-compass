import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./globals.css";
import { Sidebar } from "@/components/layout/Sidebar";
import { Topbar } from "@/components/layout/Topbar";

export const metadata: Metadata = {
  title: "灵感罗盘 TrackLens",
  description:
    "同赛道内容创作情报工作台：对标账号池、榜单流行、评论区挖掘、灵感选题与自有账号复盘。",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="zh-CN">
      <body className="min-h-screen bg-bg font-sans text-ink antialiased">
        <div className="flex min-h-screen">
          <Sidebar />
          <div className="flex min-w-0 flex-1 flex-col">
            <Topbar />
            <main className="flex-1 px-8 py-7">{children}</main>
          </div>
        </div>
      </body>
    </html>
  );
}
