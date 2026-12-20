"use strict";

const DEFAULT_BASE_URL = "http://127.0.0.1:8765";

async function getConfig() {
  const stored = await chrome.storage.local.get(["baseUrl", "token"]);
  return {
    baseUrl: (stored.baseUrl || DEFAULT_BASE_URL).replace(/\/+$/, ""),
    token: (stored.token || "").trim(),
  };
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message || message.type !== "classmate-presence") return false;
  const payload = message.payload;

  (async () => {
    try {
      const { baseUrl, token } = await getConfig();
      if (!token) {
        sendResponse({ ok: false, reason: "no_token" });
        return;
      }
      const res = await fetch(`${baseUrl}/api/v1/presence`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-ClassMate-Token": token,
        },
        body: JSON.stringify(payload),
        keepalive: true,
      });
      // 旧后端对未匹配返回 204；新后端返回 200 JSON（matched:false,
      // reason:"watching"）。两种语义都不算错误，静默成功。
      if (res.status === 204) {
        sendResponse({ ok: true, reason: "no_match" });
        return;
      }
      if (!res.ok) {
        sendResponse({ ok: false, reason: `http_${res.status}` });
        return;
      }
      const body = await res.json().catch(() => ({}));
      if (body && body.matched === false) {
        sendResponse({ ok: true, reason: body.reason || "watching", body });
        return;
      }
      sendResponse({ ok: true, body });
    } catch (_) {
      sendResponse({ ok: false, reason: "unreachable" });
    }
  })();

  return true;
});
