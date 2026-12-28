import type { IconName } from "@/components/icons";

export interface NavAction {
  label: string;
  href: string;
}

export interface NavItem {
  key: string;
  href: string;
  label: string;
  icon: IconName;
  title: string;
  description: string;
  /** 所属模块编号（如 T2）或阶段 */
  module: string;
  /** 入口任务编号 */
  taskRef: string;
  /** 对应的 capability 规格目录名（无则为 null） */
  capability: string | null;
  /** 模块摘要（占位页正文） */
  summary: string;
  /** 规划中的能力清单 */
  capabilities: string[];
  /** 空状态引导：下一步做什么 */
  nextStep: string;
  /** 空状态可选主按钮 */
  action?: NavAction;
}

export interface NavSection {
  title: string;
  items: NavItem[];
}

export const NAV_SECTIONS: NavSection[] = [
  {
    title: "工作台",
    items: [
      {
        key: "overview",
        href: "/",
        label: "今日概览",
        icon: "overview",
        title: "今日概览",
        description: "开工前的汇总入口：对标动态、起飞作品、新热词与评论需求",
        module: "P1 / 跨模块",
        taskRef: "T4 / T6 完成后回填",
        capability: null,
        summary:
          "把每天需要关注的变化集中在一屏：哪些对标作品在起飞、评论区冒出了什么新需求、赛道热词有什么变化、哪些选题卡需要推进。当前作为各模块入口的过渡页，每日简报（P1）上线后由真实数据填充。",
        capabilities: ["对标动态与起飞作品摘要", "新热词与热榜命中", "评论需求与待办选题", "每日简报与消费（P1）"],
        nextStep: "先到「账号池」添加 3–5 个对标账号；账号与作品数据就位后，这里会汇总值得关注的变化。",
        action: { label: "前往账号池", href: "/accounts" },
      },
      {
        key: "accounts",
        href: "/accounts",
        label: "账号池",
        icon: "accounts",
        title: "账号池",
        description: "对标账号、观察账号与我的账号的统一资产库",
        module: "T2",
        taskRef: "T2-F1",
        capability: "account-library",
        summary:
          "把你在意的对标账号、跨界参考与自有账号收进同一个池子：粘贴主页链接即可建档，打标签、分组，查看粉丝走势与账号画像卡。",
        capabilities: [
          "粘贴链接添加与自动建档",
          "角色与采集状态管理（对标 / 跨界 / 观察 / 我的 / 已弃用）",
          "系统自动标签（量级 / 更新频率 / 爆款率 / 内容形式）+ 自定义标签",
          "静态分组与智能分组",
          "粉丝快照与账号画像卡",
          "批量打标 / 入组 / 暂停 / 导出",
        ],
        nextStep:
          "完成 T2-F1 后，可在此粘贴抖音主页链接（或分享口令）完成第一次建档；建档前需先完成采集器接入（T1-F1）。",
      },
      {
        key: "trends",
        href: "/trends",
        label: "榜单",
        icon: "trends",
        title: "榜单",
        description: "平台热榜、同赛道自建榜与赛道热词",
        module: "T4",
        taskRef: "T4-F1",
        capability: "trend-radar",
        summary:
          "回答两个问题：平台正在推什么（热榜 / 热搜快照），同赛道什么在起飞（起飞榜、低粉爆款榜、高互动榜、神评榜与赛道热词）。",
        capabilities: [
          "平台热榜 / 热搜快照与历史批次",
          "自建榜：起飞榜 · 低粉爆款榜 · 高互动榜 · 神评榜",
          "赛道热词周环比与新词识别",
          "关键词 / 订阅词命中高亮",
          "榜单条目一键转灵感",
        ],
        nextStep:
          "完成 T4 后，这里将展示最近 24 个快照批次的热榜与按赛道筛选的自建榜；此前可先阅读趋势雷达规格了解判定口径。",
      },
    ],
  },
  {
    title: "内容资产",
    items: [
      {
        key: "works",
        href: "/works",
        label: "作品库",
        icon: "works",
        title: "作品库",
        description: "对标作品检索、指标与爆款拆解的数据底座",
        module: "T3",
        taskRef: "T3-F1",
        capability: "work-library",
        summary:
          "集中查看已采集的对标作品：按账号、标签、爆款指数、是否起飞筛选，点开看快照曲线；值得研究的作品一键转为灵感卡。",
        capabilities: [
          "作品发现与快照追踪（0–72h 高频、3–7 天每日）",
          "爆款指数 / 起飞指数 / 互动率",
          "多维筛选与排序",
          "作品详情与快照曲线",
          "收藏、拆解标记与一键转灵感",
        ],
        nextStep:
          "T3 完成后，新采集的对标作品会出现在这里；届时可按「爆款指数 ≥ 90」或「起飞中」快速找到值得拆解的样本。",
      },
      {
        key: "comments",
        href: "/comments",
        label: "评论洞察",
        icon: "comments",
        title: "评论洞察",
        description: "评论区挖掘：聚类、需求清单、神评与带引用问答",
        module: "T6",
        taskRef: "T6-F1",
        capability: "comment-insights",
        summary:
          "把评论区从情绪场变成选题需求清单：对高价值作品采集评论（含二级回复），按 8 类意图聚类，提取显式需求与高赞神评，并支持带原文引用的问答。",
        capabilities: [
          "高价值作品评论采集与状态",
          "评论层级、筛选与导出",
          "语义聚类与 8 类意图标注",
          "需求清单与评论区选题",
          "高赞神评识别",
          "带引用的评论问答",
        ],
        nextStep:
          "评论只对「高价值作品」采集（爆款指数 ≥ 90、起飞榜或手动指定）；T6 上线后可在作品详情里发起第一条评论采集。",
      },
      {
        key: "demands",
        href: "/demands",
        label: "需求榜",
        icon: "demand",
        title: "需求榜",
        description: "跨作品/赛道级评论需求聚合：相似需求簇化、周趋势与一键转灵感",
        module: "P1 / F3",
        taskRef: "P1-F3",
        capability: "demand-aggregation",
        summary:
          "把单作品评论区的需求清单汇总成赛道需求榜：相似需求自动合并计数，标注涉及作品与本周趋势，可直接转成灵感卡。",
        capabilities: ["相似需求簇化聚合", "赛道过滤与时间窗口", "近 8 周需求趋势", "需求簇一键转灵感"],
        nextStep: "先在评论洞察页对高价值作品完成评论采集与需求聚类，这里会自动汇总成赛道需求榜。",
        action: { label: "前往评论洞察", href: "/comments" },
      },
      {
        key: "inspirations",
        href: "/inspirations",
        label: "灵感选题",
        icon: "inspirations",
        title: "灵感选题",
        description: "灵感卡与选题卡的状态看板",
        module: "T7",
        taskRef: "T7-F1",
        capability: "inspiration-topics",
        summary:
          "承接来自作品、拆解、评论、热榜与热词的操作灵感，合并成选题卡，并沿「待评估 → 已排期 → 脚本中 → 已发布 → 已复盘」推进。",
        capabilities: [
          "灵感卡与状态审计",
          "跨来源统一创建（作品 / 评论 / 热榜 / 热词 / 手动）",
          "选题卡合并与完整来源链",
          "看板视图与合法状态迁移",
          "已发布关联我的作品",
        ],
        nextStep:
          "T7 完成后，这里会出现按状态分列的看板；在此之前可先通过账号池与作品库把对标数据准备好。",
      },
    ],
  },
  {
    title: "账号与任务",
    items: [
      {
        key: "calendar",
        href: "/calendar",
        label: "内容日历",
        icon: "calendar",
        title: "内容日历",
        description: "按月/周查看选题排期与发布时间线，支持直接改期",
        module: "P1 / F6",
        taskRef: "P1-F6",
        capability: "content-calendar",
        summary:
          "把选题卡的排期（planned_date）与已发布时间放进同一张月历/周日历：拖不开的排期一眼看清，点选题即可改期。",
        capabilities: ["月/周视图切换", "排期与已发布分桶", "点击选题改期", "跳转选题所在灵感页"],
        nextStep: "先在灵感选题页给选题卡填上计划日期，回到这里即可看到日历排期。",
        action: { label: "前往灵感选题", href: "/inspirations" },
      },
      {
        key: "reports",
        href: "/reports",
        label: "周报",
        icon: "report",
        title: "周报",
        description: "每周热词、起飞榜、评论需求、选题进展与关键词命中汇总，支持飞书/企业微信推送",
        module: "P1 / F4",
        taskRef: "P1-F4",
        capability: "weekly-report",
        summary:
          "把一周的变化收进一份可追溯的周报：热词 Top 10、起飞榜 Top 10、需求榜 Top 10、选题进展与关键词命中，可复制摘要或推送到飞书/企业微信。",
        capabilities: ["周报生成与幂等持久化", "五段内容汇总与纯文本摘要", "飞书/企业微信 Webhook 推送", "周一 08:30 定时生成与自动推送"],
        nextStep: "点击「生成上周周报」即可产出第一份周报；如需推送，请配置 REPORT_FEISHU_WEBHOOK / REPORT_WECOM_WEBHOOK 环境变量。",
      },
      {
        key: "me",
        href: "/me",
        label: "我的账号",
        icon: "me",
        title: "我的账号",
        description: "自有作品数据导入、对标分位对比与 T+1/3/7 复盘",
        module: "T8",
        taskRef: "T8-F1",
        capability: "own-account-review",
        summary:
          "把自己的作品数据放进同一条尺子里：导入创作者中心导出的指标，与同赛道对标池对比分位，并跟踪发布后 2h/24h/72h/7d 的走势。",
        capabilities: [
          "我的账号绑定",
          "我的作品导入与手动维护",
          "对标分位对比与口径说明",
          "T+1/3/7 跟踪与超预期判定",
          "归因标签与我的评论回流",
        ],
        nextStep:
          "T8 完成后，可在此上传创作者中心导出的作品数据（CSV / Excel）开始复盘；样本不足时会明确提示，不会给出误导性分位。",
      },
      {
        key: "jobs",
        href: "/jobs",
        label: "采集任务",
        icon: "jobs",
        title: "采集任务",
        description: "采集队列、尝试记录与失败重试",
        module: "T1",
        taskRef: "T1-F6",
        capability: "collector",
        summary:
          "所有后台采集的可见窗口：哪些任务在排队、哪些失败、失败在哪个采集器与 HTTP 状态，并支持手动重试或取消。",
        capabilities: [
          "任务队列、优先级与活跃去重",
          "退避重试与 dead 标记",
          "按能力路由的采集适配层",
          "手动重试 / 取消",
          "每次尝试的耗时、状态与条目数记录",
        ],
        nextStep:
          "T1 完成后，这里会展示账号同步、作品发现、快照与热榜等任务的实时状态；每条失败任务可展开查看每次尝试的原因。",
      },
    ],
  },
  {
    title: "系统",
    items: [
      {
        key: "settings",
        href: "/settings",
        label: "设置",
        icon: "settings",
        title: "设置",
        description: "本地配置、LLM 预算、迁移状态与数据管理",
        module: "T0–T5",
        taskRef: "T0-F3 起",
        capability: "product-foundations",
        summary:
          "查看当前本地运行配置：LLM 模型与每日 token 上限（env / app_settings / 默认值的生效来源）、采集器地址、数据库迁移状态与数据导出入口。",
        capabilities: [
          "运行配置与生效来源（env > app_settings > 默认值）",
          "LLM 预算与用量（T5）",
          "采集器连接与能力映射（T1）",
          "迁移状态查询（T0-F2 已有 CLI）",
          "导出 / 备份与恢复（T9）",
        ],
        nextStep:
          "本页的只读配置视图会随 T1 / T5 逐步补齐；当前已可查看 API 健康状态（顶栏）与系统组件规范预览（下方）。",
      },
    ],
  },
];

export const NAV_ITEMS: NavItem[] = NAV_SECTIONS.flatMap((section) => section.items);

export function getNavItem(key: string): NavItem {
  const item = NAV_ITEMS.find((candidate) => candidate.key === key);
  if (!item) {
    throw new Error(`Unknown nav key: ${key}`);
  }
  return item;
}

/** 按 pathname 找到当前导航项（最长前缀匹配，"/" 仅精确匹配）。 */
export function findNavItem(pathname: string): NavItem {
  const matches = NAV_ITEMS.filter((item) => {
    if (item.href === "/") {
      return pathname === "/";
    }
    return pathname === item.href || pathname.startsWith(`${item.href}/`);
  });
  if (matches.length === 0) {
    return NAV_ITEMS[0];
  }
  return matches.sort((a, b) => b.href.length - a.href.length)[0];
}
