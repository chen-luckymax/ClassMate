import { usePalette, type PaletteAction } from "./usePalette";

export type { PaletteAction };

interface CommandPaletteProps {
  open: boolean;
  actions: PaletteAction[];
  onClose: () => void;
}

export function CommandPalette({ open, actions, onClose }: CommandPaletteProps) {
  const palette = usePalette({ open, actions, onClose });
  if (!open) return null;

  const listboxId = `${palette.baseId}-listbox`;
  const activeOptionId = `${palette.baseId}-option-${palette.active}`;

  return (
    <div
      ref={palette.paletteRef}
      className="palette-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="快捷指令"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div className="palette">
        <input
          ref={palette.inputRef}
          className="palette-input"
          value={palette.query}
          onChange={(event) => palette.setQuery(event.target.value)}
          placeholder="输入课程、笔记或操作…"
          aria-label="搜索快捷指令"
          role="combobox"
          aria-expanded="true"
          aria-controls={listboxId}
          aria-activedescendant={palette.filtered[palette.active] ? activeOptionId : undefined}
          aria-autocomplete="list"
          autoComplete="off"
        />
        <div id={listboxId} className="palette-list" role="listbox" aria-label="快捷操作">
          {palette.filtered.length === 0 ? (
            <div style={{ padding: "16px 12px", color: "var(--ink-3)", fontSize: 13 }}>
              没有找到匹配的指令，换个词试试。
            </div>
          ) : (
            palette.filtered.map((action, index) => (
              <button
                key={action.id}
                id={`${palette.baseId}-option-${index}`}
                type="button"
                role="option"
                tabIndex={-1}
                aria-selected={index === palette.active}
                className={`palette-item${index === palette.active ? " hl" : ""}`}
                onMouseEnter={() => palette.setActive(index)}
                onClick={() => {
                  action.onRun();
                  onClose();
                }}
              >
                <span>{action.label}</span>
                <small>{action.hint}</small>
              </button>
            ))
          )}
        </div>
        <div className="palette-foot">
          <span>↑↓ 选择</span>
          <span>Enter 打开</span>
          <span>Esc 关闭</span>
        </div>
      </div>
    </div>
  );
}