"use client";

import { ArrowLeft, ExternalLink, Search } from "lucide-react";
import Link from "next/link";
import { type ReactNode, useEffect, useState } from "react";
import { requestCatalogItem } from "../lib/browser-api";
import {
  type CatalogItem,
  type Kind,
  type Locale,
  displayDate,
  itemKey,
  providers,
} from "../lib/catalog";
import { strings } from "../lib/locale";
import { useComparison } from "./comparison-state";
import { itemFacts } from "./item-facts";
import { CompareButton, kindIcons } from "./result-list";

export function ItemDetails({
  locale,
  kind,
  id,
  back,
  children,
}: {
  locale: Locale;
  kind: Kind;
  id: string;
  back: string;
  children: ReactNode;
}) {
  const [item, setItem] = useState<CatalogItem | "unavailable" | null>();
  const [attempt, setAttempt] = useState(0);
  const { forget } = useComparison();
  const t = strings[locale];
  useEffect(() => {
    const controller = new AbortController();
    requestCatalogItem({ kind, id }, controller.signal)
      .then((record) => {
        if (controller.signal.aborted) return;
        if (!record) forget(new Set([itemKey({ kind, id })]));
        setItem(record);
      })
      .catch(() => {
        if (!controller.signal.aborted) setItem("unavailable");
      });
    return () => controller.abort();
  }, [attempt, forget, id, kind]);

  const Icon = kindIcons[kind];
  const published = displayDate(
    item && item !== "unavailable" ? item.publishedAt : null,
    locale,
  );
  return (
    <div className="inner-page">
      <Link className="back-link" href={back} prefetch={false}>
        <ArrowLeft size={18} aria-hidden="true" />
        {t.back}
      </Link>
      {item === undefined ? (
        <div role="status" aria-busy="true" className="loading-state">
          <h1 className="sr-only">{t.details}</h1>
          <p>{t.listingChecking}</p>
          <span />
          <span />
        </div>
      ) : item === "unavailable" ? (
        <div className="empty-state">
          <h1>{t.listingError}</h1>
          <button
            type="button"
            className="button button-outline"
            onClick={() => {
              setItem(undefined);
              setAttempt((value) => value + 1);
            }}
          >
            {t.retry}
          </button>
        </div>
      ) : item === null ? (
        <div className="empty-state">
          <Search size={24} aria-hidden="true" />
          <h1>{t.missing}</h1>
          <p>{t.missingHelp}</p>
        </div>
      ) : (
        <article>
          <div className="detail-heading">
            <span className={`icon-tile kind-${kind}`}>
              <Icon size={26} aria-hidden="true" />
            </span>
            <p className="result-source">
              {providers[kind].name} <span aria-hidden="true">·</span>{" "}
              {t.kind[kind]}
            </p>
            <h1 dir="auto">{item.title}</h1>
            <div className="detail-actions">
              <a className="button button-dark" href={item.sourceUrl}>
                {t.original}
                <ExternalLink size={17} aria-hidden="true" />
              </a>
              <CompareButton item={item} locale={locale} />
              {item.publicationUrl && (
                <a className="button button-outline" href={item.publicationUrl}>
                  {t.publisher}
                  <ExternalLink size={15} aria-hidden="true" />
                </a>
              )}
            </div>
          </div>
          <dl className="facts">
            {Object.entries(itemFacts(item, locale)).map(([label, value]) => (
              <div key={label}>
                <dt>{label}</dt>
                <dd>{value}</dd>
              </div>
            ))}
            <div>
              <dt>{t.sourceId}</dt>
              <dd>
                <code>{item.id}</code>
              </dd>
            </div>
            {kind === "research" && (
              <div>
                <dt>{t.published}</dt>
                <dd>{published ?? t.unknown}</dd>
              </div>
            )}
            {item.gated !== null && (
              <div>
                <dt>{t.access}</dt>
                <dd>{item.gated ? t.gated : t.public}</dd>
              </div>
            )}
            {item.tags.length > 0 && (
              <div>
                <dt>{t.tags}</dt>
                <dd>
                  <ul className="tags">
                    {item.tags.map((tag) => (
                      <li key={tag}>{tag}</li>
                    ))}
                  </ul>
                </dd>
              </div>
            )}
          </dl>
          {children}
        </article>
      )}
    </div>
  );
}
