import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { KeyboardEvent, RefObject } from "react";

export interface SelectMenuOption {
  value: string;
  label: string;
}

interface UseSelectMenuOptions {
  value: string;
  options: SelectMenuOption[];
  onChange: (value: string) => void;
  placeholder?: string;
  align?: "left" | "right";
  disabled?: boolean;
  allLabel?: string;
  searchable?: boolean;
}

export interface SelectMenuPosition {
  top?: number;
  bottom?: number;
  left: number;
  width: number;
  maxHeight: number;
}

export interface UseSelectMenuResult {
  open: boolean;
  activeIndex: number;
  pos: SelectMenuPosition | null;
  rootRef: RefObject<HTMLDivElement | null>;
  buttonRef: RefObject<HTMLButtonElement | null>;
  listRef: RefObject<HTMLDivElement | null>;
  searchRef: RefObject<HTMLInputElement | null>;
  menuId: string;
  listboxId: string;
  allOptions: SelectMenuOption[];
  visibleOptions: SelectMenuOption[];
  searchable: boolean;
  search: string;
  setSearch: (value: string) => void;
  labelText: string;
  toggle: () => void;
  select: (option: SelectMenuOption) => void;
  onButtonKeyDown: (event: KeyboardEvent<HTMLButtonElement>) => void;
  onMenuKeyDown: (event: KeyboardEvent<HTMLDivElement>) => void;
  onOptionMouseEnter: (index: number) => void;
}

const MENU_GAP = 4;
const VIEWPORT_PADDING = 8;
const MIN_MENU_HEIGHT = 96;
const MAX_MENU_HEIGHT = 340;
const MIN_MENU_WIDTH = 280;
const MAX_MENU_WIDTH = 440;

/**
 * 下拉浮层的开合、定位、内部滚动、搜索过滤、键盘与点外关闭逻辑。
 *
 * 关键点：window 的捕获 scroll 监听只用来关闭“页面滚动”导致的错位浮层，
 * 必须放行浮层内部列表自己的滚动，否则滚轮一滚就会立刻关闭下拉。
 */
