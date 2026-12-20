import { SelectMenu, type SelectMenuOption } from "../../../../shared/components/SelectMenu";
import { shortDate } from "../../reviewFormat";
import type { LastQuizResult } from "../../quizRunnerModel";

interface QuizSetupCardProps {
  scope: string;
  scopeOptions: SelectMenuOption[];
  last: LastQuizResult | null;
  loading: boolean;
  onScopeChange: (value: string) => void;
  onStart: () => void;
}

/** 小测准备：范围选择、开始按钮与上次成绩摘要。 */
export function QuizSetupCard({
  scope,
  scopeOptions,
  last,
  loading,
  onScopeChange,
  onStart,
}: QuizSetupCardProps) {
  return (
    <section className="quiz-page-card" aria-label="小测准备">
      <div className="quiz-setup-row">
        <SelectMenu
          className="quiz-scope"
          value={scope}
          options={scopeOptions}
          onChange={onScopeChange}
          label="选择小测范围"
          allLabel="最近有笔记的一节"
        />
        <button type="button" className="btn btn-primary" disabled={loading} onClick={onStart}>
          {loading ? "出题中…" : "开始小测"}
        </button>
      </div>
      {last ? (
        <p className="quiz-setup-last">
          上次：答对 {last.correct} / {last.total}
          {last.at ? ` · ${shortDate(last.at)}` : ""}
          {last.title ? ` · ${last.title}` : ""}
        </p>
      ) : (
        <p className="quiz-setup-last">还没有小测记录，做完一组会记在这里。</p>
      )}
    </section>
  );
}
