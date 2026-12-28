// 灵感罗盘 TrackLens 扩展 service worker：首次安装写入默认 API 地址。
const DEFAULT_API = "http://127.0.0.1:8100";

chrome.runtime.onInstalled.addListener(async () => {
  try {
    const stored = await chrome.storage.local.get(["apiBase"]);
    if (!stored.apiBase) {
      await chrome.storage.local.set({ apiBase: DEFAULT_API });
    }
  } catch (err) {
    console.warn("[TrackLens] init storage failed", err);
  }
});