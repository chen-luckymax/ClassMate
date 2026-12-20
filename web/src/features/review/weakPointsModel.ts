/** 薄弱点卡片的证据映射与掌握度文案（纯函数，便于复用与测试）。 */

export const EVIDENCE_LABEL: Record<string, string> = {
  review: "复盘答错过",
  quiz: "小测 / 练习作答过",
  marked: "标记过没懂",
  seen: "见过这个概念",
};

export function masteryLabel(mastery: number): string {
  const pct = Math.round(mastery * 100);
  if (pct <= 25) return "刚接触，还常错";
  if (pct <= 55) return "不太稳，需要再练";
  if (pct <= 80) return "基本掌握，偶有混淆";
  return "比较稳，能答对";
}

export function runIdFromHref(href: string): string {
  const match = href.match(/[?&]run=([^&]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}
