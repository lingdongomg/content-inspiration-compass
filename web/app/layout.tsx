import type { Metadata } from "next";
import type { ReactNode } from "react";

export const metadata: Metadata = {
  title: "灵感罗盘 TrackLens",
  description: "同赛道内容创作情报工作台：对标账号池、榜单流行、评论区挖掘、灵感选题与自有账号复盘。",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="zh-CN">
      <body
        style={{
          margin: 0,
          minHeight: "100vh",
          fontFamily:
            "system-ui, -apple-system, 'Segoe UI', 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', sans-serif",
          background: "#0f1115",
          color: "#e8eaf0",
          lineHeight: 1.7,
        }}
      >
        {children}
      </body>
    </html>
  );
}
