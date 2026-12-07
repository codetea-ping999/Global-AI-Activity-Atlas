import type { Metadata } from "next";
import { notFound } from "next/navigation";
import type { ReactNode } from "react";
import { ComparisonProvider } from "../../components/comparison-state";
import { SiteHeader } from "../../components/site-header";
import { isLocale } from "../../lib/catalog";
import { strings } from "../../lib/locale";
import "../styles.css";

export const metadata: Metadata = {
  title: "Global AI Activity Atlas",
  description:
    "Explore research, open-source repositories, and models with source evidence.",
};

export default async function LocaleLayout({
  children,
  params,
}: {
  children: ReactNode;
  params: Promise<{ locale: string }>;
}) {
  const { locale } = await params;
  if (!isLocale(locale)) notFound();
  const t = strings[locale];
  return (
    <html lang={locale}>
      <body>
        <ComparisonProvider>
          <a className="skip-link" href="#main">
            {t.skip}
          </a>
          <SiteHeader
            locale={locale}
            profilesEnabled={process.env.ATLAS_PROFILES_ENABLED === "1"}
          />
          <main className="frame" id="main">
            {children}
          </main>
          <footer className="frame site-footer">
            <span>Global AI Activity Atlas</span>
            <a href="https://svs.gsfc.nasa.gov/30878/">{t.credit}</a>
          </footer>
        </ComparisonProvider>
      </body>
    </html>
  );
}