export function useSelectMenu({
  value,
  options,
  onChange,
  placeholder = "请选择",
  align = "left",
  disabled = false,
  allLabel,
  searchable = false,
}: UseSelectMenuOptions): UseSelectMenuResult {
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const [search, setSearchState] = useState("");
  const rootRef = useRef<HTMLDivElement | null>(null);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const searchRef = useRef<HTMLInputElement | null>(null);
  const menuId = useId();
  const listboxId = useId();
  const [pos, setPos] = useState<SelectMenuPosition | null>(null);

  const allOptions = useMemo<SelectMenuOption[]>(
    () => (allLabel ? [{ value: "", label: allLabel }, ...options] : options),
    [allLabel, options],
  );
  const visibleOptions = useMemo<SelectMenuOption[]>(() => {
    const query = search.trim().toLowerCase();
    if (!query) return allOptions;
    return allOptions.filter((option) => option.label.toLowerCase().includes(query));
  }, [allOptions, search]);

  const current = allOptions.find((option) => option.value === value);
  const labelText = current?.label ?? placeholder;

  const close = useCallback(() => {
    setOpen(false);
    setSearchState("");
  }, []);

  const setSearch = useCallback((next: string) => {
    setSearchState(next);
    setActiveIndex(0);
  }, []);

  useEffect(() => {
    if (!open) return;
    const onDown = (event: globalThis.MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) close();
    };
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        close();
        buttonRef.current?.focus();
      }
    };
    const onResize = () => close();
    const onViewportScroll = (event: Event) => {
      const target = event.target;
      // 放行浮层内部列表（以及搜索区）自己的滚动。
      if (target instanceof Node && listRef.current?.contains(target)) return;
      close();
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    window.addEventListener("resize", onResize);
    window.addEventListener("scroll", onViewportScroll, true);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("resize", onResize);
      window.removeEventListener("scroll", onViewportScroll, true);
    };
  }, [open, close]);

  // 打开且带搜索框时，把焦点交给搜索框，支持直接输入筛选与方向键选择。
  useEffect(() => {
    if (!open || !searchable) return;
    const timer = window.setTimeout(() => {
      searchRef.current?.focus({ preventScroll: true });
    }, 0);
    return () => window.clearTimeout(timer);
  }, [open, searchable]);

  useLayoutEffect(() => {
    if (!open || !buttonRef.current) return;
    const rect = buttonRef.current.getBoundingClientRect();
    const viewportWidth = Math.max(240, window.innerWidth);
    const width = Math.min(
      Math.max(rect.width, MIN_MENU_WIDTH),
      MAX_MENU_WIDTH,
      viewportWidth - VIEWPORT_PADDING * 2,
    );
    let left = align === "right" ? rect.right - width : rect.left;
    left = Math.max(VIEWPORT_PADDING, Math.min(left, viewportWidth - width - VIEWPORT_PADDING));

    const below = window.innerHeight - rect.bottom - MENU_GAP - VIEWPORT_PADDING;
    const above = rect.top - MENU_GAP - VIEWPORT_PADDING;
    // 下方空间不够、上方更宽裕时向上展开，避免菜单被视口底部截断。
    const openAbove = below < 220 && above > below;
    const available = Math.max(openAbove ? above : below, MIN_MENU_HEIGHT);
    const maxHeight = Math.max(MIN_MENU_HEIGHT, Math.min(MAX_MENU_HEIGHT, Math.floor(available)));
    if (openAbove) {
      setPos({
        bottom: Math.max(VIEWPORT_PADDING, window.innerHeight - rect.top + MENU_GAP),
        left,
        width,
        maxHeight,
      });
    } else {
      setPos({
        top: Math.max(VIEWPORT_PADDING, rect.bottom + MENU_GAP),
        left,
        width,
        maxHeight,
      });
    }
  }, [open, align]);

  // 键盘高亮项始终保持可见（列表内部滚动，不滚动页面）。
  useEffect(() => {
    if (!open || activeIndex < 0) return;
    const list = listRef.current;
    const active = list?.querySelector<HTMLElement>(`[data-option-index="${activeIndex}"]`);
    active?.scrollIntoView({ block: "nearest" });
  }, [open, activeIndex, visibleOptions.length]);

  const toggle = useCallback(() => {
    if (disabled) return;
    setOpen((visible) => {
      if (!visible) {
        setSearchState("");
        setActiveIndex(allOptions.findIndex((option) => option.value === value));
      }
      return !visible;
    });
  }, [disabled, allOptions, value]);

  const select = useCallback(
    (option: SelectMenuOption) => {
      onChange(option.value);
      setOpen(false);
      setSearchState("");
      buttonRef.current?.focus();
    },
    [onChange],
  );

  const moveActive = useCallback(
    (delta: number) => {
      setActiveIndex((index) => {
        const length = visibleOptions.length;
        if (!length) return -1;
        if (index < 0) return delta > 0 ? 0 : length - 1;
        return (index + delta + length) % length;
      });
    },
    [visibleOptions],
  );

  const onButtonKeyDown = useCallback(
    (event: KeyboardEvent<HTMLButtonElement>) => {
      if (disabled) return;
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        if (!open) {
          setSearchState("");
          const currentIndex = allOptions.findIndex((option) => option.value === value);
          setOpen(true);
          setActiveIndex(currentIndex >= 0 ? currentIndex : 0);
          return;
        }
        moveActive(event.key === "ArrowDown" ? 1 : -1);
      } else if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        if (!open) {
          toggle();
        } else if (activeIndex >= 0 && activeIndex < visibleOptions.length) {
          select(visibleOptions[activeIndex]);
        }
      } else if (event.key === "Escape") {
        close();
      }
    },
    [disabled, open, allOptions, value, activeIndex, visibleOptions, toggle, select, close, moveActive],
  );

  const onMenuKeyDown = useCallback(
    (event: KeyboardEvent<HTMLDivElement>) => {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        moveActive(event.key === "ArrowDown" ? 1 : -1);
      } else if (event.key === "Enter") {
        event.preventDefault();
        if (activeIndex >= 0 && activeIndex < visibleOptions.length) {
          select(visibleOptions[activeIndex]);
        }
      } else if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        close();
        buttonRef.current?.focus();
      } else if (event.key === "Tab") {
        close();
      }
    },
    [activeIndex, visibleOptions, moveActive, select, close],
  );

  const onOptionMouseEnter = useCallback((index: number) => setActiveIndex(index), []);

  return {
    open,
    activeIndex,
    pos,
    rootRef,
    buttonRef,
    listRef,
    searchRef,
    menuId,
    listboxId,
    allOptions,
    visibleOptions,
    searchable,
    search,
    setSearch,
    labelText,
    toggle,
    select,
    onButtonKeyDown,
    onMenuKeyDown,
    onOptionMouseEnter,
  };
}