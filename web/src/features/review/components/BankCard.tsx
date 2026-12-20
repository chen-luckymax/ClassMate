import { useMemo, useState } from "react";
import { AlertCircle, Search, Star } from "lucide-react";
import type { BankReviewItem } from "../reviewTypes";
import { isDue, isMastered, sourceTitle } from "../reviewFormat";
import { BankRow } from "./BankRow";

type TabKey = "due" | "later" | "mastered" | "all";
const PAGE_SIZE = 8;

interface BankCardProps {
  items: BankReviewItem[];
  activeKey: string;
  busy: boolean;
  onSelect: (item: BankReviewItem) => void;
  onReopen: (item: BankReviewItem) => void;
}

export function BankCard({ items, activeKey, busy, onSelect, onReopen }: BankCardProps) {
  const [tab, setTab] = useState<TabKey>("due");
  const [query, setQuery] = useState("");
  const [course, setCourse] = useState("");
  const [concept, setConcept] = useState("");
  const [starredOnly, setStarredOnly] = useState(false);
  const [needsWorkOnly, setNeedsWorkOnly] = useState(false);
  const [expanded, setExpanded] = useState(false);

  const groups = useMemo(() => {
    const due: BankReviewItem[] = [];
    const later: BankReviewItem[] = [];
    const mastered: BankReviewItem[] = [];
    for (const item of items) {
      if (isMastered(item)) mastered.push(item);
      else if (isDue(item)) due.push(item);
      else later.push(item);
    }
    return { due, later, mastered, all: items };
  }, [items]);

  const courses = useMemo(() => Array.from(new Set(items.map(sourceTitle).filter(Boolean))), [items]);
  const concepts = useMemo(() => Array.from(new Set(items.map((i) => i.concept?.trim()).filter(Boolean) as string[])), [items]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return groups[tab].filter((item) => {
      if (course && sourceTitle(item) !== course) return false;
      if (concept && (item.concept?.trim() || "") !== concept) return false;
      if (starredOnly && !item.starred) return false;
      if (needsWorkOnly && !item.needs_work) return false;
      if (!q) return true;
      return `${item.question} ${item.concept} ${sourceTitle(item)}`.toLowerCase().includes(q);
    });
  }, [groups, tab, query, course, concept, starredOnly, needsWorkOnly]);

  const visible = expanded ? filtered : filtered.slice(0, PAGE_SIZE);

  const tabs: { key: TabKey; label: string; count: number }[] = [
    { key: "due", label: "今日待复习", count: groups.due.length },
    { key: "later", label: "稍后复习", count: groups.later.length },
    { key: "mastered", label: "已掌握", count: groups.mastered.length },
    { key: "all", label: "全部题库", count: groups.all.length },
  ];

  const switchTab = (next: TabKey) => {
    setTab(next);
    setExpanded(false);
  };

  return (
    <article className="bank-card" aria-label="待复习队列">
      <div className="bank-head">
        <div>
          <h2 className="font-serif text-[19px] font-bold text-ink">题库</h2>
          <p className="mt-0.5 text-[12px] text-ink-3">点开题目到练习区作答，队列里的题不会丢掉。</p>
        </div>
      </div>

      <div className="bank-tabs" role="tablist" aria-label="题库分组">
        {tabs.map((t) => (
          <button
            key={t.key}
            type="button"
            role="tab"
            aria-selected={tab === t.key}
            className={`bank-tab${tab === t.key ? " active" : ""}`}
            onClick={() => switchTab(t.key)}
          >
            {t.label}
            <span className="bank-tab-count">{t.count}</span>
          </button>
        ))}
      </div>

      <div className="bank-filters">
        <label className="bank-search">
          <Search size={14} aria-hidden="true" />
          <input
            type="search"
            value={query}
            placeholder="搜题目、概念或来源"
            onChange={(event) => { setQuery(event.target.value); setExpanded(false); }}
            aria-label="搜索题库"
          />
        </label>
        <select
          className="bank-select"
          value={course}
          onChange={(event) => { setCourse(event.target.value); setExpanded(false); }}
          aria-label="按课程筛选"
        >
          <option value="">全部课程</option>
          {courses.map((name) => <option key={name} value={name}>{name}</option>)}
        </select>
        <select
          className="bank-select"
          value={concept}
          onChange={(event) => { setConcept(event.target.value); setExpanded(false); }}
          aria-label="按概念筛选"
        >
          <option value="">全部概念</option>
          {concepts.map((name) => <option key={name} value={name}>{name}</option>)}
        </select>
        <button type="button" className={`bank-chip${starredOnly ? " on" : ""}`} aria-pressed={starredOnly} onClick={() => setStarredOnly((v) => !v)}>
          <Star size={13} aria-hidden="true" /> 只看重点
        </button>
        <button type="button" className={`bank-chip${needsWorkOnly ? " on" : ""}`} aria-pressed={needsWorkOnly} onClick={() => setNeedsWorkOnly((v) => !v)}>
          <AlertCircle size={13} aria-hidden="true" /> 只看没懂
        </button>
      </div>

      {visible.length === 0 ? (
        <p className="bank-empty">这一组暂时没有题目；调整筛选，或去课堂做一道随堂题。</p>
      ) : (
        <ul className="bank-list">
          {visible.map((item) => (
            <li key={item.item_key}>
              <BankRow item={item} active={item.item_key === activeKey} busy={busy} onSelect={onSelect} onReopen={onReopen} />
            </li>
          ))}
        </ul>
      )}

      {filtered.length > PAGE_SIZE ? (
        <button type="button" className="bank-expand" onClick={() => setExpanded((v) => !v)}>
          {expanded ? "收起" : `展开全部 ${filtered.length} 道`}
        </button>
      ) : null}
    </article>
  );
}
