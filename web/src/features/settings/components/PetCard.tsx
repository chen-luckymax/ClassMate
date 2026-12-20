import type { LearnerMe, Preferences } from "../../../shared/api/client";

interface PetCardProps {
  prefs: Preferences;
  learner: LearnerMe | null;
}

export function PetCard({ prefs, learner }: PetCardProps) {
  const profile = learner?.profile ?? {};
  const fromProfile = (field: string): string =>
    typeof profile[field] === "string" && profile[field].trim() ? profile[field].trim() : "";
  const name = fromProfile("name") || fromProfile("nickname") || "还没设称呼";
  const style = typeof profile.style === "string" && profile.style ? profile.style : "按你的节奏讲明白";
  const concepts = learner?.concepts?.length ?? 0;
  const misconceptions = learner?.misconceptions?.length ?? 0;

  return (
    <aside className="settings-card pet-profile-card" aria-label="小页与小页偏好">
      <div className="pet-profile-head">
        <span className="stamp">小页</span>
        <span className="mono">网页 · 桌面共用</span>
      </div>
      <div className="pet-profile-stage">
        <img src="/pet/xiaoye_wave.png" alt="小页" />
        <div>
          <h2>小页在线</h2>
          <p>
            {prefs.dnd
              ? "现在很安静：不会主动冒泡，你点她时才回应。"
              : "她在页边陪着。桌面和网页共用下面这套偏好。"}
          </p>
        </div>
      </div>
      <dl className="pet-profile-list">
        <div>
          <dt>她怎么称呼你</dt>
          <dd>{name}</dd>
        </div>
        <div>
          <dt>讲法偏好</dt>
          <dd>{style}</dd>
        </div>
        <div>
          <dt>学习记忆</dt>
          <dd>
            {concepts} 个概念 · {misconceptions} 条待解误解
          </dd>
        </div>
      </dl>
    </aside>
  );
}