export function TodaySkeleton() {
  return (
    <div role="status" aria-label="正在加载今日学习台">
      <div className="eyebrow">正在整理今天的案头…</div>
      <div className="skeleton" style={{ height: 46, width: "46%", margin: "18px 0 12px" }} />
      <div className="skeleton" style={{ height: 18, width: "34%", marginBottom: 34 }} />
      <div className="today-grid">
        <div>
          <div className="continue-card">
            <div className="skeleton" style={{ height: 16, width: 90, marginBottom: 18 }} />
            <div className="skeleton" style={{ height: 30, width: "72%", marginBottom: 12 }} />
            <div className="skeleton" style={{ height: 16, width: "40%", marginBottom: 28 }} />
            <div className="skeleton" style={{ height: 8, width: "100%", marginBottom: 20 }} />
            <div className="skeleton" style={{ height: 40, width: 120, marginLeft: "auto" }} />
          </div>
          <div className="shelf-head">
            <div className="skeleton" style={{ height: 22, width: 110 }} />
          </div>
          <div className="shelf-grid">
            <div className="skeleton" style={{ height: 190 }} />
            <div className="skeleton" style={{ height: 190 }} />
          </div>
        </div>
        <div className="desk-card">
          <div className="skeleton" style={{ height: 16, width: 100 }} />
          <div className="skeleton" style={{ height: 190, margin: "20px 0 16px" }} />
          <div className="skeleton" style={{ height: 54, marginBottom: 18 }} />
          <div className="skeleton" style={{ height: 18, width: "42%", marginBottom: 12 }} />
          <div className="skeleton" style={{ height: 54, marginBottom: 8 }} />
          <div className="skeleton" style={{ height: 54 }} />
        </div>
      </div>
    </div>
  );
}