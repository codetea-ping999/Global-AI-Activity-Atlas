"use client";

import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useState,
} from "react";
import { type CatalogRef, isCatalogRef, itemKey } from "../lib/catalog";

type CompareContext = {
  items: CatalogRef[];
  toggle: (item: CatalogRef) => void;
  clear: () => void;
  forget: (keys: ReadonlySet<string>) => void;
};

const Comparison = createContext<CompareContext | null>(null);
const storageKey = "atlas.compare.v1";
const emptySelection: CatalogRef[] = [];

export function ComparisonProvider({ children }: { children: ReactNode }) {
  const [selection, setSelection] = useState<CatalogRef[] | null>(null);
  useEffect(() => {
    try {
      const stored = JSON.parse(
        sessionStorage.getItem(storageKey) ?? "[]",
      ) as unknown;
      setSelection(
        Array.isArray(stored)
          ? Array.from(
              new Map(stored.filter(isCatalogRef).map(({ kind, id }) => [itemKey({ kind, id }), { kind, id }])).values(),
            ).slice(0, 3)
          : [],
      );
    } catch {
      setSelection([]);
    }
  }, []);

  useEffect(() => {
    if (selection === null) return;
    try {
      sessionStorage.setItem(storageKey, JSON.stringify(selection));
    } catch {
      // The selection remains usable in memory when storage is unavailable.
    }
  }, [selection]);

  function toggle({ kind, id }: CatalogRef) {
    setSelection((previous) => {
      const items = previous ?? [];
      const item = { kind, id };
      const key = itemKey(item);
      if (items.some((entry) => itemKey(entry) === key)) {
        return items.filter((entry) => itemKey(entry) !== key);
      }
      return items.length < 3 ? [...items, item] : items;
    });
  }
  const forget = useCallback((keys: ReadonlySet<string>) => {
    setSelection((previous) => {
      if (!previous) return previous;
      const remaining = previous.filter((item) => !keys.has(itemKey(item)));
      return remaining.length === previous.length ? previous : remaining;
    });
  }, []);
  return (
    <Comparison.Provider
      value={{
        items: selection ?? emptySelection,
        toggle,
        clear: () => setSelection([]),
        forget,
      }}
    >
      {children}
    </Comparison.Provider>
  );
}

export function useComparison() {
  const context = useContext(Comparison);
  if (!context) throw new Error("ComparisonProvider is missing");
  return context;
}
