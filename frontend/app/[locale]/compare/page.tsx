import { notFound } from "next/navigation";
import { ComparePage } from "../../../components/compare-page";
import { isLocale } from "../../../lib/catalog";

export default async function Page({
  params,
}: {
  params: Promise<{ locale: string }>;
}) {
  const { locale } = await params;
  if (!isLocale(locale)) notFound();
  return <ComparePage locale={locale} />;
}
