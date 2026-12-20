import { Search } from "lucide-react";

type TopView = "today" | "classroom" | "review" | "settings";

interface TopBarProps {
  view: TopView;
  onNavigate: (view: TopView) => void;
  onOpenPalette: () => void;
  onPetClick: () => void;
}

export function TopBar({ view, onNavigate, onOpenPalette, onPetClick }: TopBarProps) {
  return (
    <header className="topbar">
      <div className="topbar-inner">
        <a
          className="brand"
          href="#today"
          aria-label="ClassMate 首页"
          onClick={(event) => {
            event.preventDefault();
            onNavigate("today");
            window.scrollTo({ top: 0, behavior: "smooth" });
          }}
        >
          <img className="brand-mark" src="/brand/classmate.png" alt="" />
          <span className="brand-copy">
            <span className="brand-name">ClassMate</span>
            <span className="brand-sub">纸上课堂</span>
          </span>
        </a>
        <nav className="nav" aria-label="主导航">
          <button
            type="button"
            className={view === "today" ? "active" : undefined}
            aria-current={view === "today" ? "page" : undefined}
            onClick={() => onNavigate("today")}
          >
            今日
          </button>
          <button
            type="button"
            className={view === "classroom" ? "active" : undefined}
            aria-current={view === "classroom" ? "page" : undefined}
            onClick={() => onNavigate("classroom")}
          >
            课堂
          </button>
          <button
            type="button"
            className={view === "review" ? "active" : undefined}
            aria-current={view === "review" ? "page" : undefined}
            onClick={() => onNavigate("review")}
          >
            复盘
          </button>
          <button
            type="button"
            className={view === "settings" ? "active" : undefined}
            aria-current={view === "settings" ? "page" : undefined}
            onClick={() => onNavigate("settings")}
          >
            设置
          </button>
        </nav>
        <div className="topbar-spacer" />
        <button className="search-trigger" type="button" onClick={onOpenPalette} aria-label="打开搜索与快捷指令">
          <Search size={14} strokeWidth={1.9} aria-hidden="true" />
          <span className="grow">搜索课程、笔记、错题…</span>
          <kbd>Ctrl K</kbd>
        </button>
        <button className="pet-chip" type="button" onClick={onPetClick} aria-label="打开小页设置">
          <img src="/pet/xiaoye_idle.png" alt="" />
          <span>小页与设置</span>
        </button>
      </div>
    </header>
  );
}