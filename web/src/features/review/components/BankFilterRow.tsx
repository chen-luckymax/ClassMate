import { AlertCircle, Search, Star } from "lucide-react";
import { SelectMenu } from "../../../shared/components/SelectMenu";

interface BankFilterRowProps {
  query: string;
  courses: string[];
  concepts: string[];
  course: string;
  concept: string;
  starredOnly: boolean;
  needsWorkOnly: boolean;
  onQueryChange: (value: string) => void;
  onCourseChange: (value: string) => void;
  onConceptChange: (value: string) => void;
  onToggleStar: () => void;
  onToggleNeedsWork: () => void;
}

/** 题库筛选行：搜索、课程 / 概念下拉、重点与没懂开关。 */
export function BankFilterRow({
  query,
  courses,
  concepts,
  course,
  concept,
  starredOnly,
  needsWorkOnly,
  onQueryChange,
  onCourseChange,
  onConceptChange,
  onToggleStar,
  onToggleNeedsWork,
}: BankFilterRowProps) {
  return (
    <div className="bank-filters">
      <label className="bank-search">
        <Search size={14} aria-hidden="true" />
        <input
          type="search"
          value={query}
          placeholder="搜题目、概念或来源"
          onChange={(event) => onQueryChange(event.target.value)}
          aria-label="搜索题库"
        />
      </label>
      <SelectMenu
        className="bank-select-menu"
        value={course}
        options={courses.map((name) => ({ value: name, label: name }))}
        onChange={onCourseChange}
        label="按课程筛选"
        allLabel="全部课程"
      />
      <SelectMenu
        className="bank-select-menu"
        value={concept}
        options={concepts.map((name) => ({ value: name, label: name }))}
        onChange={onConceptChange}
        label="按概念筛选"
        allLabel="全部概念"
      />
      <button type="button" className={`bank-chip${starredOnly ? " on" : ""}`} aria-pressed={starredOnly} onClick={onToggleStar}>
        <Star size={13} aria-hidden="true" /> 只看重点
      </button>
      <button type="button" className={`bank-chip${needsWorkOnly ? " on" : ""}`} aria-pressed={needsWorkOnly} onClick={onToggleNeedsWork}>
        <AlertCircle size={13} aria-hidden="true" /> 只看没懂
      </button>
    </div>
  );
}
