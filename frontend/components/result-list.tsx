"use client";

import {
  ArrowRight,
  BookOpen,
  Box,
  Check,
  Code2,
  Database,
  Plus,
  PlaySquare,
} from "lucide-react";
import Link from "next/link";
import {
  type CatalogItem,
  type Locale,
  type Scope,
  detailHref,
  displayDate,
  itemKey,
  providers,
} from "../lib/catalog";
import { strings } from "../lib/locale";
import { useComparison } from "./comparison-state";

export const kindIcons = {
  research: BookOpen,
  repository: Code2,
  model: Box,
  dataset: Database,
  space: PlaySquare,
};

export function CompareButton({
  item,
  locale,
}: {
  item: CatalogItem;
  locale: Locale;
}) {
  const t = strings[locale];
  const { items, toggle } = useComparison();
  const selected = items.some((entry) => itemKey(entry) === itemKey(item));
  return (
    <button
      className="button button-outline item-compare"
      type="button"
      aria-label={selected ? t.remove(item.title) : t.add(item.title)}
      aria-pressed={selected}
      disabled={!selected && items.length >= 3}
      onClick={() => toggle(item)}
    >
      {selected ? (
        <Check size={16} aria-hidden="true" />
      ) : (
        <Plus size={16} aria-hidden="true" />
      )}
      {selected ? t.selected : t.compare}
    </button>
  );
}

export function ResultList({
  items,
  locale,
  query,
  scope,
  topic,
}: {
  items: CatalogItem[];
  locale: Locale;
  query: string;
  scope: Scope;
  topic?: string;
}) {
  const t = strings[locale];
  return (
    <ul className="result-list">
      {items.map((item) => {
        const Icon = kindIcons[item.kind];
        const updated = displayDate(item.updatedAt, locale);
        const url = detailHref(locale, item, query, scope, topic);
        return (
          <li className="result-row" key={itemKey(item)}>
            <span className={`icon-tile kind-${item.kind}`}>
              <Icon size={22} aria-hidden="true" />
            </span>
            <div className="result-copy">
              <p className="result-source">
                {providers[item.kind].name} <span aria-hidden="true">·</span>{" "}
                {t.kind[item.kind]}
              </p>
              <h3>
                <Link href={url} prefetch={false}>
                  <bdi>{item.title}</bdi>
                </Link>
              </h3>
              {item.purpose && (
                <p className="result-purpose" dir="auto">
                  {item.purpose}
                </p>
              )}
              <p className="result-meta">
                <span>
                  {t.license}{" "}
                  <strong>{item.licenses.join(", ") || t.unknown}</strong>
                </span>
                {updated && (
                  <span>
                    {t.updated}{" "}
                    <time dateTime={item.updatedAt ?? undefined}>
                      {updated}
                    </time>
                  </span>
                )}
              </p>
            </div>
            <div className="result-actions">
              <CompareButton item={item} locale={locale} />
              <Link
                className="button button-icon"
                href={url}
                prefetch={false}
                aria-label={`${t.details} · ${item.title}`}
              >
                <ArrowRight size={18} aria-hidden="true" />
              </Link>
            </div>
          </li>
        );
      })}
    </ul>
  );
}
