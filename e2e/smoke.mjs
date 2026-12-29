/**
 * TrackLens T9-F1 端到端冒烟验收脚本（Playwright 驱动本机 Edge，无浏览器下载）
 *
 * 运行：
 *   cd e2e && npm install && node smoke.mjs
 * 环境变量：
 *   APP_URL  默认 http://127.0.0.1:3000
 *   API_URL  默认 http://127.0.0.1:8100
 *   EDGE_PATH 默认 C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe
 *   SMOKE_WORK_ID / SMOKE_MY_WORK_ID 可选：指定已有评论的作品 / 我的作品
 *
 * 覆盖关键旅程：首页与导航 → 账号池 → 作品库/详情 → 榜单三 Tab → 评论洞察（列表/导出/聚类/问答失败态）
 * → 灵感卡新建 → 合并生成选题卡 → 合法状态流转（待评估→已排期→脚本中→已发布+关联我的作品）→ 我的账号概览/复盘详情
 * → 采集任务中心/数据导入 → 空态/失败态抽检（不存在作品 404、评论加载失败）。
 * 产物：docs/research/assets/T9-smoke/*.png 与 report.json
 */
import { chromium } from "playwright-core";
import { mkdirSync, writeFileSync, existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const APP_URL = (process.env.APP_URL || "http://127.0.0.1:3000").replace(/\/+$/, "");
const API_URL = (process.env.API_URL || "http://127.0.0.1:8100").replace(/\/+$/, "");
const EDGE_PATH =
  process.env.EDGE_PATH || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const SHOT_DIR = path.resolve(__dirname, "..", "docs", "research", "assets", "T9-smoke");
mkdirSync(SHOT_DIR, { recursive: true });

const results = [];
const pageErrors = [];
const startedAt = new Date();

async function api(pathname, options = {}) {
  const res = await fetch(`${API_URL}${pathname}`, options);
  const text = await res.text();
  let json = null;
  try {
    json = text ? JSON.parse(text) : null;
  } catch {
    json = null;
  }
  return { status: res.status, json, text, headers: res.headers };
}

function record(name, status, detail, ms, screenshot) {
  results.push({ name, status, detail, duration_ms: ms, screenshot });
  const tag = status === "passed" ? "PASS" : "FAIL";
  console.log(`[${tag}] ${name} (${ms}ms) — ${detail}${screenshot ? ` · ${screenshot}` : ""}`);
}

async function step(name, fn) {
  const started = Date.now();
  try {
    const detail = await fn();
    record(name, "passed", detail || "ok", Date.now() - started);
    return { ok: true, detail };
  } catch (err) {
    let shot = null;
    try {
      shot = path.basename(await globalPage.screenshot({ path: path.join(SHOT_DIR, `FAILED-${results.length + 1}.png`), fullPage: false }));
    } catch {
      /* ignore */
    }
    record(name, "failed", String(err && err.message ? err.message : err).slice(0, 500), Date.now() - started, shot);
    return { ok: false };
  }
}

let globalPage = null;
const shot = async (page, name) => {
  const file = `${name}.png`;
  await page.screenshot({ path: path.join(SHOT_DIR, file), fullPage: true });
  return file;
};
const waitText = async (page, text, timeout = 15000) => {
  await page.getByText(text, { exact: false }).first().waitFor({ state: "visible", timeout });
};
const clickButton = async (page, name, timeout = 12000) => {
  await page.getByRole("button", { name }).first().click({ timeout });
};

async function main() {
  if (!existsSync(EDGE_PATH)) throw new Error(`未找到 Edge：${EDGE_PATH}`);
  const browser = await chromium.launch({ executablePath: EDGE_PATH, headless: true, args: ["--no-sandbox", "--disable-gpu"] });
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, locale: "zh-CN" });
  const page = await context.newPage();
  globalPage = page;
  page.on("pageerror", (err) => pageErrors.push(`pageerror: ${String(err).slice(0, 300)}`));

  // 基础 API 数据发现
  const health = await api("/api/health");
  const worksResp = await api("/api/works?page_size=100");
  const works = worksResp.json?.items ?? [];
  const myWorksResp = await api("/api/me/works?page_size=50");
  const myWorks = myWorksResp.json?.items ?? [];

  // ---------------------------------------------------------------- 1. 健康检查
  await step("API 健康检查", async () => {
    if (health.status !== 200 || health.json?.status !== "ok") throw new Error(`health=${health.status} ${health.text.slice(0, 120)}`);
    return `status=ok；版本 ${health.json.version}；DB ${health.json.checks?.database?.status} / Redis ${health.json.checks?.redis?.status}`;
  });

  // ---------------------------------------------------------------- 2. 首页与导航
  await step("首页与 9 个一级导航可达", async () => {
    await page.goto(`${APP_URL}/`, { waitUntil: "domcontentloaded" });
    await waitText(page, "今日概览");
    for (const label of ["今日概览", "账号池", "榜单", "作品库", "评论洞察", "灵感选题", "我的账号", "采集任务", "设置"]) {
      await page.getByRole("link", { name: new RegExp(label) }).first().waitFor({ state: "visible", timeout: 8000 });
    }
    return "9 个一级入口可见 · " + (await shot(page, "01-home"));
  });

  // ---------------------------------------------------------------- 3. 账号池
  await step("账号池列表加载", async () => {
    await page.goto(`${APP_URL}/accounts`, { waitUntil: "domcontentloaded" });
    await waitText(page, "账号池");
    await page.waitForFunction(() => document.body.innerText.includes("粉丝") && document.querySelectorAll("table tbody tr").length > 0, null, { timeout: 15000 });
    const rows = await page.locator("table tbody tr").count();
    return `账号表 ${rows} 行 · ` + (await shot(page, "02-accounts"));
  });

  // ---------------------------------------------------------------- 4. 作品库 + 作品详情
  await step("作品库列表", async () => {
    await page.goto(`${APP_URL}/works`, { waitUntil: "domcontentloaded" });
    await waitText(page, "作品库");
    await page.waitForFunction(() => document.body.innerText.includes("共") && document.body.innerText.includes("条作品"), null, { timeout: 15000 });
    return (await shot(page, "03-works"));
  });

  const sampleWorkId = works[0]?.id;
  await step("作品详情（指标 / 快照曲线 / 转写与拆解入口）", async () => {
    if (!sampleWorkId) throw new Error("API 无作品");
    await page.goto(`${APP_URL}/works/${sampleWorkId}`, { waitUntil: "domcontentloaded" });
    await waitText(page, "派生指标");
    await waitText(page, "快照曲线");
    await waitText(page, "文案转写与爆款拆解");
    await waitText(page, "后续处理入口");
    return (await shot(page, "04-work-detail"));
  });

  // ---------------------------------------------------------------- 5. 榜单（自建榜 / 平台热榜 / 赛道热词）
  await step("榜单页三 Tab（自建榜 / 平台热榜 / 赛道热词）", async () => {
    await page.goto(`${APP_URL}/trends`, { waitUntil: "domcontentloaded" });
    await waitText(page, "自建榜");
    await page.waitForFunction(() => document.body.innerText.includes("起飞榜"), null, { timeout: 12000 });
    await clickButton(page, /^平台热榜$/);
    await page.waitForFunction(() => document.body.innerText.includes("槽位") || document.body.innerText.includes("最近快照") || document.body.innerText.includes("批次"), null, { timeout: 15000 });
    await clickButton(page, /^赛道热词$/);
    await page.waitForTimeout(1000);
    await page.waitForFunction(() => document.body.innerText.includes("热词"), null, { timeout: 12000 });
    return (await shot(page, "05-trends"));
  });

  // ---------------------------------------------------------------- 6. 评论洞察
  let commentWorkId = process.env.SMOKE_WORK_ID || null;
  if (!commentWorkId) {
    for (const w of works) {
      const st = await api(`/api/works/${w.id}/comments/status`);
      if ((st.json?.collected_total ?? 0) > 0) {
        commentWorkId = w.id;
        break;
      }
    }
    // 若演示库中没有已采评论的作品，则对第一条作品触发一次真实采集并等待完成
    if (!commentWorkId && works[0]) {
      const triggered = await api(`/api/works/${works[0].id}/comments/sync`, { method: "POST" });
      if (triggered.status === 202) {
        for (let i = 0; i < 20; i += 1) {
          await new Promise((r) => setTimeout(r, 2000));
          const st = await api(`/api/works/${works[0].id}/comments/status`);
          if (st.json?.status === "done" && (st.json?.collected_total ?? 0) > 0) {
            commentWorkId = works[0].id;
            break;
          }
          if (st.json?.status === "failed") break;
        }
      }
    }
  }
  await step("评论洞察：评论列表 / 层级 / 导出", async () => {
    if (!commentWorkId) throw new Error("未找到已采集评论的作品（可先到作品详情点击「采集评论」）");
    const st = await api(`/api/works/${commentWorkId}/comments/status`);
    if (st.json?.status !== "done") throw new Error(`评论状态为 ${st.json?.status}，非 done`);
    await page.goto(`${APP_URL}/comments?work=${commentWorkId}`, { waitUntil: "domcontentloaded" });
    await waitText(page, "评论洞察");
    await waitText(page, "评论列表");
    await page.waitForFunction(() => document.body.innerText.includes("已采") || document.body.innerText.includes("未采"), null, { timeout: 12000 });
    await waitText(page, "规则标注", 15000).catch(async () => {
      await waitText(page, "语义标注", 5000);
    });
    await waitText(page, "导出 CSV");
    await waitText(page, "导出 Excel");
    await waitText(page, "脱敏 CSV");
    // 导出链接可用性（沿用当前筛选，CSV 行数头存在）
    const exportHref = await page.locator("a", { hasText: "导出 CSV" }).first().getAttribute("href");
    const exportRes = await fetch(exportHref);
    if (exportRes.status !== 200) throw new Error(`导出 CSV 返回 ${exportRes.status}`);
    const exportRows = exportRes.headers.get("x-export-rows");
    const exportText = await exportRes.text();
    if (!exportText.includes("正文") || !exportText.includes("意图标签")) throw new Error("导出 CSV 缺少正文/意图标签列");
    return `${st.json.collected_total} 条已采评论 · 导出 CSV 200（X-Export-Rows=${exportRows}）· ` + (await shot(page, "06-comments-list"));
  });

  await step("评论洞察：聚类 / 意图分布 / 需求 / 神评 / 带引用问答（未配置 LLM 失败态）", async () => {
    if (!commentWorkId) throw new Error("无评论作品");
    let insights = (await api(`/api/works/${commentWorkId}/comments/insights`)).json;
    if (!insights || (insights.clusters?.length ?? 0) === 0) {
      await api(`/api/works/${commentWorkId}/comments/cluster`, { method: "POST" });
      for (let i = 0; i < 15; i += 1) {
        await new Promise((r) => setTimeout(r, 2000));
        insights = (await api(`/api/works/${commentWorkId}/comments/insights`)).json;
        if (insights?.cluster_status === "done" || insights?.cluster_status === "failed") break;
      }
      if (insights?.cluster_status !== "done") throw new Error(`聚类未完成：${insights?.cluster_status}`);
    }
    await page.getByRole("button", { name: /^洞察与问答$/ }).click();
    await waitText(page, "8 类意图分布");
    await waitText(page, "评论聚类");
    await waitText(page, "需求清单");
    await waitText(page, "高赞神评");
    await waitText(page, "带引用的评论问答");
    const qaInput = page.getByPlaceholder("例如：用户在评论区最想要什么？");
    await qaInput.fill("用户在评论区最想要什么？");
    await clickButton(page, /^提问$/);
    const outcome = await page.waitForFunction(
      () => {
        const text = document.body.innerText;
        if (text.includes("问答失败") || text.includes("LLM_NOT_CONFIGURED")) return "llm_not_configured";
        if (text.includes("已引用原文回答") || text.includes("无充分依据 · 拒答")) return "answered";
        return false;
      },
      null,
      { timeout: 20000 },
    );
    const mode = await outcome.jsonValue();
    return `聚类 ${insights.clusters.length} 簇 · 需求 ${insights.demands.length} 条 · 神评 ${insights.top_comments.length} 条 · 问答结果=${mode} · ` + (await shot(page, "07-comments-insights"));
  });

  // ---------------------------------------------------------------- 7. 灵感 → 选题 → 发布（关联我的作品）
  const stamp = Date.now().toString().slice(-6);
  const inspirationText = `E2E 冒烟灵感卡：装修预算避坑清单 ${stamp}`;
  let publishedOk = false;
  await step("新建灵感卡 → 转选题 → 看板流转（待评估→已排期→脚本中→已发布+关联我的作品）", async () => {
    await page.goto(`${APP_URL}/inspirations`, { waitUntil: "domcontentloaded" });
    await waitText(page, "灵感与选题");
    await waitText(page, "灵感库");
    await clickButton(page, /新建灵感/);
    await page.getByPlaceholder("摘录 / 灵感原文（必填）").fill(inspirationText);
    await page.getByPlaceholder("我的判断（可选）").fill("冒烟验收自动创建（可忽略）");
    await page.getByPlaceholder("标签（逗号分隔，可选）").fill("E2E, 冒烟");
    await clickButton(page, /^保存灵感卡$/);
    await waitText(page, "已新建手动灵感卡");
    const card = page.locator("article", { hasText: inspirationText }).first();
    await card.waitFor({ state: "visible", timeout: 10000 });
    await card.getByRole("button", { name: "转选题" }).click();
    await waitText(page, "生成选题卡");
    await clickButton(page, /^创建选题卡$/);
    await waitText(page, "已创建选题卡");

    const titleNeedle = inspirationText.slice(0, 16);
    const findCard = async () => {
      await page.waitForFunction((needle) => {
        return Array.from(document.querySelectorAll('div[draggable="true"]')).some((el) => (el.textContent || "").includes(needle));
      }, titleNeedle, { timeout: 12000 });
      return page.locator('div[draggable="true"]', { hasText: titleNeedle }).first();
    };
    // 待评估 → 已排期
    let topicCard = await findCard();
    await topicCard.getByRole("button", { name: "→ 已排期" }).click();
    await waitText(page, "已流转为「已排期」");
    // 已排期 → 脚本中
    topicCard = await findCard();
    await topicCard.getByRole("button", { name: "→ 脚本中" }).click();
    await waitText(page, "已流转为「脚本中」");
    // 脚本中 → 已发布（打开发布弹窗，选择第一个我的作品）
    topicCard = await findCard();
    await topicCard.getByRole("button", { name: "→ 已发布" }).click();
    await waitText(page, "发布选题卡");
    const firstWorkCheckbox = page.locator('[role="dialog"] input[type="checkbox"]').first();
    await firstWorkCheckbox.waitFor({ state: "visible", timeout: 8000 }).catch(() => {});
    if ((await firstWorkCheckbox.count()) > 0) await firstWorkCheckbox.check();
    await clickButton(page, /^确认发布$/);
    await waitText(page, "已流转为「已发布」");
    await waitText(page, "我的作品", 12000);
    await waitText(page, "来源链（1 张灵感卡）");
    await page.waitForFunction(
      () => {
        const text = document.body.innerText;
        return text.includes("第 2 级跳转") || text.includes("手动灵感（无来源对象）");
      },
      null,
      { timeout: 10000 },
    );
    if (!myWorks.length) {
      // 干净库（无演示数据）没有我的作品可关联：发布后应显示「尚未关联我的作品」提示，不校验复盘链接
      await page.waitForFunction(() => document.body.innerText.includes("尚未关联我的作品"), null, { timeout: 8000 });
      publishedOk = true;
      return `选题「${titleNeedle}…」已发布（库内无我的作品，校验未关联提示）· ` + (await shot(page, "08-topic-published"));
    }
    await page.getByRole("link", { name: /查看复盘 →/ }).first().waitFor({ state: "visible", timeout: 8000 });
    publishedOk = true;
    return `选题「${titleNeedle}…」已发布并关联我的作品 · ` + (await shot(page, "08-topic-published"));
  });

  // ---------------------------------------------------------------- 8. 我的账号复盘
  await step("我的账号概览 + 复盘详情（对标分位 / 时间线 / 标签 / 评论回流）", async () => {
    await page.goto(`${APP_URL}/me`, { waitUntil: "domcontentloaded" });
    await waitText(page, "我的账号复盘");
    const target = myWorks.find((w) => (w.title || "").includes("爆款复盘")) || myWorks[0];
    if (!target) {
      // 干净库（无演示数据）没有「我的作品」：校验 /me 空态引导，不视为失败
      await page.waitForFunction(
        () => /尚未设置我的账号|还没有我的作品|暂无我的作品|请先导入/.test(document.body.innerText),
        null,
        { timeout: 12000 },
      );
      const emptyShot = await shot(page, "09-me-empty");
      return `当前库无「我的作品」，已校验 /me 空态与绑定/导入引导 · ${emptyShot}`;
    }
    await waitText(page, "我的作品");
    await waitText(page, "总播放量");
    await waitText(page, "超预期判定分布");
    const overviewShot = await shot(page, "09-me-overview");
    await page.goto(`${APP_URL}/me?work=${target.id}`, { waitUntil: "domcontentloaded" });
    await waitText(page, "对标分位对比");
    await waitText(page, "T+1/3/7 快照与超预期判定");
    await waitText(page, "归因标签");
    await waitText(page, "我的作品评论回流");
    const body = await page.evaluate(() => document.body.innerText);
    if (!body.includes("对标池中位数") && !body.includes("样本不足")) throw new Error("未展示对标中位数/样本不足提示");
    if (!body.includes("2h") || !body.includes("24h") || !body.includes("72h")) throw new Error("时间线阶段缺失");
    if (!body.includes("超预期")) throw new Error("未显示超预期判定");
    const reviewShot = await shot(page, "10-me-review");
    return `作品「${(target.title || "").slice(0, 16)}…」复盘：对标分位/时间线/标签/评论回流可见 · ${overviewShot} + ${reviewShot}`;
  });

  // ---------------------------------------------------------------- 9. 任务中心 + 数据导入
  await step("采集任务中心 + 数据导入 Tab", async () => {
    await page.goto(`${APP_URL}/jobs`, { waitUntil: "domcontentloaded" });
    await waitText(page, "采集任务中心");
    await waitText(page, "任务中心");
    await waitText(page, "数据导入");
    await page.waitForFunction(() => document.body.innerText.includes("排队中") && document.body.innerText.includes("已成功"), null, { timeout: 12000 });
    await clickButton(page, /^数据导入$/);
    await waitText(page, "下载 CSV 模板");
    await waitText(page, "上传并导入");
    return (await shot(page, "11-jobs-import"));
  });

  // ---------------------------------------------------------------- 10. 空态 / 失败态抽检
  await step("失败态抽检：不存在的作品详情 404", async () => {
    await page.goto(`${APP_URL}/works/00000000-0000-0000-0000-000000000000`, { waitUntil: "domcontentloaded" });
    await waitText(page, "作品不存在");
    return (await shot(page, "12-work-not-found"));
  });
  await step("失败态抽检：评论洞察无效作品加载失败提示", async () => {
    await page.goto(`${APP_URL}/comments?work=00000000-0000-0000-0000-000000000000`, { waitUntil: "domcontentloaded" });
    await page.waitForFunction(
      () => {
        const text = document.body.innerText;
        return text.includes("加载评论列表失败") || text.includes("加载评论洞察失败") || text.includes("没有符合条件") || text.includes("未采集");
      },
      null,
      { timeout: 12000 },
    );
    return (await shot(page, "13-comments-error"));
  });

  await browser.close();
  const passed = results.filter((r) => r.status === "passed").length;
  const failed = results.length - passed;
  const report = {
    title: "TrackLens T9-F1 端到端冒烟验收",
    started_at: startedAt.toISOString(),
    finished_at: new Date().toISOString(),
    app_url: APP_URL,
    api_url: API_URL,
    work_id: sampleWorkId || null,
    comment_work_id: commentWorkId || null,
    published_topic_ok: publishedOk,
    total: results.length,
    passed,
    failed,
    steps: results,
    page_errors: pageErrors,
  };
  writeFileSync(path.join(SHOT_DIR, "report.json"), JSON.stringify(report, null, 2), "utf-8");
  console.log(`\n===== 冒烟验收结果：${passed}/${results.length} 通过，${failed} 失败 =====`);
  if (pageErrors.length) console.log(`页面 JS 错误 ${pageErrors.length} 条（已写入 report.json）`);
  process.exit(failed > 0 ? 1 : 0);
}

main().catch((err) => {
  console.error("SMOKE_RUNNER_ERROR", err);
  process.exit(2);
});
