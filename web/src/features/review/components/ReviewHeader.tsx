interface ReviewHeaderProps {
  onHome: () => void;
}

/** 复盘页页头：标题、引导语与「回到今日」入口。 */
export function ReviewHeader({ onHome }: ReviewHeaderProps) {
  return (
    <section className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <div className="eyebrow">复盘空间</div>
        <h1 className="mt-2 font-serif text-[clamp(30px,3.2vw,42px)] font-extrabold leading-tight tracking-[-0.02em] text-ink">
          把错题练成自己的。
        </h1>
        <p className="mt-2 max-w-[640px] text-[14.5px] leading-7 text-ink-2">
          先在心里回想，再看解析；答错了就回到原文核对一遍。待复习 → 正在练 → 已掌握，按自己的节奏来。
        </p>
      </div>
      <button type="button" className="btn btn-ghost" onClick={onHome}>回到今日</button>
    </section>
  );
}
