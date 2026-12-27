export default function HomePage() {
  return (
    <main
      style={{
        maxWidth: 880,
        margin: "0 auto",
        padding: "72px 24px 48px",
      }}
    >
      <p style={{ margin: 0, fontSize: 13, letterSpacing: "0.12em", color: "#8b93a7" }}>
        CONTENT INSPIRATION COMPASS
      </p>
      <h1 style={{ margin: "12px 0 8px", fontSize: 40, lineHeight: 1.2, fontWeight: 600 }}>
        灵感罗盘 · TrackLens
      </h1>
      <p style={{ margin: 0, fontSize: 17, color: "#b6bdce", maxWidth: 640 }}>
        同赛道内容创作情报工作台：把对标账号池、平台榜单与对标作品评论区，加工成可追溯的选题灵感与爆款拆解，并用数据复盘自己的账号。
      </p>

      <section
        style={{
          marginTop: 40,
          padding: 20,
          border: "1px solid #262b36",
          borderRadius: 12,
          background: "#151922",
        }}
      >
        <h2 style={{ margin: "0 0 8px", fontSize: 16, fontWeight: 600 }}>当前阶段：T0 工程骨架</h2>
        <p style={{ margin: 0, fontSize: 14, color: "#9aa3b7" }}>
          本页为最小可运行占位页。账号池、榜单、作品库、评论洞察、灵感选题等页面将在 T0-F4 起逐步落地；开发进度以仓库内
          <code style={{ margin: "0 4px", color: "#d6dcf0" }}>openspec/changes/tracklens-product/tasks.md</code>
          为准。
        </p>
      </section>

      <ul style={{ marginTop: 28, paddingLeft: 20, fontSize: 14, color: "#8b93a7" }}>
        <li>本地优先：数据留在本机 PostgreSQL，不做云托管</li>
        <li>不做自动发布、不做自动私信互动、不做账号群控</li>
        <li>仅面向抖音公开数据的个人创作辅助，非官方产品</li>
      </ul>
    </main>
  );
}
