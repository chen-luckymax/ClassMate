import { useMemo, useState } from "react";
import { BookOpen, Play } from "lucide-react";
import type { Course } from "../../../shared/api/client";
import { SelectMenu } from "../../../shared/components/SelectMenu";
import { episodeOptionLabel, shortDate } from "../reviewFormat";
import { readLastQuizResult } from "../quizRunnerModel";

interface QuizEntryCardProps {
  courses: Course[];
  onStart: (scopeRunId: string) => void;
}

/**
 * 复盘页上的小测精简入口卡：标题、范围、题量与上次成绩摘要，点击进入独立做题页。
 */
export function QuizEntryCard({ courses, onStart }: QuizEntryCardProps) {
  const [scope, setScope] = useState("");
  const last = readLastQuizResult();

  const scopeOptions = useMemo(() => {
    const flat = courses.flatMap((course) =>
      (course.episodes ?? [])
        .filter((episode) => episode.has_note)
        .map((episode) => ({ value: episode.run_id, label: episodeOptionLabel(course.title, episode) })),
    );
    return flat.filter(
      (item, index) => flat.findIndex((other) => other.value === item.value) === index,
    );
  }, [courses]);

  return (
    <article className="quiz-entry-card" aria-label="知识小测入口">
      <div className="quiz-head">
        <span className="quiz-head-icon"><BookOpen size={17} aria-hidden="true" /></span>
        <span className="min-w-0">
          <h2 className="font-serif text-[19px] font-bold text-ink">知识小测</h2>
          <span className="text-[12px] text-ink-3">只考笔记里写明的内容，一组最多 5 题</span>
        </span>
      </div>

      <div className="quiz-entry-body">
        <SelectMenu
          className="quiz-entry-scope"
          value={scope}
          options={scopeOptions}
          onChange={setScope}
          label="选择小测范围"
          allLabel="最近有笔记的一节"
        />
        {last ? (
          <p className="quiz-entry-last">
            上次：答对 {last.correct} / {last.total}
            {last.at ? ` · ${shortDate(last.at)}` : ""}
          </p>
        ) : (
          <p className="quiz-entry-last">还没有小测记录，做完一组会记在这里。</p>
        )}
        <button type="button" className="btn btn-primary quiz-entry-start" onClick={() => onStart(scope)}>
          <Play size={15} aria-hidden="true" /> 开始小测
        </button>
      </div>
    </article>
  );
}
