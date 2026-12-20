import type { ReactNode } from "react";
import { Check, ChevronDown, Search } from "lucide-react";
import { useSelectMenu, type SelectMenuOption } from "../controllers/useSelectMenu";

export type { SelectMenuOption };

export interface SelectMenuProps {
  /** 当前选中值；空字符串用于“全部 / 默认”项。 */
  value: string;
  options: SelectMenuOption[];
  onChange: (value: string) => void;
  /** 控件名，用于 aria-label。 */
  label?: string;
  placeholder?: string;
  className?: string;
  align?: "left" | "right";
  disabled?: boolean;
  icon?: ReactNode;
  /** 若提供，会在列表最前插入一个值为空字符串的“全部”项。 */
  allLabel?: string;
  /** 是否显示搜索框；不传时选项超过 5 个自动显示。 */
  searchable?: boolean;
}

/**
 * 统一可复用下拉选择：按钮 + 视口内固定定位浮层。
 *
 * 浮层支持：宽菜单 + 单行省略（悬停看完整名称）、多选项搜索过滤、内部滚轮/触控
 * 滚动不误关闭、上下空间自适应、键盘上下/回车/Esc、点外关闭与完整 aria 属性。
 */
export function SelectMenu({
  value,
  options,
  onChange,
  label,
  placeholder,
  className = "",
  align = "left",
  disabled = false,
  icon,
  allLabel,
  searchable,
}: SelectMenuProps) {
  const autoSearchable = options.length > 5;
  const menu = useSelectMenu({
    value,
    options,
    onChange,
    placeholder,
    align,
    disabled,
    allLabel,
    searchable: searchable ?? autoSearchable,
  });
  const selectedIndex = menu.visibleOptions.findIndex((option) => option.value === value);

  return (
    <div ref={menu.rootRef} className={`select-menu${menu.open ? " open" : ""} ${className}`}>
      <button
        ref={menu.buttonRef}
        type="button"
        className="select-menu-button"
        aria-haspopup="listbox"
        aria-expanded={menu.open}
        aria-controls={menu.listboxId}
        aria-label={label}
        title={menu.labelText}
        disabled={disabled}
        onClick={menu.toggle}
        onKeyDown={menu.onButtonKeyDown}
      >
        {icon ? <span className="select-menu-icon" aria-hidden="true">{icon}</span> : null}
        <span className="select-menu-label">{menu.labelText}</span>
        <ChevronDown size={15} className="select-menu-chevron" aria-hidden="true" />
      </button>
      {menu.open ? (
        <div
          id={menu.menuId}
          className="select-menu-list"
          style={menu.pos ?? undefined}
          onKeyDown={menu.onMenuKeyDown}
        >
          {menu.searchable ? (
            <div className="select-menu-search">
              <Search size={14} aria-hidden="true" />
              <input
                ref={menu.searchRef}
                type="search"
                value={menu.search}
                onChange={(event) => menu.setSearch(event.target.value)}
                placeholder="输入关键词筛选…"
                aria-label={label ? `搜索${label}` : "搜索选项"}
                autoComplete="off"
                spellCheck={false}
              />
            </div>
          ) : null}
          <div
            ref={menu.listRef}
            id={menu.listboxId}
            className="select-menu-options"
            role="listbox"
            aria-label={label ?? placeholder}
          >
            {menu.visibleOptions.length === 0 ? (
              <div className="select-menu-empty" role="status">没有匹配的选项</div>
            ) : (
              menu.visibleOptions.map((option, index) => {
                const selected = option.value === value;
                return (
                  <button
                    key={option.value || "__all__"}
                    type="button"
                    role="option"
                    data-option-index={index}
                    aria-selected={selected}
                    title={option.label}
                    className={[
                      "select-menu-option",
                      index === menu.activeIndex ? "active" : "",
                      selected ? "selected" : "",
                    ].join(" ")}
                    onMouseEnter={() => menu.onOptionMouseEnter(index)}
                    onClick={() => menu.select(option)}
                  >
                    <span className="select-menu-option-label">{option.label}</span>
                    {selected || index === selectedIndex ? (
                      <Check size={14} className="select-menu-option-check" aria-hidden="true" />
                    ) : null}
                  </button>
                );
              })
            )}
          </div>
        </div>
      ) : null}
    </div>
  );
}