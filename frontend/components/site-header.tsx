"use client";

import { Compass, GitCompareArrows } from "lucide-react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { Suspense } from "react";
import type { Locale } from "../lib/catalog";
import { strings } from "../lib/locale";
import { useComparison } from "./comparison-state";

function LanguageLink({ locale }: { locale: Locale }) {
  const path = usePathname();
  const params = useSearchParams().toString();
  const other = locale === "en" ? "ja" : "en";
  const destination = path.replace(/^\/(en|ja)(?=\/|$)/u, `/${other}`);
  return (
    <Link
      className="language-link"
      href={params ? `${destination}?${params}` : destination}
      prefetch={false}
      lang={other}
      hrefLang={other}
    >
      {other === "ja" ? "日本語" : "English"}
    </Link>
  );
}

export function SiteHeader({
  locale,
  profilesEnabled,
}: {
  locale: Locale;
  profilesEnabled: boolean;
}) {
  const t = strings[locale];
  const { items } = useComparison();
  const path = usePathname();
  return (
    <header className="site-header">
      <div className="frame header-inner">
        <Link
          href={`/${locale}`}
          className="wordmark"
          aria-label="Global AI Activity Atlas"
        >
          <span className="brand-mark">
            <Compass size={22} aria-hidden="true" />
          </span>
          <span>
            Atlas<span className="wordmark-suffix"> / AI Activity</span>
          </span>
        </Link>
        <nav className="main-nav">
          <Link
            href={`/${locale}`}
            aria-current={path === `/${locale}` ? "page" : undefined}
          >
            {t.discover}
          </Link>
          <Link
            href={`/${locale}/compare`}
            aria-current={path === `/${locale}/compare` ? "page" : undefined}
            className="nav-compare"
          >
            <GitCompareArrows size={17} aria-hidden="true" />
            {t.compare}
            <span className="compare-count" aria-live="polite">
              {items.length}
            </span>
          </Link>
          {profilesEnabled && (
            <Link
              href={`/${locale}/profile`}
              aria-current={path === `/${locale}/profile` ? "page" : undefined}
            >
              {locale === "ja" ? "プロフィール" : "Profiles"}
            </Link>
          )}
        </nav>
        <Suspense
          fallback={
            <Link
              className="language-link"
              href={locale === "en" ? "/ja" : "/en"}
            >
              {locale === "en" ? "日本語" : "English"}
            </Link>
          }
        >
          <LanguageLink locale={locale} />
        </Suspense>
      </div>
    </header>
  );
}
