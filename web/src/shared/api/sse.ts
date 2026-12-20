import type { Anchor, Explanation, ExplanationRequest } from "./types";
import { ApiError, authHeaders, errorFromResponse } from "./http";

export interface ExplanationStreamStart {
  id: string;
  mode: string;
  grounded: boolean;
  degraded: boolean;
  concept: string;
  level: string;
  source_kind: string;
}

export interface ExplanationStreamStatus {
  stage: string;
  model?: boolean;
}

export interface ExplanationStreamHandlers {
  onStatus?: (status: ExplanationStreamStatus) => void;
  onStart?: (start: ExplanationStreamStart) => void;
  onAnchor?: (anchor: Anchor) => void;
  onDelta?: (text: string) => void;
}


export async function streamExplanation(
  payload: Omit<ExplanationRequest, "use_model"> & { use_model?: boolean },
  handlers: ExplanationStreamHandlers,
  signal?: AbortSignal,
): Promise<Explanation> {
  let response: Response;
  try {
    response = await fetch("/api/v1/explanations/stream", {
      method: "POST",
      headers: {
        Accept: "text/event-stream",
        "Content-Type": "application/json",
        ...authHeaders(),
      },
      body: JSON.stringify(payload),
      signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new ApiError("连不上本地服务，请确认 ClassMate 新 API 已启动。", 0, "network_error", "");
  }
  if (!response.ok) throw await errorFromResponse(response);
  if (!response.body) throw new ApiError("浏览器不支持流式读取。", 0, "stream_unsupported", "");

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let result: Explanation | null = null;

  const handleBlock = (block: string) => {
    let eventName = "";
    const dataLines: string[] = [];
    for (const rawLine of block.split(/\r?\n/)) {
      if (rawLine.startsWith("event:")) eventName = rawLine.slice(6).trim();
      else if (rawLine.startsWith("data:")) dataLines.push(rawLine.slice(5).trimStart());
    }
    if (!eventName || dataLines.length === 0) return;
    let data: unknown;
    try {
      data = JSON.parse(dataLines.join("\n"));
    } catch {
      return;
    }
    if (eventName === "status") handlers.onStatus?.(data as ExplanationStreamStatus);
    else if (eventName === "start") handlers.onStart?.(data as ExplanationStreamStart);
    else if (eventName === "anchor") handlers.onAnchor?.(data as Anchor);
    else if (eventName === "delta") {
      const text = (data as { text?: string }).text;
      if (typeof text === "string") handlers.onDelta?.(text);
    } else if (eventName === "done") result = data as Explanation;
    else if (eventName === "error") {
      const err = data as { code?: string; message?: string };
      throw new ApiError(err.message || "讲解生成失败，请稍后再试。", 400, err.code || "tutor_error", "");
    }
  };

  try {
    let finished = false;
    while (!finished) {
      const chunk = await reader.read();
      finished = chunk.done;
      if (chunk.value) buffer += decoder.decode(chunk.value, { stream: !finished });
      let boundary = buffer.search(/\r?\n\r?\n/);
      while (boundary >= 0) {
        const match = buffer.slice(boundary).match(/^\r?\n\r?\n/);
        const sepLen = match ? match[0].length : 2;
        handleBlock(buffer.slice(0, boundary));
        buffer = buffer.slice(boundary + sepLen);
        boundary = buffer.search(/\r?\n\r?\n/);
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) handleBlock(buffer.trim());
  } finally {
    try {
      await reader.cancel();
    } catch {
      /* already closed */
    }
  }
  if (!result) throw new ApiError("流式回答提前中断，请重试。", 0, "stream_incomplete", "");
  return result;
}