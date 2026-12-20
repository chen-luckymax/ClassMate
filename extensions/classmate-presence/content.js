"use strict";

// 节流间隔：timeupdate 大约每 250ms 触发一次，这里最多每 3 秒上报一次。
// 路由切换后的首帧上报走强制通道，不受这个节流压住。
const REPORT_INTERVAL_MS = 3000;
// SPA 路由变化后稍等片刻，让页面里的 <video> 完成挂载再取快照。
const NAV_REPORT_DELAY_MS = 400;

let lastReportAt = 0;
let lastReportedUrl = "";
let pendingNavTimer = null;

// 便于在 DevTools / 自动化里确认内容脚本已注入并看到最近一次快照。
window.__classmate_presence = { loaded: true, reports: 0, url: location.href, hasVideo: false };

function videoIsVisible(video) {
  if (!video || !Number.isFinite(video.currentTime)) return false;
  const rect = video.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return false;
  const style = window.getComputedStyle(video);
  if (style.display === "none" || style.visibility === "hidden") return false;
  return true;
}

function readSnapshot() {
  const videos = Array.from(document.querySelectorAll("video"));
  const visible = videos.filter(videoIsVisible);
  const hasVideo = visible.length > 0;
  const video = visible[0];
  return {
    url: location.href,
    title: document.title || "",
    current_time: video ? Math.max(0, video.currentTime) : 0,
    playing: video ? !video.paused && !video.ended : false,
    has_video: hasVideo,
    timestamp: Date.now() / 1000,
    source: "player",
  };
}

function report(force) {
  const now = Date.now();
  if (!force && now - lastReportAt < REPORT_INTERVAL_MS) return;
  const payload = readSnapshot();
  lastReportAt = now;
  lastReportedUrl = payload.url;
  window.__classmate_presence.reports += 1;
  window.__classmate_presence.url = payload.url;
  window.__classmate_presence.hasVideo = payload.has_video;
  if (document.body) {
    document.body.dataset.presence = JSON.stringify(window.__classmate_presence);
  }
  try {
    // 真正的 HTTP 请求由后台 service worker 发出，避免页面上下文被 CORS 拦。
    chrome.runtime.sendMessage({ type: "classmate-presence", payload }, () => {
      // 服务不可达 / SW 未就绪：静默跳过，不刷控制台、不弹提示。
    });
  } catch (_) {
    // 同上：SW 不可用时保持安静。
  }
}

function scheduleNavReport() {
  if (pendingNavTimer) clearTimeout(pendingNavTimer);
  pendingNavTimer = setTimeout(() => {
    pendingNavTimer = null;
    report(true);
  }, NAV_REPORT_DELAY_MS);
}

// 直接把监听挂到 <video> 元素上（媒体事件冒泡到 document 在部分页面不稳），
// 并用 1s 轮询补挂 SPA 后续挂载的新 video；同一元素只挂一次。
const attachedVideos = new WeakSet();

function attachVideo(video) {
  if (!video || attachedVideos.has(video)) return;
  attachedVideos.add(video);
  // 播放 / 暂停是状态切换，立即上报；timeupdate 仍走 3s 节流。
  video.addEventListener("timeupdate", () => report(false), { passive: true });
  video.addEventListener("play", () => report(true), { passive: true });
  video.addEventListener("pause", () => report(true), { passive: true });
  // 视频在内容脚本初始化之后才挂载（SPA），挂上监听时若已在播放，补一帧。
  if (!video.paused && !video.ended) report(true);
}

function scanVideos() {
  document.querySelectorAll("video").forEach(attachVideo);
}

// SPA 适配：监听 popstate / hashchange，包装 pushState / replaceState，
// 再用 1s 轮询兜底比对 location.href；路由变化后立即上报新页快照。
window.addEventListener("popstate", scheduleNavReport);
window.addEventListener("hashchange", scheduleNavReport);

function wrapHistory(method) {
  const original = history[method];
  history[method] = function (...args) {
    const result = original.apply(this, args);
    scheduleNavReport();
    return result;
  };
}
wrapHistory("pushState");
wrapHistory("replaceState");

setInterval(() => {
  scanVideos();
  if (location.href !== lastReportedUrl) scheduleNavReport();
}, 1000);

scanVideos();
window.addEventListener("load", () => {
  scanVideos();
  report(true);
});

// 即使当前页没有 <video>（图文 / 主页 / 搜索页），也先上报一帧 has_video:false。
report(true);
