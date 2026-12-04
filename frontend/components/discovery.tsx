"use client";

import { ArrowRight, Search, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useEffect, useState } from "react";
import { requestSearch } from "../lib/browser-api";
import {
  type Locale,
  type Scope,
  type SearchResult,
  kinds,
  providers,
  searchHref,
  topics,
} from "../lib/catalog";
import { strings } from "../lib/locale";
import { useComparison } from "./comparison-state";
import { ResultList } from "./result-list";
import { StartPanels } from "./start-panels";

const allScopes = ["all", ...kinds] as const;
type Loaded = { key: string; data: SearchResult | null };

export function Discovery({
  locale,
  query,
  scope,
  topic,
}: {
  locale: Locale;
  query: string;
  scope: Scope;
  topic?: string;
}) {
  const t = strings[locale];
  const router = useRouter();
  const { items: comparison } = useComparison();
  const [retry, setRetry] = useState(0);
  const [outcome, setOutcome] = useState<Loaded | null>(null);
  const key = JSON.stringify([query, scope, retry]);
  const hasQuery = query.length >= 2;
  const current = outcome?.key === key ? outcome : null;
  const waiting = hasQuery && !current;
  const items = current?.data?.items ?? [];
  const failures = current?.data?.failures ?? [];
  const allFailed = failures.length === (scope === "all" ? kinds.length : 1);

  useEffect(() => {
    if (!hasQuery) return;
    const controller = new AbortController();
    requestSearch(query, scope, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return;
        setOutcome({ key, data });
      })
      .catch(() => {
        if (!controller.signal.aborted) setOutcome({ key, data: null });
      });
    return () => controller.abort();
  }, [hasQuery, key, query, scope]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const input = event.currentTarget.elements.namedItem(
      "q",
    ) as HTMLInputElement;
    const next = input.value.trim();
    if (next.length < 2) {
      input.setCustomValidity(t.shorterQuery);
      input.reportValidity();
      return;
    }
    if (next === query) setRetry((attempt) => attempt + 1);
    else router.push(searchHref(locale, next, scope), { scroll: false });
  }

  return (
    <div className="discovery">
      <section
        className={`hero${hasQuery ? " hero-condensed" : ""}`}
        aria-labelledby="discover-heading"
      >
        <div className="hero-art" aria-hidden="true" />
        <div className="hero-copy">
          <h1 id="discover-heading">{hasQuery ? t.discover : t.hero}</h1>
          {!hasQuery && <p>{t.heroDescription}</p>}
          <form className="search-form" role="search" onSubmit={submit}>
            <label className="sr-only" htmlFor="search-query">
              {t.searchLabel}
            </label>
            <Search size={21} aria-hidden="true" />
            <input
              key={query}
              id="search-query"
              type="search"
              name="q"
              defaultValue={query}
              placeholder={t.placeholder}
              maxLength={200}
              minLength={2}
              required
              onInput={(event) => event.currentTarget.setCustomValidity("")}
            />
            <button className="button button-primary" type="submit">
              {t.search}
              <ArrowRight size={17} aria-hidden="true" />
            </button>
          </form>
        </div>
      </section>

      {hasQuery ? (
        <section
          className="section results-section"
          aria-labelledby="results-heading"
          aria-busy={waiting}
        >
          <div className="section-heading">
            <h2 id="results-heading">{t.results}</h2>
            {comparison.length >= 2 && (
              <Link className="button button-dark" href={`/${locale}/compare`}>
                {t.compare} ({comparison.length}){" "}
                <ArrowRight size={16} aria-hidden="true" />
              </Link>
            )}
          </div>
          <nav className="source-filter" aria-label={t.sourceFilter}>
            {allScopes.map((option) => (
              <Link
                key={option}
                href={searchHref(locale, query, option, topic)}
                prefetch={false}
                scroll={false}
                aria-current={scope === option ? "page" : undefined}
              >
                {option === "all" ? t.all : t.kinds[option]}
              </Link>
            ))}
          </nav>
          <nav className="topic-filter" aria-label={t.topicTitle}>
            {topics.map((entry) => (
              <Link
                key={entry.id}
                href={searchHref(locale, entry.query, scope, entry.id)}
                prefetch={false}
                scroll={false}
                aria-current={topic === entry.id ? "page" : undefined}
              >
                {t.topics[entry.id][0]}
              </Link>
            ))}
          </nav>
          {waiting ? (
            <div className="loading-state" role="status">
              <p>{t.loading}</p>
              <span />
              <span />
              <span />
            </div>
          ) : current?.data === null || allFailed ? (
            <div className="empty-state" role="status">
              <TriangleAlert size={24} aria-hidden="true" />
              <h3>{t.error}</h3>
              <p>{t.errorHelp}</p>
              <button
                className="button button-outline"
                onClick={() => setRetry((attempt) => attempt + 1)}
              >
                {t.retry}
              </button>
            </div>
          ) : (
            <>
              <p className="results-count" role="status">
                {t.matches(query, items.length)}
              </p>
              {failures.length > 0 && (
                <div className="source-notice" role="status">
                  <TriangleAlert size={18} aria-hidden="true" />
                  <div>
                    <strong>{t.partial}</strong>
                    <p>
                      {failures
                        .map(
                          ({ kind, retryAfter }) =>
                            `${providers[kind].name} (${t.kinds[kind]}${retryAfter ? `, ${t.seconds(retryAfter)}` : ""})`,
                        )
                        .join(" · ")}
                    </p>
                  </div>
                </div>
              )}
              {items.length ? (
                <ResultList
                  items={items}
                  locale={locale}
                  query={query}
                  scope={scope}
                  topic={topic}
                />
              ) : (
                <div className="empty-state">
                  <Search size={24} aria-hidden="true" />
                  <h3>{t.empty}</h3>
                  <p>{t.emptyHelp}</p>
                </div>
              )}
            </>
          )}
        </section>
      ) : (
        <StartPanels locale={locale} scope={scope} />
      )}
      {comparison.length >= 3 && hasQuery && (
        <p className="comparison-limit" aria-live="polite">
          {t.compareLimit}
        </p>
      )}
    </div>
  );
}
