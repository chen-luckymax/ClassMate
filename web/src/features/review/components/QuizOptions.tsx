interface QuizOptionsProps {
  options: string[];
  selected: number | null;
  answerIndex: number | null;
  locked: boolean;
  onSelect: (index: number) => void;
}

function optionLetter(index: number): string {
  return String.fromCharCode(65 + index);
}

export function QuizOptions({ options, selected, answerIndex, locked, onSelect }: QuizOptionsProps) {
  return (
    <div className="mt-3 grid gap-2">
      {options.map((option, i) => {
        const picked = selected === i;
        const isAnswer = answerIndex === i;
        const tone = answerIndex !== null
          ? isAnswer
            ? "border-green bg-green-soft text-green"
            : picked
              ? "border-accent bg-accent-soft text-accent-deep"
              : "border-line bg-surface-2 text-ink-2"
          : picked
            ? "border-accent bg-accent-soft text-accent-deep"
            : "border-line bg-surface-2 text-ink hover:border-line-strong";
        return (
          <button
            key={`${option}-${i}`}
            type="button"
            disabled={locked}
            className={`rounded-[8px] border px-3 py-2 text-left text-[13.5px] leading-6 transition-colors disabled:cursor-default ${tone}`}
            onClick={() => onSelect(i)}
          >
            <span className="mr-2 font-mono text-[12px] opacity-70">{optionLetter(i)}</span>
            {option}
          </button>
        );
      })}
    </div>
  );
}