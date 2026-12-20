"use strict";

const DEFAULT_BASE_URL = "http://127.0.0.1:8765";

const baseUrlInput = document.getElementById("baseUrl");
const tokenInput = document.getElementById("token");
const saveButton = document.getElementById("save");
const statusEl = document.getElementById("status");

function normalizeBaseUrl(value) {
  return (value || "").trim().replace(/\/+$/, "");
}

async function restore() {
  const stored = await chrome.storage.local.get(["baseUrl", "token"]);
  baseUrlInput.value = stored.baseUrl || DEFAULT_BASE_URL;
  tokenInput.value = stored.token || "";
}

async function save() {
  const baseUrl = normalizeBaseUrl(baseUrlInput.value);
  const token = tokenInput.value.trim();
  await chrome.storage.local.set({ baseUrl, token });
  statusEl.textContent = "已保存";
  window.setTimeout(() => {
    statusEl.textContent = "";
  }, 2000);
}

saveButton.addEventListener("click", save);
restore();
