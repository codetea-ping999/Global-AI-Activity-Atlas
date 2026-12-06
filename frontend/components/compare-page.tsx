"use client";

import { ArrowLeft, GitCompareArrows, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { requestCatalogItem } from "../lib/browser-api";
import { type CatalogItem, type CatalogRef, type Locale, itemKey } from "../lib/catalog";
import { strings } from "../lib/locale";
import { useComparison } from "./comparison-state";
import { itemFacts } from "./item-facts";

export function ComparePage({ locale }: { locale: Locale }) {
  const { items: selection, clear, forget, toggle } = useComparison();
  const [attempt, setAttempt] = useState(0);
  const [check, setCheck] = useState<{
    selection: CatalogRef[];
    visible: CatalogItem[] | null;
  }>();
  const current = check?.selection === selection ? check : undefined;
  const items = current?.visible ?? [];
  const t = strings[locale];
  const facts = items.map((item) => itemFacts(item, locale));

  useEffect(() => {
    if (!selection.length) return;
    const controller = new AbortController();
    Promise.all(selection.map((item) => requestCatalogItem(item, controller.signal)))
      .then((records) => {
        if (controller.signal.aborted) return;
        const remaining = records.filter((record) => record !== null);
        setCheck({ selection, visible: remaining });
        const missing = new Set(selection.filter((_, index) => records[index] === null).map(itemKey));
        if (missing.size) forget(missing);
      })
      .catch(() => {
        if (!controller.signal.aborted) setCheck({ selection, visible: null });
      });
    return () => controller.abort();
  }, [attempt, forget, selection]);

  return (
    <div className="inner-page">
      <Link className="back-link" href={`/${locale}`}>
        <ArrowLeft size={18} aria-hidden="true" />
        {t.back}
      </Link>
      <div className="page-heading">
        <div>
          <h1>{t.compare}</h1>
          <p>{t.compareHelp}</p>
        </div>
        {selection.length > 0 && (
          <button
            className="button button-outline"
            type="button"
            onClick={clear}
          >
            {t.clear}
          </button>
        )}
      </div>
      {items.length > 0 && (
        <ul className="compare-selection">
          {items.map((item) => (
            <li key={itemKey(item)}>
              <bdi>{item.title}</bdi>
              <button
                className="selection-remove"
                type="button"
                aria-label={t.remove(item.title)}
                onClick={() => toggle(item)}
              >
                <X size={16} aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      )}
      {items.length >= 2 ? (
        <>
          <div className="compare-table">
            <table>
              <caption className="sr-only">{t.compare}</caption>
              <thead>
                <tr>
                  <th scope="col">{t.field}</th>
                  {items.map((item) => (
                    <th scope="col" key={itemKey(item)}>
                      <bdi>{item.title}</bdi>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {Object.keys(facts[0]).map((field) => (
                  <tr key={field}>
                    <th scope="row">{field}</th>
                    {facts.map((entry, index) => (
                      <td key={itemKey(items[index])}>{entry[field]}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="compare-cards">
            {items.map((item, index) => (
              <section key={itemKey(item)} className="compare-card">
                <h2>
                  <bdi>{item.title}</bdi>
                </h2>
                <dl className="facts">
                  {Object.entries(facts[index]).map(([label, value]) => (
                    <div key={label}>
                      <dt>{label}</dt>
                      <dd>{value}</dd>
                    </div>
                  ))}
                </dl>
              </section>
            ))}
          </div>
        </>
      ) : selection.length > 0 && !current ? (
        <div className="empty-state" role="status" aria-busy="true">
          <p>{t.listingChecking}</p>
        </div>
      ) : current?.visible === null ? (
        <div className="empty-state">
          <p role="status">{t.listingError}</p>
          <button
            type="button"
            className="button button-outline"
            onClick={() => {
              setCheck(undefined);
              setAttempt((value) => value + 1);
            }}
          >
            {t.retry}
          </button>
        </div>
      ) : (
        <div className="empty-state" role="status">
          <GitCompareArrows size={24} aria-hidden="true" />
          <p>{t.compareEmpty}</p>
        </div>
      )}
    </div>
  );
}
