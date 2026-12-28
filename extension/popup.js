// 灵感罗盘 TrackLens popup：展示页面提取结果，编辑后调用 /api/plugin/ingest 入库。
const DEFAULT_API = "http://127.0.0.1:8100";

const $ = (id) => document.getElementById(id);

function setStatus(text) {
  $("status").textContent = text;
}

function showResult(kind, text) {
  const box = $("result");
  box.hidden = false;
  box.className = `result ${kind}`;
  box.textContent = text;
}

function parseTags(raw) {
  return raw
    .split(/[,，]/)
    .map((item) => item.trim())
    .filter((item, index, arr) => item && arr.indexOf(item) === index)
    .slice(0, 10);
}

async function getActiveTab() {
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  return tabs && tabs[0];
}

async function loadContext() {
  const tab = await getActiveTab();
  if (!tab) throw new Error("找不到当前标签页");
  let context = {
    page_type: "other",
    url: tab.url || "",
    title: tab.title || "",
    excerpt: tab.title || "",
    author: "",
    stats: {},
  };
  try {
    const response = await chrome.tabs.sendMessage(tab.id, { type: "GET_PAGE_CONTEXT" });
    if (response && response.ok && response.context) {
      context = Object.assign(context, response.context);
    }
  } catch (_err) {
    // 当前页面不在内容脚本匹配范围时，退回到标签页基本信息
  }
  return context;
}

function fillForm(context) {
  $("pageType").value = context.page_type || "other";
  $("title").value = context.title || "";
  $("excerpt").value = context.excerpt || "";
  const stats = context.stats || {};
  const parts = [];
  if (stats.digg != null) parts.push(`点赞 ${stats.digg}`);
  if (stats.comment != null) parts.push(`评论 ${stats.comment}`);
  if (stats.collect != null) parts.push(`收藏 ${stats.collect}`);
  if (stats.share != null) parts.push(`分享 ${stats.share}`);
  if (context.author) parts.unshift(`作者：${context.author}`);
  $("meta").textContent = parts.length ? parts.join(" · ") : context.url || "";
  window.__tracklensContext = context;
}

async function saveApiBase(value) {
  const apiBase = (value || DEFAULT_API).trim().replace(/\/+$/, "") || DEFAULT_API;
  await chrome.storage.local.set({ apiBase });
  $("apiBase").value = apiBase;
  return apiBase;
}

async function handlePing() {
  const apiBase = await saveApiBase($("apiBase").value);
  setStatus("测试连接中…");
  try {
    const resp = await fetch(`${apiBase}/api/plugin/ping`);
    const data = await resp.json();
    if (!resp.ok) throw new Error(data?.error?.message || `HTTP ${resp.status}`);
    setStatus("已连接");
    showResult("ok", `连接成功：${data.service} v${data.version || ""}`);
  } catch (err) {
    setStatus("连接失败");
    showResult("err", `连接失败：${err.message || err}`);
  }
}

async function handleSubmit() {
  const apiBase = await saveApiBase($("apiBase").value);
  const context = window.__tracklensContext || {};
  const payload = {
    page_type: $("pageType").value,
    url: context.url || (await getActiveTab())?.url || "",
    title: $("title").value.trim() || null,
    excerpt: $("excerpt").value.trim() || null,
    insight_type: $("insightType").value,
    author: context.author || null,
    stats: context.stats || {},
    tags: parseTags($("tags").value),
    extension_version: chrome.runtime.getManifest().version,
  };
  if (!payload.url) {
    showResult("err", "当前页面没有可用的 URL");
    return;
  }
  $("submit").disabled = true;
  setStatus("入库中…");
  try {
    const resp = await fetch(`${apiBase}/api/plugin/ingest`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await resp.json();
    if (resp.status === 201) {
      setStatus("已入库");
      showResult("ok", `已收进灵感库（${data.inspiration?.insight_type || "topic"}），可到灵感页查看。`);
    } else if (resp.status === 200 && data.created === false) {
      setStatus("已存在");
      showResult("dup", "这一页已经收过啦，未重复创建。");
    } else {
      const message = data?.error?.message || `提交失败（HTTP ${resp.status}）`;
      setStatus("提交失败");
      showResult("err", message);
    }
  } catch (err) {
    setStatus("提交失败");
    showResult("err", `提交失败：${err.message || err}`);
  } finally {
    $("submit").disabled = false;
  }
}

async function init() {
  const stored = await chrome.storage.local.get(["apiBase"]);
  $("apiBase").value = stored.apiBase || DEFAULT_API;
  $("submit").addEventListener("click", handleSubmit);
  $("ping").addEventListener("click", handlePing);
  $("apiBase").addEventListener("change", () => saveApiBase($("apiBase").value));
  try {
    const context = await loadContext();
    fillForm(context);
    setStatus("已读取页面");
  } catch (err) {
    setStatus("读取失败");
    showResult("err", String(err.message || err));
  }
}

document.addEventListener("DOMContentLoaded", init);