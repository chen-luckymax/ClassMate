import { useCallback, useState } from "react";

const STORAGE_KEY = "classmate.shelf.v1";

export interface ShelfState {
  pinned: string[];
  archived: string[];
}

function emptyState(): ShelfState {
  return { pinned: [], archived: [] };
}

function loadState(): ShelfState {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return emptyState();
    const parsed = JSON.parse(raw) as Partial<ShelfState>;
    return {
      pinned: Array.isArray(parsed.pinned) ? parsed.pinned.filter((id) => typeof id === "string") : [],
      archived: Array.isArray(parsed.archived)
        ? parsed.archived.filter((id) => typeof id === "string")
        : [],
    };
  } catch {
    return emptyState();
  }
}

function toggleItem(list: string[], id: string): string[] {
  return list.includes(id) ? list.filter((item) => item !== id) : [...list, id];
}

/** Persist pinned / archived course ids to localStorage; survive reload. */
export function useShelfState() {
  const [state, setState] = useState<ShelfState>(loadState);

  const persist = useCallback((next: ShelfState) => {
    setState(next);
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    } catch {
      // Storage unavailable (private mode etc.): keep the in-memory state only.
    }
  }, []);

  const togglePin = useCallback(
    (id: string) => persist({ ...state, pinned: toggleItem(state.pinned, id) }),
    [persist, state],
  );

  const toggleArchive = useCallback(
    (id: string) => persist({ ...state, archived: toggleItem(state.archived, id) }),
    [persist, state],
  );

  return {
    pinned: state.pinned,
    archived: state.archived,
    togglePin,
    toggleArchive,
  };
}
