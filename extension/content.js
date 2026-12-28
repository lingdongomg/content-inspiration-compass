// 灵感罗盘 TrackLens content script：从抖音/快手/小红书页面提取标题、摘要、作者与互动数据。
(function () {
  "use strict";

  function textOf(selector) {
    const el = document.querySelector(selector);
    if (!el) return "";
    const text = (el.textContent || "").trim();
    return text.replace(/\s+/g, " ").slice(0, 500);
  }

  function metaContent(selector) {
    const el = document.querySelector(selector);
    return el ? (el.getAttribute("content") || "").trim() : "";
  }

  function parseCount(raw) {
    if (!raw) return null;
    const cleaned = String(raw).replace(/[,，\s]/g, "").toLowerCase();
    const match = cleaned.match(/([\d.]+)\s*(万|w|亿|k|m)?/);
    if (!match) return null;
    let num = parseFloat(match[1]);
    if (Number.isNaN(num)) return null;
    const unit = match[2] || "";
    if (unit === "万" || unit === "w") num *= 10000;
    else if (unit === "亿") num *= 100000000;
    else if (unit === "k") num *= 1000;
    else if (unit === "m") num *= 1000000;
    return Math.round(num);
  }

  function detectPageType(url) {
    const u = url || location.href;
    const host = location.hostname || "";
    if (/\/user\/profile\//.test(u) || /kuaishou\.com\/profile\//.test(u)) return "profile";
    if (/xiaohongshu\.com\/explore\//.test(u) || /douyin\.com\/video\//.test(u) || /kuaishou\.com\/short-video\//.test(u) || /\/note\//.test(u)) {
      return "work";
    }
    if (/\/hot(\b|-|_|\?|\/)/.test(u) || /hot-list|hotboard/.test(u)) return "hot_item";
    if (/\/search_result|\/search\//.test(u)) return "other";
    if (/douyin\.com|kuaishou\.com|xiaohongshu\.com/.test(host)) return "other";
    return "other";
  }

  function firstNumber(selectors) {
    for (const sel of selectors) {
      const el = document.querySelector(sel);
      if (el) {
        const value = parseCount(el.getAttribute("data-count") || el.textContent || "");
        if (value !== null) return value;
      }
    }
    return null;
  }

  function extractContext() {
    const url = location.href;
    const pageType = detectPageType(url);
    const title =
      metaContent('meta[property="og:title"]') ||
      metaContent('meta[name="title"]') ||
      (document.title || "").replace(/\s*-\s*(抖音|快手|小红书).*$/, "").trim() ||
      textOf("h1");
    const excerpt =
      metaContent('meta[property="og:description"]') ||
      metaContent('meta[name="description"]') ||
      textOf('[data-e2e="video-desc"]') ||
      textOf(".note-content") ||
      textOf(".video-info-title") ||
      textOf("article") ||
      "";
    const author =
      metaContent('meta[name="author"]') ||
      textOf('[data-e2e="user-name"]') ||
      textOf(".username") ||
      textOf(".author-name") ||
      textOf(".user-name") ||
      "";
    const stats = {};
    const map = {
      digg: ['[data-e2e="like-count"]', ".like-count", ".like-wrapper .count", ".engage-bar .like .count"],
      comment: ['[data-e2e="comment-count"]', ".comment-count", ".comment-wrapper .count"],
      collect: ['[data-e2e="collect-count"]', ".collect-count", ".collect-wrapper .count", ".star-wrapper .count"],
      share: ['[data-e2e="share-count"]', ".share-count", ".share-wrapper .count"],
    };
    for (const [key, selectors] of Object.entries(map)) {
      const value = firstNumber(selectors);
      if (value !== null) stats[key] = value;
    }
    const hasComments = !!document.querySelector(
      '[data-e2e="comment-item"], .comment-item, .comment-list .comment, .comment-inner-container'
    );
    return {
      page_type: pageType,
      url,
      title: title.slice(0, 2000),
      excerpt: (excerpt || title).slice(0, 2000),
      author: author.slice(0, 200),
      stats,
      has_comments: hasComments,
    };
  }

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || message.type !== "GET_PAGE_CONTEXT") return;
    try {
      sendResponse({ ok: true, context: extractContext() });
    } catch (err) {
      sendResponse({ ok: false, error: String(err) });
    }
  });
})();