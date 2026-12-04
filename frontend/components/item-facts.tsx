import { ExternalLink } from "lucide-react";
import type { ReactNode } from "react";
import {
  type CatalogItem,
  type Locale,
  displayDate,
  providers,
} from "../lib/catalog";
import { strings } from "../lib/locale";

export function itemFacts(
  item: CatalogItem,
  locale: Locale,
): Record<string, ReactNode> {
  const t = strings[locale];
  const updated = displayDate(item.updatedAt, locale);
  const observed = displayDate(item.observedAt, locale);
  return {
    [t.source]: (
      <a href={item.sourceUrl}>
        {providers[item.kind].name}{" "}
        <ExternalLink size={13} aria-hidden="true" />
      </a>
    ),
    [t.type]: t.kind[item.kind],
    [t.purpose]: item.purpose ?? t.unknown,
    [t.maturity]: item.archived ? t.archived : t.unknown,
    [t.license]: item.licenses.join(", ") || t.unknown,
    [t.updated]: updated ? (
      <time dateTime={item.updatedAt ?? undefined}>{updated}</time>
    ) : (
      t.unknown
    ),
    [t.observed]: observed ? (
      <time dateTime={item.observedAt ?? undefined}>{observed}</time>
    ) : (
      t.unknown
    ),
  };
}
