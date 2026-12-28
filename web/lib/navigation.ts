import type { IconName } from "@/components/icons";

export interface NavItem {
  key: string;
  href: string;
  label: string;
  icon: IconName;
  title: string;
  description: string;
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
        description: "开工前的汇总入口：对标动态、起飞作品、评论需求与选题推进",
      },
      {
        key: "accounts",
        href: "/accounts",
        label: "账号池",
        icon: "accounts",
        title: "账号池",
        description: "对标账号、观察账号与我的账号的统一资产库",
      },
      {
        key: "trends",
        href: "/trends",
        label: "榜单",
        icon: "trends",
        title: "榜单",
        description: "平台热榜、同赛道自建榜与赛道热词",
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
      },
      {
        key: "comments",
        href: "/comments",
        label: "评论洞察",
        icon: "comments",
        title: "评论洞察",
        description: "评论区挖掘：聚类、需求清单、神评与带引用问答",
      },
      {
        key: "demands",
        href: "/demands",
        label: "需求榜",
        icon: "demand",
        title: "需求榜",
        description: "跨作品 / 赛道级评论需求聚合：相似需求簇化、周趋势与一键转灵感",
      },
      {
        key: "inspirations",
        href: "/inspirations",
        label: "灵感选题",
        icon: "inspirations",
        title: "灵感选题",
        description: "灵感卡与选题卡的状态看板",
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
        description: "按月 / 周查看选题排期与发布时间线，支持直接改期",
      },
      {
        key: "reports",
        href: "/reports",
        label: "周报",
        icon: "report",
        title: "周报",
        description: "每周热词、起飞榜、评论需求、选题进展与关键词命中汇总，支持飞书 / 企业微信推送",
      },
      {
        key: "me",
        href: "/me",
        label: "我的账号",
        icon: "me",
        title: "我的账号",
        description: "自有作品数据导入、对标分位对比与 T+1/3/7 复盘",
      },
      {
        key: "jobs",
        href: "/jobs",
        label: "采集任务",
        icon: "jobs",
        title: "采集任务",
        description: "采集队列、尝试记录与失败重试",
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
        description: "查看本地运行状态、服务健康与常用维护入口",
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