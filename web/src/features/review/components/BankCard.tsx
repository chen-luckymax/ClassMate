import { useEffect, useMemo, useState } from "react";
import type { BankReviewItem } from "../reviewTypes";
import { isDue, isMastered, sourceTitle } from "../reviewFormat";
import { BankRow } from "./BankRow";
import { BankFilterRow } from "./BankFilterRow";

type TabKey = "due" | "later" | "mastered" | "all";
const PAGE_SIZE = 8;

interface BankCardProps {
  items: BankReviewItem[];
  activeKey: string;
  busy: boolean;
  /** 外部指定的概念筛选（薄弱点卡片「去练这个概念」联动）。 */
  initialConcept?: string;
  onSelect: (item: BankReviewItem) => void;
  onReopen: (item: BankReviewItem) => void;
  onClearConceptFilter?: () => void;
}

export function BankCard({
  items,
  activeKey,
  busy,
  initialConcept = "",
  onSelect,
  onReopen,
  onClearConceptFilter,
}: BankCardProps) {
  const [tab, setTab] = useState<TabKey>("due");
  const [query, setQuery] = useState("");
  const [course, setCourse] = useState("");
  const [concept, setConcept] = useState(initialConcept);
  const [starredOnly, setStarredOnly] = useState(false);
  const [needsWorkOnly, setNeedsWorkOnly] = useState(false);
  const [expanded, setExpanded] = useState(false);

  useEffect(() => {
    setConcept(initialConcept);
  }, [initialConcept]);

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
  const concepts = useMemo(
    () => Array.from(new Set(items.map((i) => i.concept?.trim()).filter(Boolean) as string[])),
    [items],
  );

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
    <article id="review-bank" className="bank-card" aria-label="待复习队列">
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

      <BankFilterRow
        query={query}
        courses={courses}
        concepts={concepts}
        course={course}
        concept={concept}
        starredOnly={starredOnly}
        needsWorkOnly={needsWorkOnly}
        onQueryChange={(value) => { setQuery(value); setExpanded(false); }}
        onCourseChange={(value) => { setCourse(value); setExpanded(false); }}
        onConceptChange={(value) => {
          setConcept(value);
          setExpanded(false);
          if (!value) onClearConceptFilter?.();
        }}
        onToggleStar={() => setStarredOnly((v) => !v)}
        onToggleNeedsWork={() => setNeedsWorkOnly((v) => !v)}
      />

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
